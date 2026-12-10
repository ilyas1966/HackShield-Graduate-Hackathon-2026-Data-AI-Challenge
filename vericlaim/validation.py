"""Validate the evidence boundary and the references a decision exposes."""

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator

from .errors import ClaimError, stage_outcomes
from .payment_history import RECORD_ID, validate_record
from .contracts import CLAUSE_ID


SCHEMA_PATH = Path(__file__).resolve().parents[1] / "contracts" / "evidence-store.schema.json"
STORE_VALIDATOR = Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


def validate_store(store):
    # JSON Schema considers NaN a number, but saved stores must be portable JSON.
    try:
        json.dumps(store, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ClaimError("invalid_input", "EvidenceStore must contain valid JSON values.") from exc

    error = next(STORE_VALIDATOR.iter_errors(store), None)
    if error is not None:
        raise ClaimError("invalid_input", f"EvidenceStore {error.json_path}: {error.message}")
    if not store["claim_id"].strip():
        raise ClaimError("invalid_input", "EvidenceStore requires a claim ID.")

    evidence_ids = set()
    clause_ids = set()
    for row in store["evidences"]:
        evidence_id = row["evidence_id"]
        if evidence_id == RECORD_ID or row["source_type"] == "payment_record":
            attrs = row.get("attributes", {})
            if (evidence_id != RECORD_ID or row["source_type"] != "payment_record"
                    or store.get("payment_check_version") != 1
                    or not re.fullmatch("[0-9a-f]{64}", str(attrs.get("sha256", "")))):
                raise ClaimError("invalid_input", "Invalid authorized payment evidence.")
            validate_record(attrs.get("record"), store["claim_id"])
        if evidence_id in evidence_ids:
            raise ClaimError("invalid_input", f"Duplicate evidence ID: {evidence_id}")
        evidence_ids.add(evidence_id)
        if not row["claim"].strip() or not row.get("source_ref", "").strip():
            raise ClaimError("invalid_input", f"{evidence_id} needs a finding and a source reference.")

        attributes = row.get("attributes", {})
        if "clause_id" in attributes:
            clause_id = attributes["clause_id"]
            if (row["source_type"] != "contract" or not isinstance(clause_id, str)
                    or not re.fullmatch(CLAUSE_ID, clause_id)):
                raise ClaimError("invalid_input", f"{evidence_id} contains an invalid contract clause.")
            if clause_id in clause_ids:
                raise ClaimError("invalid_input", f"Duplicate contract clause: {clause_id}")
            clause_ids.add(clause_id)


    if store.get("schema_version", 1) == 2:
        validate_document_links(store)

    photo_results = store.get("photo_assessments", []) + store.get("photo_verification_failures", [])
    if photo_results:
        by_id = {row["evidence_id"]: row for row in store["evidences"]}
        form = by_id.get("ev-form-incident", {})
        seen = set()
        for assessment in photo_results:
            photo_id = assessment["photo_evidence_id"]
            photo = by_id.get(photo_id, {})
            if "verdict" in assessment and store.get("schema_version", 1) >= 2:
                from .visual_consistency import validate_grounding_review

                if assessment.get("assessment_id") != "assessment-" + photo_id:
                    raise ClaimError("invalid_input", "Photo assessment ID does not match its evidence reference.")
                validate_grounding_review(assessment)
            if (form.get("source_type") != "form"
                    or assessment["statement"] != form.get("attributes", {}).get("description")
                    or assessment["statement_ref"] != form.get("source_ref", "") + "/description"
                    or photo.get("source_type") != "image"
                    or photo.get("attributes", {}).get("media_kind") != "photo"
                    or assessment["photo_sha256"] != photo.get("attributes", {}).get("sha256")
                    or photo_id in seen):
                raise ClaimError("invalid_input", "Photo assessment has inconsistent or duplicate evidence links.")
            seen.add(photo_id)

    if store.get("schema_version", 1) == 2:
        if store["stage_outcomes"] != stage_outcomes(store["evidences"], store.get("photo_verification_failures", [])):
            raise ClaimError("invalid_input", "Stored stage outcomes disagree with their supporting evidence.")


def validate_citations(decision, store):
    """Check a decision against a previously validated store for the same claim."""
    if not isinstance(decision, dict) or decision.get("claim_id") != store["claim_id"]:
        raise ClaimError("citation_invalid", "Decision and EvidenceStore claim IDs must match.")

    citations = decision.get("citations")
    if not isinstance(citations, list) or not all(isinstance(item, str) for item in citations):
        raise ClaimError("citation_invalid", "Decision citations must be a list of IDs.")

    evidence_ids = {row["evidence_id"] for row in store["evidences"]}
    clause_ids = {
        row["attributes"]["clause_id"] for row in store["evidences"]
        if "clause_id" in row.get("attributes", {})
    }
    fact_ids = {
        row["evidence_id"] for row in store["evidences"]
        if "clause_id" not in row.get("attributes", {})
    }
    assessment_ids = {a["assessment_id"] for a in store.get("photo_assessments", []) if "assessment_id" in a}
    for citation in citations:
        if citation not in evidence_ids and citation not in clause_ids and citation not in assessment_ids:
            raise ClaimError("citation_invalid", f"Unknown citation: {citation}")
    missing_contract = (("ev-contract-index" in citations or ("ev-contract-status" in citations and not clause_ids))
                        and decision.get("route") in ("human_review", "fraud_review"))
    if not fact_ids.intersection(citations) or not (clause_ids.intersection(citations) or missing_contract):
        raise ClaimError("citation_invalid", "Decision must cite both evidence and a contract clause.")


def validate_document_links(store):
    """Cross-check estimate field references against the classified source snapshot."""
    manifest = store.get("attachment_manifest")
    if not isinstance(manifest, list):
        raise ClaimError("invalid_input", "The versioned store needs an attachment manifest.")
    index = {row["evidence_id"]: row for row in store["evidences"]}
    for number, entry in enumerate(manifest, 1):
        if entry["role"] == "unknown":
            status = index.get(f"ev-attachment-{number}-status", {})
            if (status.get("source_ref") != entry["source_ref"] or not entry.get("error_code")
                    or status.get("attributes", {}).get("error_code") != entry["error_code"]
                    or status.get("claim") != entry.get("message")):
                raise ClaimError("invalid_input", "Unclassified attachment is missing its linked stage failure.")
        image = index.get(f"ev-image-{number}")
        if image is not None and (entry["role"] != "damage_image" or image["source_ref"] != entry["source_ref"]):
            raise ClaimError("invalid_input", "Image evidence disagrees with the classified attachment.")

    from .documents import LABELS

    for row in store["evidences"]:
        if row["evidence_id"] != "ev-repair-estimate":
            continue
        facts = row.get("attributes", {})
        digest = facts.get("sha256")
        matches = [entry for entry in manifest if entry.get("role") == "repair_estimate"
                   and entry.get("sha256") == digest and entry.get("format") == row["source_type"]
                   and row["source_ref"].startswith(entry["source_ref"] + "#")]
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest) or len(matches) != 1:
            raise ClaimError("invalid_input", "Repair estimate must identify its exact classified document.")
        fields = facts.get("provenance")
        if not isinstance(fields, dict):
            raise ClaimError("invalid_input", "Repair estimate needs field provenance.")
        statements = facts.get("reported_statements", [])
        if not isinstance(statements, list):
            raise ClaimError("invalid_input", "Workshop statements must be a list.")
        seen = set()
        for point in statements:
            if (not isinstance(point, dict) or not isinstance(point.get("excerpt"), str)
                    or not point["excerpt"].strip() or type(point.get("line")) is not int or point["line"] < 1):
                raise ClaimError("invalid_input", "Workshop statement needs an excerpt and line.")
            if row["source_type"] == "pdf":
                if (type(point.get("page")) is not int or type(facts.get("page_count")) is not int
                        or not 1 <= point["page"] <= facts["page_count"] or point.get("method") not in ("ocr", "native")):
                    raise ClaimError("invalid_input", "Invalid workshop statement page or extraction method.")
            elif point.get("method") != "text" or "page" in point:
                raise ClaimError("invalid_input", "Invalid workshop statement text provenance.")
            if point.get("method") == "ocr" and (type(point.get("confidence")) not in (int, float)
                                                  or not 0 <= point["confidence"] <= 1):
                raise ClaimError("invalid_input", "Workshop OCR statement needs a valid extraction confidence.")
            location = (point.get("page"), point["line"])
            if location in seen:
                raise ClaimError("invalid_input", "Duplicate workshop statement location.")
            seen.add(location)
        for field in ("date", "amount_eur"):
            point = fields.get(field)
            if (not isinstance(point, dict) or type(point.get("line")) is not int or point["line"] < 1
                    or not isinstance(point.get("excerpt"), str) or not point["excerpt"].strip()):
                raise ClaimError("invalid_input", f"Missing repair estimate source location for {field}.")
            label, _, value = point["excerpt"].partition(":")
            if LABELS.get(label.casefold().strip()) != field:
                raise ClaimError("invalid_input", f"The estimate excerpt does not identify {field}.")
            value = value.strip()
            if field == "date":
                try:
                    matches_fact = date.fromisoformat(value).isoformat() == facts.get(field)
                except ValueError:
                    matches_fact = False
            else:
                total = re.fullmatch(r"(\d{1,12}(?:[.,]\d{1,2})?)\s*(?:EUR|€)", value, re.I)
                matches_fact = (total and type(facts.get(field)) in (int, float)
                                and Decimal(total[1].replace(",", ".")) == Decimal(str(facts[field])))
            if not matches_fact:
                raise ClaimError("invalid_input", f"Extracted {field} disagrees with the cited excerpt.")
            if row["source_type"] == "pdf":
                if point.get("method") == "ocr":
                    confidence = point.get("confidence")
                    if type(confidence) not in (float, int) or not 0.8 <= confidence <= 1 or row["confidence"] > confidence:
                        raise ClaimError("invalid_input", f"Unsupported OCR confidence for {field}.")
                pages = facts.get("page_count")
                if (type(pages) is not int or type(point.get("page")) is not int
                        or not 1 <= point["page"] <= pages or point.get("method") not in ("native", "ocr")
                        or matches[0].get("page_count") != pages):
                    raise ClaimError("invalid_input", f"Invalid PDF page provenance for {field}.")
            elif point.get("method") != "text" or "page" in point:
                raise ClaimError("invalid_input", f"Invalid text provenance for {field}.")

        if row["source_type"] == "pdf":
            anchor = f"page={fields['amount_eur']['page']}"
        else:
            start, end = sorted(fields[key]["line"] for key in ("date", "amount_eur"))
            anchor = f"L{start}-L{end}"
        if row["source_ref"] != matches[0]["source_ref"] + "#" + anchor:
            raise ClaimError("invalid_input", "Estimate citation disagrees with its field locations.")
