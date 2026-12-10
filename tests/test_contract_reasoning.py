"""Run unseen policy wording, identifiers and document bindings through the CLI."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ContractReasoningTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dossier = Path(temp.name)
        self.contract = self.dossier / "wording-2029.md"
        self.policy = {"policy_id": "MOTOR-97", "coverage": ["collision_damage"], "deductible_eur": 190,
                       "effective_from": "2029-01-01", "effective_to": "2029-12-31",
                       "contract_ref": self.contract.name}
        self.claim = {"domain": "auto", "claim_id": "TEST-RENUMBERED", "policy": self.policy,
                      "incident": {"type": "collision", "description": "Collision with a barrier.",
                                   "estimated_amount_eur": 1320, "date": "2029-04-02"},
                      "attachments": [{"type": "pdf", "path": "workshop.txt"}]}
        original, = (ROOT / "data/synthetic-dataset/contracts").glob("*.md")
        text = original.read_text()
        for old, new in (("C-01", "MOTOR.14"), ("C-05", "EXCESS_7")):
            text = text.replace(old, new)
        self.contract.write_text(text)
        (self.dossier / "workshop.txt").write_text("Montant total TTC: 1320 EUR\nDate du devis: 2029-04-05\n")
        self.saved = self.dossier / "store.json"

    def run_claim(self):
        (self.dossier / "claim.json").write_text(json.dumps(self.claim))
        run = subprocess.run([sys.executable, "-m", "vericlaim", "run", self.claim["claim_id"],
                              "--dataset", self.dossier, "--save-store", self.saved],
                             cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout), json.loads(self.saved.read_text())

    def test_policy_bound_to_unseen_name_and_identifiers(self):
        (self.dossier / "unrelated.md").write_text("## Clause BAD - Deductible\nA different policy applies.")
        result, store = self.run_claim()
        self.assertEqual(result["eligible_amount_eur"], 1130)
        self.assertTrue({"MOTOR.14", "EXCESS_7"}.issubset(result["citations"]))
        self.assertIn("contract_finding", store)
        self.assertIn(self.contract.name, next(r["source_ref"] for r in store["evidences"]
                                               if r.get("attributes", {}).get("clause_id") == "EXCESS_7"))

    def test_supported_equivalent_rule_and_inventory_binding(self):
        original = "When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount."
        self.contract.write_text(self.contract.read_text().replace(
            original, "For a covered collision, subtract the policy deductible from the eligible repair amount."))
        result, store = self.run_claim()
        self.assertEqual(result["eligible_amount_eur"], 1130)
        self.assertEqual(store["contract_finding"]["eligible_amount_eur"], 1130)
        row = next(r for r in store["evidences"] if r.get("attributes", {}).get("clause_id") == "EXCESS_7")
        row["attributes"]["document_sha256"] = "0" * 64
        self.saved.write_text(json.dumps(store))
        replay = subprocess.run([sys.executable, "-m", "vericlaim", "replay", self.saved],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertNotEqual(replay.returncode, 0)
        self.assertEqual(json.loads(replay.stderr)["error"], "citation_invalid")

    def test_contradictory_endorsement_and_modified_exclusion(self):
        with self.contract.open("a") as contract:
            contract.write("\n\n## Clause RIDER-1 - Deductible amendment\nThe collision deductible is waived.")
        result, _ = self.run_claim()
        self.assertEqual(result["route"], "human_review")
        self.assertTrue({"EXCESS_7", "RIDER-1"}.issubset(result["citations"]))
        self.assertNotIn("eligible_amount_eur", result)
        self.claim["incident"].update(type="mechanical_failure", description="Mechanical breakdown without a collision.")
        self.contract.write_text(self.contract.read_text().replace("is excluded from", "is covered under"))
        result, _ = self.run_claim()
        self.assertEqual(result["route"], "human_review")

    def test_qualified_section_title_cannot_authorize_a_payout(self):
        self.contract.write_text(self.contract.read_text().replace(
            "EXCESS_7 - Deductible", "EXCESS_7 - Deductible for commercial vehicles only"))
        result, _ = self.run_claim()
        self.assertEqual(result["route"], "human_review")
        self.assertIn("EXCESS_7", result["citations"])
        self.assertNotIn("eligible_amount_eur", result)

    def test_unversioned_store_replays_without_manifest_or_new_clause_metadata(self):
        def row(evidence_id, source_type, attributes, claim="Recorded fact"):
            return {"evidence_id": evidence_id, "source_type": source_type, "source_ref": "archived",
                    "claim": claim, "confidence": 1, "attributes": attributes}

        evidence = [
            row("ev-form-incident", "form", self.claim["incident"]),
            row("ev-form-amount", "form", {"amount_eur": 1320}),
            row("ev-policy-terms", "contract", self.policy),
            row("ev-repair-estimate", "pdf", {"amount_eur": 1320, "date": "2029-04-05"}),
            row("ev-clause-c-01", "contract", {"clause_id": "C-01"}, "Archived collision clause"),
            row("ev-clause-c-05", "contract", {"clause_id": "C-05"},
                "When a covered claim is accepted, the deductible stated in the policy is subtracted from the eligible repair amount."),
        ]
        self.saved.write_text(json.dumps({"claim_id": "ARCHIVED", "domain": "auto", "evidences": evidence,
                                         "fraud": {"score": 0, "signals": []},
                                         "consistency": {"status": "consistent", "issues": []}}))
        self.contract.unlink()
        replay = subprocess.run([sys.executable, "-m", "vericlaim", "replay", self.saved],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(replay.stdout)["eligible_amount_eur"], 1130)

    def test_absent_applicable_clause_and_ambiguous_document(self):
        self.contract.write_text("## Clause POST-9 - Postal address\nMail invoices to your insurance agent.")
        result, _ = self.run_claim()
        self.assertEqual(result["route"], "human_review")
        self.assertNotIn("POST-9", result["citations"])
        self.policy.pop("contract_ref")
        (self.dossier / "contracts").mkdir()
        for name in ("spring.md", "winter.md"):
            shutil.copyfile(self.contract, self.dossier / "contracts" / name)
        result, _ = self.run_claim()
        self.assertEqual(result["route"], "human_review")
        self.assertIn("ambiguous", result["explanation"].lower())

    def test_frozen_contract_retrieval_challenge(self):
        original = self.contract.read_text()
        scenarios = [
            ("ordinary", "", "automatic", {"MOTOR.14", "EXCESS_7"}),
            ("paraphrase", "\n## Article E19 - Excess\nThe insured bears the first portion of each loss.",
             "human_review", {"EXCESS_7", "E19"}),
            ("linked exception", "\n## Article S12 - Special conditions\nThis provision overrides Article EXCESS_7. See Section Q28."
             "\n## Section Q28 - Municipal vehicles\nThe insured owes nothing for this class of vehicle.",
             "human_review", {"EXCESS_7", "S12", "Q28"}),
            ("negated amendment", "\n## Article V17 - Exception\nClause MOTOR.14 does not apply to hired vehicles.",
             "human_review", {"MOTOR.14", "V17"}),
        ]
        for name, extra, route, expected in scenarios:
            with self.subTest(name=name):
                self.contract.write_text(original + "\n" + extra)
                result, store = self.run_claim()
                self.assertEqual(result["route"], route)
                self.assertTrue(expected <= set(store["contract_finding"]["citations"]), result["citations"])
                self.assertEqual("eligible_amount_eur" in result, route == "automatic")
                self.contract.unlink()
                replay = subprocess.check_output([sys.executable, "-m", "vericlaim", "replay", self.saved], cwd=ROOT)
                self.assertEqual(json.loads(replay), result)
