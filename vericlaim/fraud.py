"""Deterministic financial and chronology signals from validated claim facts."""
import re


def aggregate_fraud(incident_type, declared, incident_day, documented, estimate_day, version):
    findings = []
    if incident_type == "collision" and documented is not None:
        if documented != declared:
            findings.append({
                "signal_id": "amount_mismatch",
                "reason": "The declared amount differs from the repair estimate.",
                "evidence_ids": ["ev-form-amount", "ev-repair-estimate"],
            })
        if estimate_day < incident_day:
            findings.append({
                "signal_id": "estimate_predates_incident",
                "reason": "The repair estimate predates the declared incident.",
                "evidence_ids": ["ev-form-incident", "ev-repair-estimate"],
            })
    result = {"score": len(findings) / 2, "signals": [item["reason"] for item in findings]}
    if version >= 2:
        result["findings"] = findings
    return result

_QUOTE = r"(?:preliminary|provisional|initial) (?:repair )?(?:quote|quotation|estimate)"
_DISCLOSURE = re.compile(
    rf"I (?:attached|submitted|sent|included) (?:an?|the|my) (?:(?:older|earlier|previous) )?{_QUOTE} "
    r"(?:by mistake|in error|for (?:an earlier|a previous) (?:incident|repair))"
    r"(?: after (?:a|the) (?:second|new) (?:impact|collision)(?: at the [a-z]+(?: [a-z]+){0,2})?)?[.!]?", re.I
)
_PRIOR_SCOPE = re.compile(
    rf"(?:This is a )?{_QUOTE} for (?:earlier|previous|prior|pre-existing) "
    r"(?:damage|repairs?)[.]?", re.I
)


def preliminary_quote_group(findings, form, estimate):
    """Link two observed differences only when both sources identify the earlier quote."""
    ids = [finding["signal_id"] for finding in findings]
    if set(ids) != {"amount_mismatch", "estimate_predates_incident"}:
        return None
    description = form["attributes"]["description"]
    sentences = re.split(r"(?<=[.!?])\s+", description.strip())
    disclosure = next((part for part in sentences if _DISCLOSURE.fullmatch(part)), None)
    if disclosure is None:
        return None
    points = estimate["attributes"].get("reported_statements", [])
    # Competing document status or scope leaves the explanation unresolved.
    if any(re.search(r"\b(?:final|supersed\w*|current (?:claim|collision|incident))\b", p["excerpt"], re.I)
           for p in points):
        return None
    for point in points:
        if not _PRIOR_SCOPE.fullmatch(point["excerpt"].strip()) or point.get("confidence", 1) < 0.8:
            continue
        anchor = f"L{point['line']}"
        if "page" in point:
            anchor = f"page={point['page']}&line={point['line']}"
        return {
            "basis": "earlier_preliminary_quote", "signal_ids": ids, "contribution": 0.5,
            "claimant": {"evidence_id": form["evidence_id"], "source_ref": form["source_ref"] + "/description",
                         "excerpt": disclosure},
            "workshop": {"evidence_id": estimate["evidence_id"],
                         "source_ref": estimate["source_ref"].rsplit("#", 1)[0] + "#" + anchor,
                         "excerpt": point["excerpt"]},
            "reason": "The claimant identifies an earlier preliminary quote and the workshop describes it "
                      "as covering earlier damage. Count its amount and date discrepancies together. "
                      "Obtain the applicable estimate to verify the current loss.",
        }
    return None
