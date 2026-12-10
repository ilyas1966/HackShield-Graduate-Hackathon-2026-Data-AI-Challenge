import base64
import hashlib
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from test_cli import DATASET, cli


class DirectAssessmentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dataset = self.root / "claims"
        shutil.copytree(DATASET, self.dataset)
        self.photo = self.dataset / "front.jpg"
        Image.new("RGB", (320, 224), "grey").save(self.photo)
        self.statement = "  The left lamp is cracked.  "
        claims = json.loads((self.dataset / "claims.json").read_text())
        claims[0]["incident"]["description"] = self.statement
        claims[0]["attachments"] = [self.photo.name]
        (self.dataset / "claims.json").write_text(json.dumps(claims))
        self.record = dict(statement=self.statement, photo_sha256=hashlib.sha256(self.photo.read_bytes()).hexdigest(),
                           model_version="reported-version-001", verdict="insufficient_evidence",
                           reason="The lamp is outside the frame.")
        self.records = self.root / "recordings.json"
        self.records.write_text(json.dumps([self.record]))
        self.store = self.root / "store.json"
        self.args = ["run", claims[0]["claim_id"], "--dataset", self.dataset, "--save-store", self.store]

    def test_recorded_cli_links_exact_inputs_and_replays_without_files(self):
        result = cli(*self.args, "--photo-records", self.records)
        self.assertEqual(result.returncode, 0, result.stderr)
        store = json.loads(self.store.read_text())
        assessment, = store["photo_assessments"]
        self.assertEqual({k: assessment[k] for k in self.record}, self.record)
        self.assertEqual(assessment["photo_evidence_id"], "ev-image-1")
        self.assertEqual(assessment["statement_ref"], "claims.json#/0/incident/description")
        self.assertEqual(assessment["mode"], "recorded")
        self.assertEqual(json.loads(result.stdout)["photo_assessments"], [assessment])
        self.records.unlink()
        self.photo.unlink()
        replay = cli("replay", self.store)
        self.assertEqual(json.loads(replay.stdout), json.loads(result.stdout))
        for key in ("statement", "photo_sha256", "photo_evidence_id", "statement_ref", "model_version"):
            with self.subTest(key=key):
                broken = dict(assessment)
                broken[key] = " " if key == "model_version" else "incorrect"
                self.store.write_text(json.dumps(dict(store, photo_assessments=[broken])))
                self.assertNotEqual(cli("replay", self.store).returncode, 0)

    def test_recorded_mode_requires_exact_text_and_photo_bytes(self):
        for key, value in (("statement", self.statement.strip()), ("photo_sha256", "1"*64)):
            self.records.write_text(json.dumps([dict(self.record, **{key:value})]))
            result = cli(*self.args, "--photo-records", self.records)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("recording", result.stderr.lower())
            self.assertFalse(self.store.exists())

    def test_live_transport_uses_exact_bytes_statement_and_reported_version(self):
        from vericlaim.direct_photo import live_assessment
        response = {"modelVersion": "actual-revision", "candidates": [{"finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({"verdict":"supports", "reason":"Visible crack."})}]}}]}
        with patch.dict("os.environ", GEMINI_API_KEY="test-key"), patch("vericlaim.direct_photo.urlopen") as send:
            send.return_value = BytesIO(json.dumps(response).encode())
            answer = live_assessment(self.statement, self.photo.read_bytes())
            payload = json.loads(send.call_args.args[0].data)
            text, image = payload["contents"][0]["parts"]
            self.assertEqual(json.loads(text["text"].split("Claim statement: ")[1]), self.statement)
            self.assertEqual(base64.b64decode(image["inlineData"]["data"]), self.photo.read_bytes())
            self.assertEqual(answer["model_version"], "actual-revision")

    def test_live_response_requires_verdict_reason_and_reported_model_version(self):
        from vericlaim.direct_photo import live_assessment
        from vericlaim.errors import ClaimError

        for verdict, reason, version in (("unknown", "visible", "v"),
                                         ("supports", " ", "v"),
                                         ("contradicts", "visible", " ")):
            with self.subTest(verdict=verdict, version=version):
                response = {"modelVersion": version, "candidates": [{"finishReason": "STOP",
                    "content": {"parts": [{"text": json.dumps(dict(verdict=verdict, reason=reason))}]}}]}
                with patch.dict("os.environ", GEMINI_API_KEY="test-key"), patch("vericlaim.direct_photo.urlopen") as send:
                    send.return_value = BytesIO(json.dumps(response).encode())
                    with self.assertRaises(ClaimError) as caught:
                        live_assessment(self.statement, self.photo.read_bytes())
                    self.assertEqual(caught.exception.code, "invalid_model_response")

    def test_partial_gemini_failure_saves_store_and_replays_as_human_review(self):
        from vericlaim.__main__ import main

        # First establish that the same complete dossier ordinarily routes automatically.
        shutil.copy(DATASET.parent / "sample-claim/repair-estimate.txt", self.dataset)
        second = self.dataset / "rear.jpg"
        Image.new("RGB", (320, 224), "blue").save(second)
        path = self.dataset / "claims.json"
        claims = json.loads(path.read_text())
        claims[0]["attachments"] = [self.photo.name, second.name, "repair-estimate.txt"]
        path.write_text(json.dumps(claims))
        self.assertEqual(json.loads(cli(*self.args).stdout)["route"], "automatic")

        unavailable = HTTPError("https://example.invalid", 503, "Unavailable", {}, None)
        good = {"modelVersion": "actual-revision", "candidates": [{"finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps({"verdict":"supports", "reason":"Visible crack."})}]}}]}
        for first, expected in ((unavailable, "photo_verification_unavailable"),
                                (BytesIO(b"{}"), "invalid_model_response")):
            with self.subTest(expected=expected):
                output, errors = StringIO(), StringIO()
                with patch.dict("os.environ", GEMINI_API_KEY="offline-test"), patch(
                    "vericlaim.direct_photo.urlopen", side_effect=[first, BytesIO(json.dumps(good).encode())]
                ), redirect_stdout(output), redirect_stderr(errors):
                    code = main([*map(str, self.args), "--verify-photos"])
                self.assertEqual(code, 0, errors.getvalue())
                decision = json.loads(output.getvalue())
                self.assertEqual((decision["route"], decision["decision"]), ("human_review", "undetermined"))
                self.assertEqual(decision["fraud_signals"], [])
                self.assertIn("ev-image-1", decision["citations"])
                store = json.loads(self.store.read_text())
                failure, = store["photo_verification_failures"]
                self.assertEqual(failure["status"], "extraction_failed")
                self.assertEqual(failure["error_code"], expected)
                self.assertEqual(failure["statement"], self.statement)
                self.assertEqual(failure["photo_sha256"], self.record["photo_sha256"])
                self.assertEqual(failure["photo_evidence_id"], "ev-image-1")
                self.assertNotIn("verdict", failure)
                self.assertEqual(store["photo_assessments"][0]["photo_evidence_id"], "ev-image-2")
                self.assertIn("ev-repair-estimate", {r["evidence_id"] for r in store["evidences"]})
                self.assertEqual(store["consistency"]["status"], "ambiguous")
                self.assertEqual(json.loads(cli("replay", self.store).stdout), decision)
