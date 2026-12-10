"""Offline arm C: packet binding and validation of attributed review questions."""
import hashlib
import json

from .errors import ClaimError


def evidence_packet(store):
    keys = ("domain", "evidences", "attachment_manifest", "photo_assessments", "photo_verification_failures")
    return {key: store[key] for key in keys if key in store}


def apply_context_review(decision, store):
    record = store["context_review"]
    packet = json.dumps(evidence_packet(store), ensure_ascii=False, sort_keys=True,
                        separators=(",", ":"), allow_nan=False).encode()
    if record["packet_sha256"] != hashlib.sha256(packet).hexdigest():
        raise ClaimError("invalid_input", "Context recording belongs to a different evidence packet.")

    rows = {row["evidence_id"]: row for row in store["evidences"]}
    for finding in record["findings"]:
        sources = set()
        for citation in finding["citations"]:
            evidence_id = citation["evidence_id"]
            row = rows.get(evidence_id)
            if row is None:
                raise ClaimError("citation_invalid", "Unknown contextual evidence ID.")
            attributes = row.get("attributes", {})
            excerpts = [row["claim"]]
            if evidence_id == "ev-form-incident":
                excerpts.append(attributes["description"])
            if evidence_id == "ev-repair-estimate":
                excerpts.extend(point["excerpt"] for point in attributes.get("reported_statements", []))
                excerpts.extend(point["excerpt"] for point in attributes.get("provenance", {}).values())
            if citation["excerpt"] not in excerpts:
                raise ClaimError("citation_invalid", f"Context quotation does not match {evidence_id}.")
            sources.add(row["source_type"])
            if evidence_id not in decision["citations"]:
                decision["citations"].append(evidence_id)
        if len(sources) < 2:
            raise ClaimError("citation_invalid", "A contextual question needs evidence from two source types.")

    decision["context_review"] = record
    if record["findings"]:
        questions = " ".join(item["question"] for item in record["findings"])
        if decision["route"] == "automatic":
            decision.update(route="human_review", decision="undetermined", needs_human_review=True,
                            confidence=0.0, explanation="Coverage requires contextual review.")
            decision.pop("eligible_amount_eur", None)
        decision["explanation"] += " Reviewer questions: " + questions
