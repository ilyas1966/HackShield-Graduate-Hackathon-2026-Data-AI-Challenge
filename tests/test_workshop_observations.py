import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_cli import DATASET, cli


class WorkshopObservationTests(unittest.TestCase):
    def test_changed_observation_survives_blind_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dossier = root / "claims"
            shutil.copytree(DATASET, dossier)
            form = json.loads((dossier / "claims.json").read_text())[0]
            form.update(claim_id="NEW-DOOR-42", attachments=["inspection.txt"])
            (dossier / "claims.json").write_text(json.dumps([form]))
            runs = []
            for i, note in enumerate(("Inspection: left door was replaced.",
                                      "Inspection: left door was not replaced.")):
                document = dossier / "inspection.txt"
                document.write_text("Estimate date: 2026-11-18\nEstimate total: 1850 EUR\n" + note)
                saved = root / f"store-{i}.json"
                run = cli("run", form["claim_id"], "--dataset", dossier, "--save-store", saved)
                self.assertEqual(run.returncode, 0, run.stderr)
                decision = json.loads(run.stdout)
                store = json.loads(saved.read_text())
                estimate = next(r for r in store["evidences"] if r["evidence_id"] == "ev-repair-estimate")
                context = decision["workshop_context"]
                self.assertEqual(context["statements"], estimate["attributes"]["reported_statements"])
                self.assertEqual(context["source"], document.name)
                self.assertEqual(context["sha256"], hashlib.sha256(document.read_bytes()).hexdigest())
                self.assertEqual(context["statements"], [{"excerpt": note, "line": 3, "method": "text"}])
                runs.append((saved, decision))
            shutil.rmtree(dossier)
            for saved, decision in runs:
                replay = cli("replay", saved)
                self.assertEqual(replay.returncode, 0, replay.stderr)
                self.assertEqual(json.loads(replay.stdout), decision)
            self.assertEqual(runs[0][1]["route"], runs[1][1]["route"])
            self.assertEqual(runs[0][1]["fraud_score"], runs[1][1]["fraud_score"])

    def test_vehicle_plate_comparison_routes_and_replays_with_both_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dossier = root / "incoming"
            shutil.copytree(DATASET, dossier)
            form = json.loads((dossier / "claims.json").read_text())[0]
            form.update(claim_id="NOVEL-VEH-8", attachments=["garage.txt"])
            form["incident"]["description"] = "Side impact. My plate is RT-807."
            (dossier / "claims.json").write_text(json.dumps([form]))
            saved = root / "store.json"
            document = dossier / "garage.txt"
            for plate, route in [("rt807", "automatic"), ("XT-521", "human_review")]:
                note = "Inspected left door. Vehicle plate: " + plate + "."
                document.write_text("Estimate date: 2026-11-18\nEstimate total: 1850 EUR\n" + note)
                run = cli("run", form["claim_id"], "--dataset", dossier, "--save-store", saved)
                self.assertEqual(run.returncode, 0, run.stderr)
                decision = json.loads(run.stdout)
                self.assertEqual(decision["route"], route)
            self.assertEqual(decision["fraud_score"], 0)
            comparison = decision["vehicle_identity_comparison"]
            self.assertEqual(comparison["claimant"]["value"], "RT-807")
            self.assertTrue(comparison["claimant"]["source_ref"].endswith("/incident/description"))
            self.assertEqual(comparison["workshop"]["source_ref"], "garage.txt#L3")
            self.assertEqual(comparison["workshop"]["excerpt"], note)
            for side in ("claimant", "workshop"):
                self.assertIn(comparison[side]["evidence_id"], decision["citations"])
            shutil.rmtree(dossier)
            replay = cli("replay", saved)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertEqual(json.loads(replay.stdout), decision)

            store = json.loads(saved.read_text())
            store["consistency"]["vehicle_identity_comparison"]["workshop"]["value"] = "RT-807"
            saved.write_text(json.dumps(store))
            self.assertNotEqual(cli("replay", saved).returncode, 0)

    def test_uncertain_or_unrelated_identifiers_do_not_establish_mismatch(self):
        from vericlaim.vehicle_identity import compare_vehicle_plates

        for description in ("My plate is not RT-807.", "The other vehicle plate is RT-807.",
                            "My plate is RT-807 or XT-521."):
            with self.subTest(description=description):
                form = {"attributes": {"description": description}, "source_ref": "form#/incident",
                        "evidence_id": "ev-form-incident"}
                estimate = {"attributes": {"reported_statements": [
                    {"excerpt": "Vehicle plate: XT-521.", "line": 3, "method": "text"}]},
                    "source_ref": "estimate.txt#L1-L2", "evidence_id": "ev-repair-estimate"}
                self.assertIsNone(compare_vehicle_plates(form, estimate))

    def test_prior_quote_groups_two_discrepancies_and_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dossier = root / "claims"
            shutil.copytree(DATASET, dossier)
            form = json.loads((dossier / "claims.json").read_text())[0]
            form.update(claim_id="UNSEEN-QUOTE-97", attachments=["garage.txt"])
            declaration = "I attached the earlier preliminary quote by mistake."
            form["incident"]["description"] = declaration
            (dossier / "claims.json").write_text(json.dumps([form]))
            saved = root / "store.json"
            for note, route in [
                ("Final estimate for the reported collision.", "fraud_review"),
                ("Preliminary quote for earlier damage.\nFinal estimate for the current incident.", "fraud_review"),
                ("Not a preliminary quote for earlier damage.", "fraud_review"),
                ("Preliminary quote for earlier damage.", "human_review"),
            ]:
                (dossier / "garage.txt").write_text("Estimate date: 2026-11-04\nEstimate total: 1120 EUR\n" + note)
                run = cli("run", form["claim_id"], "--dataset", dossier, "--save-store", saved)
                self.assertEqual(run.returncode, 0, run.stderr)
                decision = json.loads(run.stdout)
                self.assertEqual(decision["route"], route)
            self.assertEqual(decision["fraud_score"], 0.5)
            self.assertNotIn("eligible_amount_eur", decision)
            group, = decision["fraud_groups"]
            self.assertEqual(set(group["signal_ids"]), {"amount_mismatch", "estimate_predates_incident"})
            self.assertEqual(group["claimant"]["excerpt"], declaration)
            self.assertEqual(group["workshop"]["source_ref"], "garage.txt#L3")
            self.assertEqual(group["workshop"]["excerpt"], note)
            for side in ("claimant", "workshop"):
                self.assertIn(group[side]["evidence_id"], decision["citations"])
            shutil.rmtree(dossier)
            replay = cli("replay", saved)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertEqual(json.loads(replay.stdout), decision)
