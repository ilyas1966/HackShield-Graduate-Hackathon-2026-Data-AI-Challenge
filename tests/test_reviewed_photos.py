import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from test_cli import DATASET, cli


class ReviewedVisualRoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dataset = self.root / "batch"
        shutil.copytree(DATASET, self.dataset)
        shutil.copy(DATASET.parent / "sample-claim/repair-estimate.txt", self.dataset / "invoice.txt")
        self.image = self.dataset / "vehicle.jpg"
        Image.new("RGB", (200, 160), "grey").save(self.image)
        self.store = self.root / "store.json"

    def run_record(self, statement, verdict, reason, grounded=None, tamper=False):
        claim = json.loads((DATASET / "claims.json").read_text())[0]
        claim.update(claim_id="Unseen-732", attachments=["invoice.txt", self.image.name])
        claim["incident"]["description"] = statement
        (self.dataset / "claims.json").write_text(json.dumps([claim]))
        record = dict(statement=statement, photo_sha256=hashlib.sha256(self.image.read_bytes()).hexdigest(),
                      model_version="fixture-v1", verdict=verdict, reason=reason)
        if grounded is not None:
            payload = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            record["grounding_review"] = dict(assessment_sha256=hashlib.sha256(payload).hexdigest(),
                                              grounded=grounded, reviewer="fixture reviewer",
                                              source_ref="offline review sheet, row 1")
        if tamper:
            record["reason"] += " Changed after review."
        records = self.root / "records.json"
        records.write_text(json.dumps([record]))
        return cli("run", claim["claim_id"], "--dataset", self.dataset, "--photo-records", records,
                   "--save-store", self.store)

    def test_reviewed_material_visual_contradiction_changes_route_and_replays(self):
        result = self.run_record("Both rear lamp covers are intact.", "contradicts",
                                 "The left cover has a visible crack.", True)
        self.assertEqual(result.returncode, 0, result.stderr)
        decision = json.loads(result.stdout)
        self.assertEqual((decision["route"], decision["fraud_score"]), ("human_review", 0))
        self.assertIn("ev-image-2", decision["citations"])
        self.assertIn("assessment-ev-image-2", decision["citations"])
        self.assertIn("ev-form-incident", decision["citations"])
        self.assertIn("visible crack", decision["explanation"])
        store = json.loads(self.store.read_text())
        self.assertEqual(store["consistency"]["status"], "inconsistent")
        shutil.rmtree(self.dataset)
        self.assertEqual(json.loads(cli("replay", self.store).stdout), decision)
        store["photo_assessments"][0]["model_version"] = "other model"
        self.store.write_text(json.dumps(store))
        self.assertNotEqual(cli("replay", self.store).returncode, 0)

    def test_visual_controls(self):
        for statement, verdict, reason, grounded, route, status in [
            ("The left lamp is cracked.", "supports", "The crack is visible.", True, "automatic", "consistent"),
            ("The lamp is cracked, but the car is blue.", "contradicts", "The car is green.", True, "human_review", "ambiguous"),
            ("The car is parked in sunlight.", "contradicts", "The car is in shadow.", True, "automatic", "consistent"),
            ("The left lamp is intact.", "contradicts", "A crack is visible.", False, "human_review", "ambiguous"),
            ("The left lamp is intact.", "contradicts", "A crack is visible.", None, "human_review", "ambiguous"),
            ("The front windscreen is chipped.", "insufficient_evidence", "Outside frame.", True, "human_review", "ambiguous"),
        ]:
            with self.subTest(statement=statement, grounded=grounded):
                result = self.run_record(statement, verdict, reason, grounded)
                self.assertEqual(result.returncode, 0, result.stderr)
                decision = json.loads(result.stdout)
                self.assertEqual((decision["route"], decision["fraud_score"]), (route, 0))
                self.assertEqual(json.loads(self.store.read_text())["consistency"]["status"], status)
                if verdict == "supports":
                    self.assertIn("assessment-ev-image-2", decision["citations"])

    def test_stale_review_cannot_be_applied_to_changed_reason(self):
        result = self.run_record("The left lamp is intact.", "contradicts", "A visible crack.", True, tamper=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("grounding", result.stderr.lower())
