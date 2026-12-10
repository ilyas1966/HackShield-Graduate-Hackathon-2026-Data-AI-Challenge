import json
from hashlib import sha256
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "synthetic-dataset"
LABELS = {case["claim_id"]: case for case in json.loads((DATASET / "expected-results.json").read_text())}


def cli(*args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, "-m", "vericlaim", *args],
        cwd=cwd, capture_output=True, text=True, check=False,
    )


class ClaimCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.store_path = self.work / "evidence.json"

    def run_claim(self, claim_id, dataset=DATASET, *options):
        run = cli("run", claim_id, "--dataset", dataset, "--save-store", self.store_path, *options)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout), json.loads(self.store_path.read_text())

    def assert_label_and_citations(self, decision, store, claim_id):
        label = LABELS[claim_id]
        self.assertEqual(decision["claim_id"], claim_id)
        self.assertEqual(store["claim_id"], claim_id)
        self.assertEqual(decision["decision"], label["coverage_decision"])
        self.assertEqual(decision["route"], label["route"])
        self.assertEqual(decision["fraud_risk"], label["fraud_risk"])
        self.assertGreaterEqual(decision["fraud_score"], 0)
        self.assertLessEqual(decision["fraud_score"], 1)
        self.assertGreaterEqual(decision["confidence"], 0)
        self.assertLessEqual(decision["confidence"], 1)
        self.assertIsInstance(decision["fraud_signals"], list)
        self.assertTrue(decision["explanation"].strip())
        evidence = {e["evidence_id"]: e for e in store["evidences"]}
        self.assertEqual(len(evidence), len(store["evidences"]))
        contract = (DATASET / "contracts" / "auto-policy-synthetic.md").read_text()
        citations = set(decision["citations"])
        self.assertTrue(set(label["required_citations"]) <= citations)
        for citation in citations:
            if citation.startswith("C-"):
                self.assertIn(f"## Clause {citation} ", contract)
                self.assertTrue(any(e.get("attributes", {}).get("clause_id") == citation
                                    for e in evidence.values() if e["source_type"] == "contract"))
            else:
                self.assertIn(citation, evidence)
        return [e for key, e in evidence.items() if key in citations]

    def test_documented_collision_is_covered_after_deductible(self):
        decision, store = self.run_claim("CLM-SYN-001")
        cited = self.assert_label_and_citations(decision, store, "CLM-SYN-001")
        self.assertIs(decision["needs_human_review"], False)
        self.assertEqual(decision["eligible_amount_eur"], 1550)
        for source in ("claims.json", "repair-estimate.txt", "policies.json"):
            self.assertTrue(any(source in e["source_ref"] for e in cited), source)

    def test_waived_deductible_requires_review_and_replays_from_clause_text(self):
        dataset = self.copy_inputs()
        contract = dataset / "contracts/auto-policy-synthetic.md"
        waiver = "When a covered claim is accepted, the deductible is waived."
        old = "the deductible stated in the policy is subtracted from the eligible repair amount"
        self.assertIn(old, contract.read_text())
        contract.write_text(contract.read_text().replace(old, "the deductible is waived"))
        decision, store = self.run_claim("CLM-SYN-001", dataset)
        clause, = [row for row in store["evidences"] if row.get("attributes", {}).get("clause_id") == "C-05"]
        self.assertEqual(clause["claim"], waiver)
        self.assertEqual((decision["decision"], decision["route"]), ("undetermined", "human_review"))
        self.assertTrue(decision["needs_human_review"])
        self.assertNotIn("eligible_amount_eur", decision)
        self.assertIn("C-05", decision["citations"])
        self.assertIn("deductible", decision["explanation"].lower())
        self.assertEqual(decision["fraud_signals"], [])
        shutil.rmtree(dataset.parent)
        replay = cli("replay", self.store_path)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout), decision)

    def test_missing_repair_estimate_requires_human_review(self):
        decision, store = self.run_claim("CLM-SYN-002")
        cited = self.assert_label_and_citations(decision, store, "CLM-SYN-002")
        self.assertIs(decision["needs_human_review"], True)
        self.assertIsNone(decision.get("eligible_amount_eur"))
        self.assertRegex(decision["explanation"].lower(), r"repair estimate")
        self.assertTrue(any("claims.json" in e["source_ref"] for e in cited))
        self.assertFalse(any(e["source_type"] == "pdf" for e in store["evidences"]))
        self.assertTrue(any(e.get("attributes", {}).get("amount_eur") == 4200
                            for e in store["evidences"] if e["source_type"] == "form"))

    def test_contradictory_collision_routes_to_fraud_review(self):
        decision, store = self.run_claim("CLM-SYN-003")
        cited = self.assert_label_and_citations(decision, store, "CLM-SYN-003")
        self.assertIs(decision["needs_human_review"], True)
        self.assertIsNone(decision.get("eligible_amount_eur"))
        self.assertEqual(store["consistency"]["status"], "inconsistent")
        signals = " ".join(decision["fraud_signals"]).lower()
        self.assertIn("amount", signals)
        self.assertIn("predates", signals)
        facts = [e["attributes"] for e in cited]
        self.assertTrue(any(f.get("amount_eur") == 9800 for f in facts))
        self.assertTrue(any(f.get("amount_eur") == 1850 and f.get("date") == "2026-11-18" for f in facts))
        self.assertTrue(any(f.get("date") == "2026-11-25" for f in facts))

    def test_mechanical_failure_without_collision_is_excluded(self):
        decision, store = self.run_claim("CLM-SYN-004")
        cited = self.assert_label_and_citations(decision, store, "CLM-SYN-004")
        self.assertIs(decision["needs_human_review"], False)
        self.assertIsNone(decision.get("eligible_amount_eur"))
        self.assertEqual(decision["fraud_signals"], [])
        self.assertEqual(decision["fraud_score"], 0)
        self.assertIn("mechanical", decision["explanation"].lower())
        self.assertTrue(any(e["attributes"].get("type") == "mechanical_failure" for e in cited))
        self.assertTrue(any("policies.json" in e["source_ref"] for e in cited))

    def copy_inputs(self):
        data = self.work / "data"
        dataset = data / "synthetic-dataset"
        shutil.copytree(DATASET, dataset, ignore=shutil.ignore_patterns("expected-*"))
        shutil.copytree(DATASET.parent / "sample-claim", data / "sample-claim",
                        ignore=shutil.ignore_patterns("expected-*"))
        return dataset

    def test_standalone_sample_preserves_evidence_and_routes_to_review(self):
        sample = self.work / "standalone"
        shutil.copytree(DATASET.parent / "sample-claim", sample)
        decision, store = self.run_claim("CLM-DEMO-001", sample)
        self.assertEqual((decision["decision"], decision["route"]), ("undetermined", "human_review"))
        self.assertNotIn("eligible_amount_eur", decision)
        self.assertIn("effective_from", decision["explanation"])
        self.assertIn("effective_to", decision["explanation"])
        self.assertEqual(decision["fraud_signals"], [])
        rows = {r["evidence_id"]: r for r in store["evidences"]}
        self.assertEqual(rows["ev-policy-terms"]["source_ref"], "claim.json#/policy")
        self.assertEqual(rows["ev-policy-terms"]["attributes"]["deductible_eur"], 300)
        self.assertEqual(rows["ev-form-amount"]["source_ref"], "claim.json#/incident/estimated_amount_eur")
        self.assertEqual(rows["ev-repair-estimate"]["attributes"]["amount_eur"], 1850)
        self.assertEqual({r["source_ref"] for r in rows.values() if r["source_type"] == "image"},
                         {"damage-left-side.svg", "damage-front-bumper.svg", "damage-rear-view.svg"})
        self.assertIn("ev-policy-terms", decision["citations"])
        shutil.rmtree(sample)
        replay = cli("replay", self.store_path)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout), decision)

    def test_new_claim_id_and_removed_document(self):
        dataset = self.copy_inputs()
        claims_file = dataset / "claims.json"
        claims = json.loads(claims_file.read_text())
        claims[0]["claim_id"] = "PERTURBED-COLLISION"
        claims_file.write_text(json.dumps(claims))
        approved, _ = self.run_claim("PERTURBED-COLLISION", dataset)
        self.assertEqual(approved["eligible_amount_eur"], 1550)

        (dataset.parent / "sample-claim" / "repair-estimate.txt").unlink()
        review, _ = self.run_claim("PERTURBED-COLLISION", dataset)
        self.assertEqual(review["route"], "human_review")
        self.assertEqual(review["fraud_risk"], "unknown")
        self.assertIn("C-03", review["citations"])
        self.assertIsNone(review.get("eligible_amount_eur"))

    def test_replay_without_source_dataset(self):
        dataset = self.copy_inputs()
        runs = {}
        for claim_id in LABELS:
            decision, _ = self.run_claim(claim_id, dataset)
            store_path = self.work / f"{claim_id}.json"
            self.store_path.rename(store_path)
            runs[store_path] = decision
        shutil.rmtree(dataset.parent)
        # Run the CLI from a checkout containing only its code and the validation schema.
        shutil.copytree(ROOT / "vericlaim", self.work / "vericlaim",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "contracts", self.work / "contracts")
        for store_path, decision in runs.items():
            with self.subTest(claim_id=decision["claim_id"]):
                replayed = cli("replay", store_path, cwd=self.work)
                self.assertEqual(replayed.returncode, 0, replayed.stderr)
                self.assertEqual(json.loads(replayed.stdout), decision)

    def test_eligible_amount_uses_actual_document_and_matched_policy(self):
        dataset = self.copy_inputs()
        claims_path, policies_path = dataset / "claims.json", dataset / "policies.json"
        document = dataset.parent / "sample-claim" / "repair-estimate.txt"
        claims = json.loads(claims_path.read_text())
        policies = json.loads(policies_path.read_text())
        claims[0]["estimated_amount_eur"] = 1900.25
        policies[0]["deductible_eur"] = 350.15
        claims_path.write_text(json.dumps(claims))
        policies_path.write_text(json.dumps(policies))

        discrepant, _ = self.run_claim("CLM-SYN-001", dataset)
        self.assertTrue(discrepant["needs_human_review"])
        self.assertEqual(discrepant["route"], "human_review")
        self.assertTrue(discrepant["fraud_signals"])
        document.write_text(document.read_text().replace("1850 EUR", "1900,25 EUR"))
        covered, _ = self.run_claim("CLM-SYN-001", dataset)
        self.assertEqual(covered["eligible_amount_eur"], 1550.10)

    def test_invalid_decision_citation_is_rejected(self):
        from vericlaim.errors import ClaimError
        from vericlaim.validation import validate_citations

        decision, store = self.run_claim("CLM-SYN-001")
        decision["citations"].append("ev-invented-fact")
        with self.assertRaises(ClaimError) as raised:
            validate_citations(decision, store)
        self.assertEqual(raised.exception.code, "citation_invalid")

    def test_replay_rejects_invalid_store(self):
        _, store = self.run_claim("CLM-SYN-001")
        store["fraud"]["score"] = 2
        self.store_path.write_text(json.dumps(store))
        rejected = cli("replay", self.store_path)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(rejected.stdout, "")
        self.assertEqual(json.loads(rejected.stderr)["error"], "invalid_input")

    def test_replay_rejects_missing_contract_citation(self):
        decisive_clauses = (("CLM-SYN-001", "C-05"), ("CLM-SYN-003", "C-04"), ("CLM-SYN-004", "C-02"))
        for claim_id, clause in decisive_clauses:
            with self.subTest(claim_id=claim_id, clause=clause):
                _, store = self.run_claim(claim_id)
                store["evidences"] = [
                    e for e in store["evidences"] if e.get("attributes", {}).get("clause_id") != clause
                ]
                self.store_path.write_text(json.dumps(store))
                rejected = cli("replay", self.store_path)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertEqual(rejected.stdout, "")
                self.assertEqual(json.loads(rejected.stderr)["error"], "citation_invalid")

    def test_replay_routes_low_confidence_evidence_for_review(self):
        supporting_evidence = (("CLM-SYN-001", "ev-repair-estimate"), ("CLM-SYN-004", "ev-clause-c-02"))
        for claim_id, evidence_id in supporting_evidence:
            with self.subTest(claim_id=claim_id, evidence_id=evidence_id):
                _, store = self.run_claim(claim_id)
                evidence = next(e for e in store["evidences"] if e["evidence_id"] == evidence_id)
                evidence["confidence"] = 0.5
                self.store_path.write_text(json.dumps(store))
                reviewed = cli("replay", self.store_path)
                self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
                outcome = json.loads(reviewed.stdout)
                self.assertEqual(outcome["route"], "human_review")
                self.assertEqual(outcome["decision"], "undetermined")

    def test_resolving_collision_discrepancies_changes_route(self):
        dataset = self.copy_inputs()
        claims_path = dataset / "claims.json"
        claims = json.loads(claims_path.read_text())
        claim = next(row for row in claims if row["claim_id"] == "CLM-SYN-003")
        claim["claim_id"] = "COLLISION-RECHECK"
        cases = [
            (9800, "2026-11-25", 2, "fraud_review"),
            (1850, "2026-11-25", 1, "human_review"),
            (1850, "2026-11-17", 0, "automatic"),
        ]
        for amount, incident_date, signals, route in cases:
            with self.subTest(amount=amount, incident_date=incident_date):
                claim["estimated_amount_eur"] = amount
                claim["incident"]["date"] = incident_date
                claims_path.write_text(json.dumps(claims))
                outcome, _ = self.run_claim(claim["claim_id"], dataset)
                self.assertEqual(outcome["route"], route)
                self.assertEqual(len(outcome["fraud_signals"]), signals)
                self.assertEqual(outcome.get("eligible_amount_eur"), 1100 if signals == 0 else None)

    def test_uncertain_or_collision_related_mechanical_failure_requires_review(self):
        dataset = self.copy_inputs()
        claims_path = dataset / "claims.json"
        claims = json.loads(claims_path.read_text())
        claim = next(row for row in claims if row["claim_id"] == "CLM-SYN-004")
        for description in ("The engine failed after a collision.", "The engine stalled. Cause unknown."):
            with self.subTest(description=description):
                claim["incident"]["description"] = description
                claims_path.write_text(json.dumps(claims))
                outcome, _ = self.run_claim(claim["claim_id"], dataset)
                self.assertEqual(outcome["decision"], "undetermined")
                self.assertEqual(outcome["route"], "human_review")

    def test_additional_breakdown_benefit_requires_policy_review(self):
        dataset = self.copy_inputs()
        policies_path = dataset / "policies.json"
        policies = json.loads(policies_path.read_text())
        policy = next(row for row in policies if row["policy_id"] == "POL-SYN-AUTO-004")
        policy["coverage"].append("mechanical_breakdown")
        policies_path.write_text(json.dumps(policies))
        outcome, _ = self.run_claim("CLM-SYN-004", dataset)
        self.assertEqual(outcome["decision"], "undetermined")
        self.assertEqual(outcome["route"], "human_review")
        self.assertIn("ev-policy-terms", outcome["citations"])

    def with_image(self, description, image_name):
        dataset = self.copy_inputs()
        claims_path = dataset / "claims.json"
        claims = json.loads(claims_path.read_text())
        claims[0]["incident"]["description"] = description
        claims[0]["attachments"] = [image_name, "../sample-claim/repair-estimate.txt"]
        claims_path.write_text(json.dumps(claims))
        return dataset

    def test_damage_is_read_from_the_drawing(self):
        import xml.etree.ElementTree as ET

        dataset = self.with_image("Lateral impact while parking.", "capture.svg")
        root = ET.parse(dataset.parent / "sample-claim" / "damage-left-side.svg").getroot()
        for child in root:
            if child.tag.split("}")[-1] in {"title", "desc", "text"}:
                child.text = "Rear view, no visible damage"
        for expected_damage in ("marked", "unmarked"):
            with self.subTest(expected_damage=expected_damage):
                ET.ElementTree(root).write(dataset / "capture.svg", encoding="utf-8")
                _, store = self.run_claim("CLM-SYN-001", dataset)
                images = [e for e in store["evidences"] if e["source_type"] == "image"]
                self.assertEqual(len(images), 1)
                self.assertEqual(images[0]["attributes"]["view"], "side")
                self.assertEqual(images[0]["attributes"]["damage"], expected_damage)
                self.assertIn("capture.svg", images[0]["source_ref"])
            for child in list(root):
                if child.get("fill") == "#dc4b4b" or child.get("stroke") == "#fff":
                    root.remove(child)

    def test_image_conflict_is_cited_and_reviewable_with_blind_replay(self):
        dataset = self.with_image("The front bumper is visibly dented.", "../sample-claim/damage-front-bumper.svg")
        baseline, baseline_store = self.run_claim("CLM-SYN-001", dataset, "--no-images")
        self.assertEqual(baseline["route"], "automatic")
        self.assertEqual(baseline_store["consistency"]["status"], "consistent")
        decision, store = self.run_claim("CLM-SYN-001", dataset)
        self.assertEqual(store["consistency"]["status"], "inconsistent")
        self.assertEqual(decision["route"], "human_review")
        self.assertEqual(decision["fraud_score"], baseline["fraud_score"])
        cited = [e for e in store["evidences"] if e["evidence_id"] in decision["citations"]]
        self.assertTrue(any(e["source_type"] == "image" for e in cited))
        self.assertIn("ev-form-incident", decision["citations"])
        self.assertIn("front", decision["explanation"].lower())
        shutil.rmtree(dataset.parent)
        replayed = cli("replay", self.store_path)
        self.assertEqual(replayed.returncode, 0, replayed.stderr)
        self.assertEqual(json.loads(replayed.stdout), decision)

    def test_unreadable_image_is_observable(self):
        dataset = self.with_image("The rear bumper is scratched.", "capture.svg")
        (dataset / "capture.svg").write_bytes(b"unreadable image")
        decision, store = self.run_claim("CLM-SYN-001", dataset)
        images = [e for e in store["evidences"] if e["source_type"] == "image"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["attributes"]["damage"], "unknown")
        self.assertNotEqual(store["consistency"]["status"], "inconsistent")
        self.assertEqual(decision["fraud_signals"], [])

    def test_different_view_is_not_a_contradiction(self):
        dataset = self.with_image("The rear bumper has a dent.", "../sample-claim/damage-front-bumper.svg")
        _, store = self.run_claim("CLM-SYN-001", dataset)
        images = [e for e in store["evidences"] if e["source_type"] == "image"]
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0]["attributes"]["view"], "front")
        self.assertEqual(images[0]["attributes"]["damage"], "unmarked")
        self.assertEqual(store["consistency"]["status"], "consistent")

    def test_only_the_matching_view_is_cited_for_the_conflict(self):
        dataset = self.with_image("The side door has no visible damage.", "../sample-claim/damage-rear-view.svg")
        claims_path = dataset / "claims.json"
        claims = json.loads(claims_path.read_text())
        claims[0]["attachments"].append("../sample-claim/damage-left-side.svg")
        claims_path.write_text(json.dumps(claims))
        decision, store = self.run_claim("CLM-SYN-001", dataset)
        images = {row["attributes"]["view"]: row for row in store["evidences"] if row["source_type"] == "image"}
        self.assertEqual(set(images), {"rear", "side"})
        self.assertEqual(store["consistency"]["status"], "inconsistent")
        self.assertIn(images["side"]["evidence_id"], decision["citations"])
        self.assertNotIn(images["rear"]["evidence_id"], decision["citations"])
        self.assertEqual(decision["route"], "human_review")
        self.assertEqual(decision["fraud_signals"], [])

    def test_baseline_store_replays_after_images_are_enabled(self):
        baseline, store = self.run_claim("CLM-SYN-001", DATASET, "--no-images")
        self.assertFalse(any(row["source_type"] == "image" for row in store["evidences"]))
        replayed = cli("replay", self.store_path)
        self.assertEqual(replayed.returncode, 0, replayed.stderr)
        self.assertEqual(json.loads(replayed.stdout), baseline)

    def test_png_export_produces_a_traceable_finding(self):
        from resvg_py import svg_to_bytes

        dataset = self.with_image("No visible damage on the side.", "capture.png")
        svg = (dataset.parent / "sample-claim" / "damage-left-side.svg").read_text()
        png = svg_to_bytes(svg_string=svg, skip_system_fonts=True)
        (dataset / "capture.png").write_bytes(png)
        decision, store = self.run_claim("CLM-SYN-001", dataset)
        image, = [e for e in store["evidences"] if e["source_type"] == "image"]
        self.assertEqual(image["attributes"]["sha256"], sha256(png).hexdigest())
        self.assertEqual(image["attributes"]["damage"], "marked")
        self.assertEqual(image["attributes"]["view"], "side")
        self.assertIn(image["evidence_id"], decision["citations"])
