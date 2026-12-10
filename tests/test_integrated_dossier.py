"""One unseen dossier traverses classification, OCR, contracts, photo review and replay."""
import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image
from test_cli import cli


class IntegratedDossierTests(unittest.TestCase):
    def test_scan_and_reviewed_photo_feed_separate_decision_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dossier = root / "dossier"
            dossier.mkdir()
            scans = Path(__file__).parent / "fixtures/documents"
            shutil.copyfile(scans / "mixed.pdf", dossier / "incoming-19")
            (dossier / "terms.md").write_text(
                "## Article COVER.11 - Collision damage\n"
                "Collision damage is covered when the incident occurs between the policy effective dates "
                "and the reported damage is consistent with the declared event.\n\n"
                "## Article EXCESS.31 - Deductible\n"
                "For a covered collision, subtract the policy deductible from the eligible repair amount.\n"
            )
            photo = dossier / "incoming-32"
            Image.new("RGB", (200, 160), "gray").save(photo, format="JPEG")
            statement = "Both rear lamp covers are intact."
            claim = {"domain": "auto", "claim_id": "NEW-7", "incident": {"type": "collision",
                     "date": "2026-01-01", "description": statement, "estimated_amount_eur": 1690},
                     "policy": {"policy_id": "MOTOR-K", "coverage": ["collision_damage"], "deductible_eur": 210,
                                "effective_from": "2025-01-01", "effective_to": "2030-12-31", "contract_ref": "terms.md"},
                     "attachments": [{"type": "document", "path": "incoming-19"},
                                     {"type": "image", "path": "incoming-32"}]}
            (dossier / "claim.json").write_text(json.dumps(claim))
            args = ["run", "NEW-7", "--dataset", dossier, "--save-store", root / "store.json"]
            control = cli(*args)
            self.assertEqual(control.returncode, 0, control.stderr)
            paid = json.loads(control.stdout)
            self.assertEqual(paid.get("eligible_amount_eur"), 1480, paid)
            self.assertTrue({"COVER.11", "EXCESS.31"}.issubset(paid["citations"]))
            record = {"statement": statement, "photo_sha256": hashlib.sha256(photo.read_bytes()).hexdigest(),
                      "model_version": "recorded-integration-fixture", "verdict": "contradicts",
                      "reason": "One rear cover has a visible crack."}
            payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
            record["grounding_review"] = {"assessment_sha256": hashlib.sha256(payload).hexdigest(), "grounded": True,
                                          "reviewer": "fixture reviewer", "source_ref": "integration fixture"}
            records = dossier / "records.json"
            records.write_text(json.dumps([record]))
            checked = cli(*args, "--photo-records", records)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            decision = json.loads(checked.stdout)
            self.assertEqual((decision["route"], decision["fraud_score"]), ("human_review", 0))
            self.assertNotIn("eligible_amount_eur", decision)
            store = json.loads((root / "store.json").read_text())
            estimate = next(r for r in store["evidences"] if r["evidence_id"] == "ev-repair-estimate")
            self.assertEqual(estimate["attributes"]["provenance"]["amount_eur"]["method"], "ocr")
            self.assertIn(store["photo_assessments"][0]["assessment_id"], decision["citations"])
            shutil.rmtree(dossier)
            replay = cli("replay", root / "store.json")
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertEqual(json.loads(replay.stdout), decision)
