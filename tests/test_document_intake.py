import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_cli import cli, DATASET


class DocumentIntakeTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.dataset = self.root / "incoming"
        shutil.copytree(DATASET, self.dataset)
        self.claim = json.loads((DATASET / "claims.json").read_text())[0]
        self.claim.update(claim_id="UNSEEN-7821", estimated_amount_eur=1690)

    def run_document(self, fixture, extra=()):
        path = self.dataset / "garage-784.attachment"
        shutil.copyfile(Path(__file__).parent / "fixtures/documents" / fixture, path)
        self.claim["attachments"] = [path.name, *extra]
        (self.dataset / "claims.json").write_text(json.dumps([self.claim]))
        saved = self.root / "store.json"
        run = cli("run", self.claim["claim_id"], "--dataset", self.dataset, "--save-store", saved)
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout), json.loads(saved.read_text()), path

    def check_estimate(self, fixture, date_page, amount_page, date_method, amount_method):
        decision, store, path = self.run_document(fixture)
        self.assertEqual(decision.get("eligible_amount_eur"), 1390, decision)
        row = next(r for r in store["evidences"] if r["evidence_id"] == "ev-repair-estimate")
        self.assertEqual(row["source_type"], "pdf")
        self.assertEqual(row["attributes"]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        if fixture == "native.pdf":
            context = decision["workshop_context"]
            self.assertIn({"excerpt": "Subtotal: 500 EUR", "method": "native", "page": 1, "line": 3},
                          context["statements"])
            self.assertEqual(context["sha256"], row["attributes"]["sha256"])
        fields = row["attributes"]["provenance"]
        for field, page, method in [("date", date_page, date_method), ("amount_eur", amount_page, amount_method)]:
            self.assertEqual((fields[field]["page"], fields[field]["method"]), (page, method))
            self.assertTrue(fields[field]["excerpt"])
        path.unlink()
        replay = cli("replay", self.root / "store.json")
        self.assertEqual(json.loads(replay.stdout), decision)

    def test_native_estimate(self):
        self.check_estimate("native.pdf", 1, 2, "native", "native")

    def test_scanned_estimate(self):
        self.check_estimate("scan.pdf", 1, 1, "ocr", "ocr")

    def test_mixed_estimate(self):
        self.check_estimate("mixed.pdf", 1, 2, "native", "ocr")

    def test_conflicting_totals(self):
        decision, store, _ = self.run_document("ambiguous.pdf")
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("duplicate", decision["explanation"].lower())
        row = next(r for r in store["evidences"] if r["evidence_id"] == "ev-estimate-status")
        self.assertEqual(row["attributes"]["error_code"], "low_quality")

    def test_unknown_attachment_prevents_unattended_payment(self):
        (self.dataset / "other.bin").write_bytes(b"\x00indeterminate")
        decision, store, _ = self.run_document("native.pdf", ["other.bin"])
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("ev-attachment-2-status", decision["citations"])
        self.assertEqual(store["attachment_manifest"][1]["role"], "unknown")
        self.assertTrue(any(e["evidence_id"] == "ev-repair-estimate" for e in store["evidences"]))

    def test_encrypted_pdf_preserves_evidence_and_routes_to_review(self):
        decision, store, _ = self.run_document("locked.pdf")
        self.assertEqual(decision["route"], "human_review")
        self.assertEqual(store["attachment_manifest"][0]["error_code"], "extraction_failed")
        self.assertNotIn("eligible_amount_eur", decision)

    def test_missing_ocr_preserves_evidence_and_routes_to_review(self):
        tools = self.root / "local-tools"
        tools.mkdir()
        for tool in ("pdfinfo", "pdftotext", "pdftoppm", "pdfimages"):
            (tools / tool).symlink_to(shutil.which(tool))
        with patch.dict(os.environ, {"PATH": str(tools)}):
            decision, store, _ = self.run_document("scan.pdf")
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("tesseract", decision["explanation"])
        self.assertIn("ev-form-amount", decision["citations"])
        self.assertEqual(store["attachment_manifest"][0]["error_code"], "extraction_failed")

    def test_two_identified_estimates_require_selection(self):
        shutil.copyfile(Path(__file__).parent / "fixtures/documents/native.pdf", self.dataset / "second")
        decision, store, _ = self.run_document("native.pdf", ["second"])
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("Multiple repair estimates", decision["explanation"])
        self.assertEqual([a["role"] for a in store["attachment_manifest"]], ["repair_estimate"] * 2)
    def test_native_fields_alongside_rasterized_conflicting_total_require_review(self):
        decision, store, _ = self.run_document("layered.pdf")
        self.assertEqual(decision["route"], "human_review")
        self.assertNotIn("eligible_amount_eur", decision)
        self.assertIn("page 1", decision["explanation"])
        self.assertEqual(store["attachment_manifest"][0]["error_code"], "low_quality")

    def test_pdf_declared_as_photo_is_cited_as_a_classification_failure(self):
        case = self.root / "single"
        case.mkdir()
        shutil.copytree(DATASET / "contracts", case / "contracts")
        json_form = {"domain": "auto", "claim_id": "INDIVIDUAL-UNSEEN",
                     "policy": json.loads((DATASET / "policies.json").read_text())[0],
                     "incident": {**self.claim["incident"], "estimated_amount_eur": 1690},
                     "attachments": [{"type": "pdf", "path": "known"}, {"type": "image", "path": "unclear"}]}
        (case / "claim.json").write_text(json.dumps(json_form))
        for name in ("known", "unclear"):
            shutil.copyfile(Path(__file__).parent / "fixtures/documents/native.pdf", case / name)
        saved = self.root / "store.json"
        result = cli("run", json_form["claim_id"], "--dataset", case, "--save-store", saved)
        self.assertEqual(result.returncode, 0, result.stderr)
        decision = json.loads(result.stdout)
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("ev-attachment-2-status", decision["citations"])
        self.assertEqual(json.loads(saved.read_text())["attachment_manifest"][1]["format"], "pdf")

    def test_additional_contract_wording_requires_policy_review(self):
        policies_path = self.dataset / "policies.json"
        policies = json.loads(policies_path.read_text())
        policies[0]["contract_ref"] = "contracts/auto-policy-synthetic.md"
        policies_path.write_text(json.dumps(policies))
        (self.dataset / "endorsement").write_text("## Article ZZ7 - Deductible\nThe current deductible is waived.")
        decision, store, _ = self.run_document("native.pdf", ["endorsement"])
        self.assertEqual(decision["route"], "human_review")
        self.assertIn("ev-attachment-2-status", decision["citations"])
        self.assertEqual(store["attachment_manifest"][1]["role"], "policy_contract")

    def test_uncertain_or_nonnumeric_ocr_amounts_abstain(self):
        from vericlaim.documents import _parse_estimate
        from vericlaim.errors import ClaimError

        for amount, confidence in [("1690", 0.79), ("169O", 0.99)]:
            with self.subTest(amount=amount):
                pages = [("ocr", [("Estimate date: 2026-11-19", 0.98),
                                  (f"Total including tax: {amount} EUR", confidence)])]
                with self.assertRaises(ClaimError) as error:
                    _parse_estimate(pages, "pdf", "garage-784", "0" * 64)
                self.assertEqual(error.exception.code, "low_quality")
