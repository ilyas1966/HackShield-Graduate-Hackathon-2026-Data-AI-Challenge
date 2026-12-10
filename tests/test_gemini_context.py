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
