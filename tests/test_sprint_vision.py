"""Exercise real diagram extraction and the recorded/local VLM trust boundary."""

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from vericlaim.errors import ClaimError
from vericlaim.extract import build_store
from vericlaim.vision_agent import analyze_vision, validate_vision

ROOT = Path(__file__).resolve().parents[1]


class VisionSprintTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.batch = self.root / "batch"
        self.batch.mkdir()
        for filename in ("claims.json", "policies.json"):
            shutil.copy(ROOT / "data/synthetic-dataset" / filename, self.batch)
        shutil.copytree(
            ROOT / "data/synthetic-dataset/contracts", self.batch / "contracts"
        )
        shutil.copy(
            ROOT / "data/sample-claim/damage-left-side.svg", self.batch / "side.svg"
        )
        Image.new("RGB", (192, 192), "grey").save(self.batch / "unknown.jpg")

    def dossier(self, description, workshop, files):
        (self.batch / "estimate.txt").write_text(
            "Repair estimate\nEstimate total: 1850 EUR\nEstimate date: 2026-11-18\n"
            + workshop
        )
        path = self.batch / "claims.json"
        claim = json.loads(path.read_text())[0]
        claim["claim_id"] = "UNSEEN-VISION"
        claim["incident"]["description"] = description
        claim["attachments"] = [*files, "estimate.txt"]
        path.write_text(json.dumps([claim]))
        return build_store(self.batch, claim["claim_id"])

    def test_workshop_change_uses_estimate_line_and_image_and_survives_blind_validation(
        self,
    ):
        for statement, expected in [
            ("The side is damaged.", "ok"),
            ("The side is intact.", "review"),
        ]:
            with self.subTest(statement=statement):
                store = self.dossier(
                    "Collision during parking.", statement, ["side.svg"]
                )
                result = analyze_vision(store, self.batch)
                self.assertEqual(result["status"], expected)
                self.assertIn("ev-repair-estimate", result["citations"])
                self.assertIn("ev-image-1", result["citations"])
                (row,) = result["details"]["comparisons"]
                self.assertEqual(row["statement_ref"], "estimate.txt#L4")
                self.assertEqual(row["statement"], statement)
                self.assertEqual(
                    row["photo_sha256"], store["evidences"][-1]["attributes"]["sha256"]
                )
                validate_vision(result, json.loads(json.dumps(store)))
                bad = copy.deepcopy(result)
                bad["details"]["comparisons"][0]["statement"] += " changed"
                with self.assertRaises(ClaimError):
                    validate_vision(bad, store)

    def test_unknown_photo_abstains_for_material_claim_without_contacting_provider(
        self,
    ):
        store = self.dossier("The right rear lamp is broken.", "", ["unknown.jpg"])
        with patch(
            "socket.socket.connect", side_effect=AssertionError("network request")
        ):
            result = analyze_vision(store, self.batch)
            self.assertEqual(result["status"], "review")
            (check,) = result["details"]["comparisons"]
            self.assertEqual(check["verdict"], "insufficient_evidence")
            self.assertFalse(check["grounded"])
            self.assertEqual(
                check["statement_ref"], "claims.json#/0/incident/description"
            )
            validate_vision(result, store)

    def test_local_provider_failure_persists_evidence_and_replays(self):
        store = self.dossier("The side door is dented.", "", ["unknown.jpg"])
        result = analyze_vision(
            store,
            self.batch,
            local_model=self.root / "absent.gguf",
            local_projector=self.root / "absent-projection.gguf",
        )
        self.assertEqual(result["status"], "failed")
        (check,) = result["details"]["comparisons"]
        self.assertIn("ev-image-1", result["citations"])
        self.assertEqual(check["verdict"], "insufficient_evidence")
        shutil.rmtree(self.batch)
        validate_vision(result, store)

    def test_distinct_photos_keep_distinct_provenance(self):
        store = self.dossier("The side is damaged.", "", ["unknown.jpg", "side.svg"])
        result = analyze_vision(store, self.batch)
        rows = result["details"]["comparisons"]
        self.assertEqual(len({row["photo_sha256"] for row in rows}), 2)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(
            [row["verdict"] for row in rows], ["insufficient_evidence", "supports"]
        )

    def test_recorded_verdict_is_bound_to_exact_pair_without_raw_image_at_replay(self):
        from vericlaim.analysis import enrich_store
        from vericlaim.decision import decide

        store = self.dossier(
            "Both rear lamp covers are complete and intact.", "", ["unknown.jpg"]
        )
        # Test-only synthetic store using the release's known photo identity. Live source
        # extraction is exercised separately with the locally installed VehiDE photo.
        image = next(r for r in store["evidences"] if r["source_type"] == "image")
        archive = json.loads((ROOT / "data/vlm-demo/direct-responses.json").read_text())
        pair = next(
            r
            for r in archive
            if r["statement"] == "Both rear lamp covers are complete and intact."
        )
        image["attributes"]["sha256"] = pair["photo_sha256"]
        self.assertEqual(decide(store)["route"], "automatic")
        enrich_store(store, self.batch, [])
        result = decide(store)
        self.assertEqual(result["route"], "human_review")
        self.assertEqual(result["fraud_score"], 0)
        self.assertNotIn("eligible_amount_eur", result)
        check = store["specialist_findings"][-1]["details"]["comparisons"][0]
        self.assertEqual(
            (check["mode"], check["grounded"], check["verdict"]),
            ("recorded", True, "contradicts"),
        )
        with patch.object(
            Path,
            "read_text",
            side_effect=AssertionError("A replay must use stored evidence"),
        ):
            self.assertEqual(decide(store), result)

    def test_workshop_conflict_changes_final_route_and_replays(self):
        from vericlaim.analysis import enrich_store
        from vericlaim.decision import decide

        for text, route in [
            ("The side is intact.", "human_review"),
            ("The side is damaged.", "automatic"),
        ]:
            store = self.dossier("Collision during parking.", text, ["side.svg"])
            self.assertEqual(decide(store)["route"], "automatic")
            enrich_store(store, self.batch, [])
            decision = decide(store)
            self.assertEqual(decision["route"], route)
            self.assertEqual(decision["fraud_score"], 0)
            self.assertEqual(decide(json.loads(json.dumps(store))), decision)
