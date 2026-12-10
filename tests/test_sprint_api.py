import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from backend.app.config import ROOT, Settings
from backend.app.main import create_app


class ClaimApiTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = TestClient(
            create_app(Settings(self.root, ("http://localhost:5173",)))
        )

    def test_four_official_dispositions_and_letters(self):
        for number, route in enumerate(
            ("automatic", "human_review", "fraud_review", "automatic"), 1
        ):
            key = f"CLM-SYN-00{number}"
            prefix = "/api/claims/" + key
            response = self.client.post(prefix + "/analysis")
            self.assertEqual(response.status_code, 200, response.text)
            data = response.json()
            self.assertEqual(data["decision"]["route"], route)
            self.assertEqual(
                self.client.get(prefix + "/decision").json(), data["decision"]
            )
            letter = self.client.get(prefix + "/letter").json()
            self.assertIn(key, letter["body"])
            self.assertEqual(
                self.client.get(prefix + "/letter/download").text, letter["body"]
            )
            self.assertEqual("EUR 1,550.00" in letter["body"], number == 1)
            if number == 2:
                self.assertIn("itemized, dated repair estimate", letter["body"])
            if number == 4:
                self.assertIn("C-02", letter["body"])
                self.assertNotIn("EUR", letter["body"])
            if number == 3:
                self.assertIn("referred for specialist review", letter["body"])

    def test_upload_rejects_traversal_duplicates_and_wrong_type(self):
        form = {
            "claim_id": "X",
            "incident": {
                "type": "collision",
                "date": "2026-11-17",
                "description": "Collision.",
                "estimated_amount_eur": 500,
            },
        }
        for files in [
            [("../outside.txt", b"quote")],
            [("fake.pdf", b"plain text")],
            [("x.txt", b"hello"), ("X.txt", b"again")],
        ]:
            response = self.client.post(
                "/api/claims",
                data={"dossier": json.dumps(form)},
                files=[("files", (name, data)) for name, data in files],
            )
            self.assertEqual(response.status_code, 422, response.text)
            self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(
            self.client.post(
                "/api/claims", headers={"origin": "https://untrusted.example"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get("/api/claims/unknown/evidence").status_code, 404
        )

    def test_invalid_snapshot_does_not_block_unrelated_replays(self):
        key = "CLM-SYN-001"
        self.client.post(f"/api/claims/{key}/analysis")
        path = self.root / key / "store.json"
        store = json.loads(path.read_text())
        store["specialist_findings"][0]["summary"] = "unverified"
        path.write_text(json.dumps(store))
        catalog = self.client.get("/api/claims")
        self.assertEqual(catalog.status_code, 200)
        by_id = {item["id"]: item for item in catalog.json()}
        self.assertEqual(by_id[key]["status"], "invalid")
        self.assertIsNone(by_id[key]["route"])
        self.assertEqual(by_id["R65"]["route"], "human_review")
        self.assertEqual(self.client.get(f"/api/claims/{key}/letter").status_code, 422)

    def test_uploaded_audio_is_classified_and_changes_blind_decision(self):
        from unittest.mock import patch

        from vericlaim.audio_agent import Segment, Transcript
        from vericlaim.decision import decide

        fixture = json.loads(
            (ROOT / "evaluation/contract-sprint/challenge.json").read_text()
        )
        form = fixture["form"]
        form.pop("attachments")
        audio = (ROOT / "evaluation/sprint/audio/door-intact.wav").read_bytes()
        for text, route in [
            ("The door is intact.", "human_review"),
            ("The door is broken.", "automatic"),
        ]:
            response = self.client.post(
                "/api/claims",
                data={"dossier": json.dumps(form)},
                files=[
                    ("files", ("motor.md", fixture["policy"])),
                    (
                        "files",
                        ("workshop.txt", fixture["workshop"] + "The door is broken."),
                    ),
                    ("files", ("statement.wav", audio)),
                ],
            )
            self.assertEqual(response.status_code, 201, response.text)
            key = response.json()["id"]
            transcript = Transcript(
                model="mock-test",
                segments=[Segment(start_ms=50, end_ms=850, text=text)],
            )
            with patch("vericlaim.audio_agent.transcribe", return_value=transcript):
                res = self.client.post(f"/api/claims/{key}/analysis")
            self.assertEqual(res.status_code, 200, res.text)
            store = res.json()["store"]
            self.assertIn(
                "audio_statement",
                [entry["role"] for entry in store["attachment_manifest"]],
            )
            (self.root / key / "statement.wav").unlink()
            decision = decide(store)
            self.assertEqual(decision["route"], route)
            self.assertEqual(decision["fraud_score"], 0)
            self.assertIn("ev-repair-estimate", decision["citations"])
            self.assertTrue(
                any(ref.startswith("ev-audio-") for ref in decision["citations"])
            )

    def test_replay_from_recorded_store_and_incomplete_upload(self):
        case = self.client.get("/api/claims/R65/decision").json()
        archived = json.loads(
            (ROOT / "evaluation/routing/paired-02/runs/R65-C.json").read_text()
        )["output"]
        for field in ("citations", "route", "context_review", "fraud_score"):
            self.assertEqual(case[field], archived[field])
        form = {
            "claim_id": "X",
            "incident": {
                "type": "collision",
                "date": "2026-11-17",
                "description": "Collision.",
                "estimated_amount_eur": 500,
            },
        }
        uploaded = self.client.post("/api/claims", data={"dossier": json.dumps(form)})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        prefix = "/api/claims/" + uploaded.json()["id"]
        self.assertEqual(self.client.get(prefix + "/letter").status_code, 409)
        response = self.client.post(prefix + "/analysis")
        self.assertEqual(response.json()["decision"]["route"], "human_review")
        self.assertFalse(response.json()["store"]["contract_finding"]["issues"] == [])

    def test_analysis_exposes_exact_replayable_snapshot(self):
        from vericlaim.decision import decide

        for key in ("R65", "CLM-SYN-001"):
            prefix = "/api/claims/" + key
            response = self.client.post(prefix + "/analysis").json()
            store = self.client.get(prefix + "/evidence").json()
            self.assertEqual(
                json.dumps(response["store"], sort_keys=True),
                json.dumps(store, sort_keys=True),
            )
            self.assertEqual(response["decision"], decide(store))

    def test_uploaded_dossier_invalid_limits_and_web_path(self):
        form = {
            "claim_id": "Synthetic",
            "incident": {
                "type": "collision",
                "date": "2026-11-17",
                "description": "Collision.",
                "estimated_amount_eur": 500,
            },
            "policy": {"policy_id": "P", "contract_ref": "../other.md"},
        }
        res = self.client.post("/api/claims", data={"dossier": json.dumps(form)})
        self.assertEqual(res.status_code, 422)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(
            self.client.post("/api/claims", data={"dossier": "{}"}).status_code, 422
        )
        test_client = TestClient(
            create_app(Settings(self.root, (), max_file=8, max_request=4096))
        )
        form.pop("policy")
        res = test_client.post(
            "/api/claims",
            data={"dossier": json.dumps(form)},
            files={"files": ("estimate.txt", b"0123456789")},
        )
        self.assertEqual(res.status_code, 422)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(self.client.get("/openapi.json").status_code, 200)
