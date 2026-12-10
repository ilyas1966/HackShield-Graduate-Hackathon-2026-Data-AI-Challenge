"""Acceptance for policy-scoped retrieval, local contract questions and blind validation."""

import copy
import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from vericlaim.decision import decide
from vericlaim.errors import ClaimError
from vericlaim.extract import build_store

ROOT = Path(__file__).resolve().parents[1]
CHALLENGE = ROOT / "evaluation/contract-sprint/challenge.json"


def dossier(folder, case):
    challenge = json.loads(CHALLENGE.read_text())
    form = challenge["form"]
    form["incident"]["description"] = case.get(
        "description", form["incident"]["description"]
    )
    (folder / "claim.json").write_text(json.dumps(form))
    (folder / "workshop.txt").write_text(challenge["workshop"])
    (folder / "motor.md").write_text(challenge["policy"] + case.get("append", ""))
    if "other_policy" in case:
        (folder / "other.md").write_text(case["other_policy"])
    return build_store(folder, form["claim_id"])


class ContractSprintTests(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads(CHALLENGE.read_text())["cases"]
        self.assertEqual(
            hashlib.sha256(CHALLENGE.read_bytes()).hexdigest(),
            CHALLENGE.with_name("freeze.sha256").read_text().split()[0],
        )

    def test_retrieved_endorsement_and_missing_model_use_real_store(self):
        from vericlaim.contract_rag import analyze_contract, validate_contract

        for case in self.cases[:3]:
            with self.subTest(case=case["id"]), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                store = dossier(folder, case)
                result = analyze_contract(store, folder, model_path=None)
                ranked = result["details"]["passages"]
                self.assertTrue(
                    set(case["required_clauses"]).issubset(
                        {row["clause_id"] for row in ranked}
                    )
                )
                self.assertFalse(
                    set(case.get("forbidden_clauses", ())).intersection(
                        {row["clause_id"] for row in ranked}
                    )
                )
                self.assertEqual(decide(store)["route"], case["expected_route"])
                self.assertEqual(
                    result["status"],
                    "review" if case["expected_route"] == "human_review" else "ok",
                )
                (folder / "motor.md").unlink()
                validate_contract(result, store)
                result["details"]["passages"][0]["excerpt"] += " Wrong terms."
                with self.assertRaises(ClaimError):
                    validate_contract(result, store)

    def test_unrelated_retrieved_clause_is_not_a_decision_ground(self):
        from vericlaim.analysis import enrich_store

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = dossier(folder, self.cases[0])
            enrich_store(store, folder, [])
            retrieved = store["specialist_findings"][0]["details"]["passages"]
            self.assertIn("MECH-C", [row["clause_id"] for row in retrieved])
            decision = decide(store)
            self.assertNotIn("ev-clause-mech-c", decision["citations"])
            self.assertIn("DED-B", decision["citations"])

    def test_citation_bound_question_and_failed_provider_abstain(self):
        from vericlaim.contract_rag import analyze_contract, validate_contract

        def mock_provider(packet):
            exclusion = next(
                row for row in packet["passages"] if row["clause_id"] == "MECH-C"
            )
            return {
                "question": "Did a collision cause the repair, or did the vehicle fail mechanically?",
                "policy_passage": exclusion["passage_id"],
                "claim_fact": "ev-form-incident",
            }

        def broken_provider(packet):
            raise TimeoutError()

        def false_citation(packet):
            return {
                "question": "Is this loss covered?",
                "policy_passage": "external",
                "claim_fact": "ev-form-incident",
            }

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = dossier(folder, self.cases[3])
            self.assertEqual(decide(store)["route"], "automatic")
            review = analyze_contract(
                store, folder, reasoner=mock_provider, model_id="mock-test"
            )
            self.assertEqual(review["status"], "review")
            self.assertIn("ev-clause-mech-c", review["citations"])
            validate_contract(review, store)
            corrupt = copy.deepcopy(review)
            corrupt["status"] = "ok"
            with self.assertRaises(ClaimError):
                validate_contract(corrupt, store)
            for provider in (false_citation, broken_provider):
                failure = analyze_contract(
                    store, folder, reasoner=provider, model_id="mock-test"
                )
                self.assertEqual(failure["status"], "failed")
                validate_contract(failure, store)

    def test_pdf_wording_from_native_text_and_scan_replays(self):
        import shutil

        from vericlaim.analysis import enrich_store

        for method, name in [
            ("native", "policy-native.pdf"),
            ("ocr", "policy-scan.pdf"),
        ]:
            with self.subTest(method=method), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                dossier(folder, self.cases[0])
                form = json.loads((folder / "claim.json").read_text())
                form["policy"].pop("contract_ref")
                form["attachments"].append({"type": "document", "path": name})
                (folder / "claim.json").write_text(json.dumps(form))
                shutil.copy(
                    ROOT / "tests/fixtures/sprint-policies" / name, folder / name
                )
                store = build_store(folder, form["claim_id"])
                enrich_store(store, folder, [])
                self.assertEqual(store["attachment_manifest"][-1]["role"], "policy_contract")
                passages = store["specialist_findings"][0]["details"]["passages"]
                self.assertTrue(passages)
                self.assertTrue(
                    all(
                        p["first_page"] == 1 and method in p["extraction_methods"]
                        for p in passages
                    )
                )
                original = decide(store)
                self.assertEqual(original["eligible_amount_eur"], 1330)
                (folder / name).unlink()
                self.assertEqual(original, decide(json.loads(json.dumps(store))))

    def test_question_changes_arbitration_and_prevents_payment(self):
        from vericlaim.contract_rag import analyze_contract

        def proposal(packet):
            clause = next(p for p in packet["passages"] if p["clause_id"] == "MECH-C")
            return {
                "question": "Does the mechanical exclusion apply?",
                "policy_passage": clause["passage_id"],
                "claim_fact": "ev-form-incident",
            }

        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            store = dossier(folder, self.cases[3])
            self.assertEqual(decide(store)["route"], "automatic")
            store["specialist_version"] = 1
            store["specialist_findings"] = [
                analyze_contract(store, folder, reasoner=proposal, model_id="mock-test")
            ]
            result = decide(store)
            self.assertEqual(result["route"], "human_review")
            self.assertIn("ev-clause-mech-c", result["citations"])
            self.assertNotIn("eligible_amount_eur", result)
