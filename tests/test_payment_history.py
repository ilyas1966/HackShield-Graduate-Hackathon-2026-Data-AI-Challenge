import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_cli import DATASET, cli


class PaymentHistoryTests(unittest.TestCase):
    def test_report_and_authorized_record_have_distinct_routes_on_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dossier = root / "incoming"
            shutil.copytree(DATASET, dossier)
            claim = json.loads((dossier / "claims.json").read_text())[0]
            claim.update(claim_id="INCOMING-235", attachments=["garage.txt"])
            claim["incident"]["description"] = "Side collision. My plate is RV-708."
            (dossier / "claims.json").write_text(json.dumps([claim]))
            report = "This repair was already reimbursed under claim PRIOR-41."
            (dossier / "garage.txt").write_text(
                "Estimate date: 2026-11-18\nEstimate total: 1850 EUR\nVehicle plate: RV-708.\n"
                "Repair reference: JOB-023\n" + report)
            ledger = root / "export.json"
            record = dict(for_claim_id=claim["claim_id"], prior_claim_id="PRIOR-41", repair_ref="JOB-023",
                          vehicle_plate="RV708", payment_id="PAY-91", status="settled", amount_eur=1850)
            runs = []
            for tag, changes, route in [
                ("report", None, "human_review"), ("other_vehicle", {"vehicle_plate": "RT450"}, "human_review"),
                ("other_job", {"repair_ref": "JOB-024"}, "human_review"),
                ("other_claim", {"prior_claim_id": "PRIOR-42"}, "human_review"),
                ("partial", {"amount_eur": 95}, "human_review"),
                ("reversed", {"status": "reversed"}, "human_review"), ("match", {}, "fraud_review")
            ]:
                ledger.write_text(json.dumps(dict(record, **(changes or {}))))
                saved = root / f"{tag}.json"
                opts = ["--authorized-payment-record", ledger] if changes is not None else []
                run = cli("run", claim["claim_id"], "--dataset", dossier, "--save-store", saved, *opts)
                self.assertEqual(run.returncode, 0, run.stderr)
                decision = json.loads(run.stdout)
                self.assertEqual(decision["route"], route)
                finding = decision["prior_reimbursement"]
                self.assertEqual(finding["workshop"]["excerpt"], report)
                self.assertEqual(finding["workshop"]["source_ref"], "garage.txt#L5")
                self.assertIn(finding["workshop"]["evidence_id"], decision["citations"])
                self.assertEqual(finding["status"], "matched_payment" if tag == "match" else "reported_only")
                self.assertNotIn("eligible_amount_eur", decision)
                if changes is not None:
                    self.assertIn(finding["record_evidence_id"], decision["citations"])
                runs.append((saved, decision))
            ledger.write_text(json.dumps(dict(record, for_claim_id="OTHER-DOSSIER")))
            refused = cli("run", claim["claim_id"], "--dataset", dossier, "--authorized-payment-record", ledger)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(json.loads(refused.stderr)["error"], "invalid_input")
            ledger.unlink()
            shutil.rmtree(dossier)
            for saved, decision in runs:
                replay = cli("replay", saved)
                self.assertEqual(replay.returncode, 0, replay.stderr)
                self.assertEqual(json.loads(replay.stdout), decision)

            saved, matched = runs[-1]
            store = json.loads(saved.read_text())
            row = next(r for r in store["evidences"] if r["evidence_id"] == matched["prior_reimbursement"]["record_evidence_id"])
            row["attributes"]["record"]["vehicle_plate"] = "RT450"
            saved.write_text(json.dumps(store))
            self.assertNotEqual(cli("replay", saved).returncode, 0)
