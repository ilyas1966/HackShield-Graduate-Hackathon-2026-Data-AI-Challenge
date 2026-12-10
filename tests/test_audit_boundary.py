"""Replay and evidence contracts across versions."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from vericlaim.decision import decide
from vericlaim.errors import ClaimError
from vericlaim.extract import build_store

DATA = Path(__file__).resolve().parents[1] / "data/synthetic-dataset"


class BoundaryTests(unittest.TestCase):
    def test_new_store_attributes_each_fraud_signal(self):
        store = build_store(DATA, "CLM-SYN-003", include_images=False)
        self.assertEqual(store["schema_version"], 2)
        findings = store["fraud"]["findings"]
        self.assertEqual(len(findings), 2)
        for finding in findings:
            self.assertIn("ev-repair-estimate", finding["evidence_ids"])
            self.assertIn(finding["reason"], store["fraud"]["signals"])
        altered = copy.deepcopy(store)
        altered["fraud"]["findings"][0]["evidence_ids"] = ["ev-policy-terms"]
        with self.assertRaises(ClaimError):
            decide(altered)

    def test_estimate_field_provenance_checked_at_replay(self):
        store = build_store(DATA, "CLM-SYN-001", include_images=False)
        for change in ("file_digest", "bogus_method", "page_on_text", "missing_line", "changed_excerpt"):
            with self.subTest(change=change):
                broken = copy.deepcopy(store)
                row = next(item for item in broken["evidences"] if item["evidence_id"] == "ev-repair-estimate")
                fields = row["attributes"]
                point = fields["provenance"]["amount_eur"]
                if change == "file_digest":
                    fields["sha256"] = "a" * 64
                elif change == "bogus_method":
                    point["method"] = "guess"
                elif change == "page_on_text":
                    point["page"] = 999
                elif change == "changed_excerpt":
                    point["excerpt"] = "Montant total TTC: 9 EUR"
                else:
                    point.pop("line")
                with self.assertRaises(ClaimError):
                    decide(broken)

    def test_classified_contract_attachment_reaches_arbiter(self):
        with tempfile.TemporaryDirectory() as tmp:
            dossier = Path(tmp)
            text = next((DATA / "contracts").glob("*.md")).read_text()
            (dossier / "endorsement.attachment").write_text(text.replace("C-01", "R.70"))
            (dossier / "cost").write_text("Date du devis: 2029-02-11\nMontant total TTC: 2200 EUR")
            form = {"claim_id": "UNSEEN-R", "domain": "auto",
                    "incident": {"type": "collision", "date": "2029-02-10", "description": "Side impact.",
                                 "estimated_amount_eur": 2200},
                    "policy": {"policy_id": "M-1", "effective_from": "2029-01-01", "effective_to": "2029-12-31",
                               "coverage": ["collision_damage"], "deductible_eur": 200},
                    "attachments": [{"type": "contract", "path": "endorsement.attachment"},
                                    {"type": "document", "path": "cost"}]}
            (dossier / "claim.json").write_text(json.dumps(form))
            result = decide(build_store(dossier, "UNSEEN-R"))
            self.assertIn("R.70", result["citations"])
            self.assertEqual(result["eligible_amount_eur"], 2000)

    def test_degraded_store_has_a_replayable_stage_outcome(self):
        store = build_store(DATA, "CLM-SYN-002", include_images=False)
        decision = decide(store)
        missing, = [x for x in store["stage_outcomes"] if x["stage"] == "repair_extraction"]
        self.assertIn(missing["evidence_id"], decision["citations"])
        self.assertEqual((missing["affected_fact"], missing["consequence"]),
                         ("repair estimate", "review_required"))
        self.assertTrue(missing["source_ref"])
        store["stage_outcomes"] = []
        with self.assertRaises(ClaimError):
            decide(store)

    def test_standalone_dossier_refuses_attachment_outside_its_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            dossier = Path(tmp) / "claim"
            dossier.mkdir()
            form = json.loads((DATA.parent / "sample-claim/claim.json").read_text())
            form["attachments"] = [{"type": "document", "path": "../elsewhere"}]
            (dossier / "claim.json").write_text(json.dumps(form))
            with self.assertRaises(ClaimError) as failure:
                build_store(dossier, form["claim_id"])
            self.assertEqual(failure.exception.code, "invalid_input")
            self.assertIn("outside", str(failure.exception))
