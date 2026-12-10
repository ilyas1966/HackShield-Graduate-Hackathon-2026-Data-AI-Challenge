import io
import json
import unittest
from unittest.mock import patch


class GeminiContextTests(unittest.TestCase):
    def test_one_call_sends_only_packet_and_records_provider_usage(self):
        from vericlaim.gemini_context import request_context

        packet = {"domain": "auto", "evidences": []}
        response = {"modelVersion": "reported-revision", "usageMetadata": {"totalTokenCount": 17},
                    "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"findings":[]}'}]}}]}
        with patch.dict("os.environ", GEMINI_API_KEY="test"), patch("vericlaim.gemini_context.urlopen",
                return_value=io.BytesIO(json.dumps(response).encode())) as send:
            record, metrics = request_context(packet)
        send.assert_called_once()
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(json.loads(payload["contents"][0]["parts"][0]["text"]), packet)
        self.assertEqual(record["model_version"], "reported-revision")
        self.assertEqual(record["findings"], [])
        self.assertEqual(metrics["usage"]["totalTokenCount"], 17)
        self.assertGreaterEqual(metrics["latency_seconds"], 0)

    def test_provider_failure_persists_review_and_replays_offline(self):
        from contextlib import redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from urllib.error import HTTPError
        from vericlaim.__main__ import main

        runs = Path(__file__).resolve().parents[1] / "evaluation/routing/paired-02/runs"
        for case, route in [("R65", "human_review"), ("J29", "fraud_review")]:
            baseline = runs / f"{case}-B-store.json"
            for failure in ("quota", "malformed", "bad_citation"):
                with self.subTest(case=case, failure=failure), TemporaryDirectory() as tmp:
                    target = Path(tmp) / "c.json"
                    answer = {"findings": [{"question": "Which estimate?", "citations": [
                        {"evidence_id": eid, "excerpt": "invented"} for eid in ("missing", "unknown")]}]}
                    response = {"modelVersion": "test", "candidates": [{"finishReason": "STOP",
                        "content": {"parts": [{"text": json.dumps(answer)}]}}]}
                    with patch.dict("os.environ", GEMINI_API_KEY="test"), patch("vericlaim.gemini_context.urlopen") as send:
                        if failure == "quota":
                            send.side_effect = HTTPError("url", 429, "quota", {}, None)
                        else:
                            send.return_value = io.BytesIO(b"invalid" if failure == "malformed" else json.dumps(response).encode())
                        with redirect_stdout(io.StringIO()) as output:
                            self.assertEqual(main(["context-review", str(baseline), "--gemini", "--save-store", str(target)]), 0)
                        send.assert_called_once()
                    result = json.loads(output.getvalue())
                    self.assertEqual(result["route"], route)
                    self.assertNotIn("eligible_amount_eur", result)
                    saved = json.loads(target.read_text())
                    self.assertEqual(saved["evidences"], json.loads(baseline.read_text())["evidences"])
                    self.assertEqual(saved["context_failure"]["code"], {"quota": "context_unavailable",
                        "malformed": "invalid_model_response", "bad_citation": "citation_invalid"}[failure])
                    with redirect_stdout(io.StringIO()) as replay:
                        self.assertEqual(main(["replay", str(target)]), 0)
                    self.assertEqual(json.loads(replay.getvalue()), result)
