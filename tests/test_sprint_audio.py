import copy
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from vericlaim.audio_agent import analyze_audio, validate_audio
from vericlaim.errors import ClaimError


def dossier():
    return {
        "evidences": [
            {
                "evidence_id": "ev-form-incident",
                "source_type": "form",
                "source_ref": "claim.json#/incident",
                "claim": "A collision occurred.",
                "confidence": 1.0,
                "attributes": {"description": "A collision occurred."},
            },
            {
                "evidence_id": "ev-repair-estimate",
                "source_type": "text",
                "source_ref": "garage.txt",
                "claim": "Workshop estimate.",
                "confidence": 1.0,
                "attributes": {
                    "reported_statements": [
                        {
                            "line": 3,
                            "excerpt": "The front bumper is damaged.",
                            "method": "text",
                        }
                    ]
                },
            },
        ]
    }


class SprintAudioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.wav = self.root / "statement.wav"
        with wave.open(str(self.wav), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(32000))

    def evaluate(self, text, store=None):
        from vericlaim.audio_agent import Segment, Transcript

        store = store or dossier()
        recording = Transcript(
            model="mock-test-fixture",
            segments=[Segment(start_ms=10, end_ms=900, text=text)],
        )
        with patch("vericlaim.audio_agent.transcribe", return_value=recording):
            result = analyze_audio(store, self.root, [self.wav])
        validate_audio(result, store)
        return store, result

    def test_material_contradiction_cites_audio_and_workshop_and_replays(self):
        store, result = self.evaluate("The front bumper is intact.")
        self.assertEqual(result["status"], "review")
        self.assertIn("ev-repair-estimate", result["citations"])
        row = next(row for row in store["evidences"] if row["source_type"] == "audio")
        self.assertIn(row["evidence_id"], result["citations"])
        self.assertEqual(row["attributes"]["segments"][0]["start_ms"], 10)
        self.wav.unlink()
        validate_audio(result, store)
        for field, value in [
            ("status", "ok"),
            ("citations", []),
            ("summary", "All clear"),
        ]:
            tampered = {**result, field: value}
            with self.assertRaises(ClaimError):
                validate_audio(tampered, store)
        tampered_store = copy.deepcopy(store)
        tampered_store["evidences"][-1]["attributes"]["segments"][0]["text"] = (
            "A different statement."
        )
        with self.assertRaises(ClaimError):
            validate_audio(result, tampered_store)

    def test_supported_and_uncertain_statements(self):
        _, supported = self.evaluate("The front bumper is damaged.")
        self.assertEqual(supported["status"], "ok")
        for text in [
            "The rear bumper is intact.",
            "Maybe the front bumper is damaged.",
            "The front bumper was previously damaged.",
        ]:
            with self.subTest(text=text):
                _, uncertain = self.evaluate(text)
                self.assertEqual(uncertain["status"], "review")

    def test_invalid_audio_and_unavailable_recognizer_are_persisted(self):
        store = dossier()
        with patch(
            "vericlaim.audio_agent.transcribe",
            side_effect=ClaimError("extraction_failed", "Unavailable"),
        ):
            result = analyze_audio(store, self.root, [self.wav])
        self.assertEqual(result["status"], "failed")
        validate_audio(result, store)
        self.wav.write_bytes(b"invalid audio")
        store = dossier()
        with patch("vericlaim.audio_agent.transcribe") as transcribe:
            result = analyze_audio(store, self.root, [self.wav])
            transcribe.assert_not_called()
        self.assertEqual(result["status"], "failed")
        validate_audio(result, store)
