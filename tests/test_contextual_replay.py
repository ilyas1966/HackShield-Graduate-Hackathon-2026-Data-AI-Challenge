import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from test_cli import ROOT, cli


class ContextualReplayTests(unittest.TestCase):
    def test_recorded_candidate_uses_frozen_evidence_and_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "frozen"
            with ZipFile(ROOT / "evaluation/routing/arm-b/cli.zip") as archive:
                archive.extractall(runtime)
            dossier = runtime / "data/synthetic-dataset"
            form = json.loads((dossier / "claims.json").read_text())[0]
            statement = "I am claiming the entire workshop total for this collision."
            observation = "The total includes repainting from an unrelated job."
            form["incident"]["description"] = statement
            form["attachments"] = ["quote.txt"]
            (dossier / "claims.json").write_text(json.dumps([form]))
            (dossier / "quote.txt").write_text("Estimate date: 2026-11-18\nEstimate total: 1850 EUR\n" + observation)
            baseline = root / "b.json"
            output = subprocess.check_output([sys.executable, "-m", "vericlaim", "run", form["claim_id"],
                                              "--dataset", str(dossier), "--save-store", str(baseline)], cwd=runtime)
            self.assertEqual(json.loads(output)["route"], "automatic")
            shutil.rmtree(runtime)
            exported = cli("context-packet", baseline)
            self.assertEqual(exported.returncode, 0, exported.stderr)
            packet = json.loads(exported.stdout)
            store = json.loads(baseline.read_text())
            self.assertEqual(packet["evidences"], store["evidences"])
            self.assertFalse({"fraud", "consistency", "contract_finding", "route", "claim_id"} & packet.keys())
            digest = hashlib.sha256(json.dumps(packet, sort_keys=True, separators=(",", ":"),
                                                ensure_ascii=False).encode()).hexdigest()
            candidate = {"question": "Which portion of the total belongs to the reported collision?",
                         "citations": [{"evidence_id": "ev-form-incident", "excerpt": statement},
                                       {"evidence_id": "ev-repair-estimate", "excerpt": observation}]}
            record = dict(packet_sha256=digest, model_version="offline-fixture", prompt_version="context-v1",
                          findings=[candidate])
            recording, saved = root / "record.json", root / "c.json"
            recording.write_text(json.dumps(record))
            run = cli("context-review", baseline, "--record", recording, "--save-store", saved)
            self.assertEqual(run.returncode, 0, run.stderr)
            decision = json.loads(run.stdout)
            self.assertEqual(decision["route"], "human_review")
            self.assertEqual(decision["fraud_score"], 0)
            self.assertNotIn("eligible_amount_eur", decision)
            self.assertEqual(decision["context_review"]["findings"], [candidate])
            self.assertEqual(json.loads(saved.read_text())["evidences"], store["evidences"])
            recording.unlink()
            baseline.unlink()
            self.assertEqual(json.loads(cli("replay", saved).stdout), decision)
            for key in ("digest", "citation"):
                broken = json.loads(saved.read_text())
                if key == "digest":
                    broken["context_review"]["packet_sha256"] = "0" * 64
                else:
                    broken["context_review"]["findings"][0]["citations"][1]["excerpt"] = "Invented observation"
                damaged = root / "damaged.json"
                damaged.write_text(json.dumps(broken))
                self.assertNotEqual(cli("replay", damaged).returncode, 0)
