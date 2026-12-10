"""Consistency checks over structured evidence only."""
import re
from datetime import date
from decimal import Decimal

from .contracts import contract_finding
from .errors import ClaimError
from .vehicle_identity import compare_vehicle_plates
from .payment_history import RECORD_ID, prior_reimbursement
from .fraud import aggregate_fraud, preliminary_quote_group
from .visual_consistency import visual_conflicts

MIN_AUTOMATIC_CONFIDENCE = 0.8
SYNTHETIC_COVERAGES = {"collision_damage", "third_party_liability", "theft", "glass"}

# Recognize an explicit standalone declaration in the synthetic form. Free-form
# accounts of uncertain or collision-related breakdowns require a reviewer.
NO_COLLISION = re.compile(
    r"(?:(?:[a-z-]+\s+)?(?:failure|breakdown)[.,;]?\s+)?"
    r"(?:without (?:a |an insured |any )?collision|no (?:insured )?collision(?: occurred| was involved)?)[.!]?",
    re.IGNORECASE,
)


def _attributes(index, evidence_id, source_type):
    evidence = index.get(evidence_id)
    if evidence is None:
        raise ClaimError("citation_invalid", f"Missing required evidence: {evidence_id}")
    allowed_types = (source_type,) if isinstance(source_type, str) else source_type
    if evidence.get("source_type") not in allowed_types or not isinstance(evidence.get("attributes"), dict):
        raise ClaimError("invalid_input", f"Invalid source or attributes for {evidence_id}")
    return evidence["attributes"]


def _date(value, field):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ClaimError("invalid_input", f"Expected an ISO date for {field}") from None


def _money(value, field):
    if type(value) not in (int, float):
        raise ClaimError("invalid_input", f"Expected a numeric EUR amount for {field}")
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        raise ClaimError("invalid_input", f"Expected a nonnegative amount in whole cents for {field}")
    return amount


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ClaimError("invalid_input", f"Missing or empty {field}")
    return value


def validate_form(incident, amount):
    """Validate claimant-supplied values before any optional external verification."""
    return (_date(incident.get("date"), "incident date"), _text(incident.get("type"), "incident type"),
            _text(incident.get("description"), "incident description"), _money(amount, "declared amount"))


def assess(evidences, verification_failures=(), assessments=(), version=1):
    """Derive the stored signals and consistency audit from structured facts."""
    index = {e["evidence_id"]: e for e in evidences}
    incident = _attributes(index, "ev-form-incident", "form")
    form = _attributes(index, "ev-form-amount", "form")
    policy = _attributes(index, "ev-policy-terms", "contract")
    incident_day, incident_type, description, declared_amount = validate_form(incident, form.get("amount_eur"))
    embedded = index["ev-policy-terms"]["source_ref"] == "claim.json#/policy"
    missing = [key for key in ("policy_id", "coverage", "deductible_eur", "effective_from", "effective_to")
               if embedded and policy.get(key) is None]
    issues = ["Missing embedded policy details: " + ", ".join(missing) + "."] if missing else []
    attachment_issues = []
    for row in evidences:
        if re.fullmatch(r"ev-attachment-[0-9]+-status", row["evidence_id"]):
            reason = _text(row.get("attributes", {}).get("reason"), "attachment issue")
            issues.append(reason)
            attachment_issues.append(row["evidence_id"])
    if "ev-contract-status" in index:
        issues.append(index["ev-contract-status"]["claim"])
    if "policy_id" not in missing:
        _text(policy.get("policy_id"), "policy ID")
    if "deductible_eur" not in missing:
        _money(policy.get("deductible_eur"), "deductible")
    start = None if "effective_from" in missing else _date(policy.get("effective_from"), "policy start")
    end = None if "effective_to" in missing else _date(policy.get("effective_to"), "policy end")
    coverage = [] if "coverage" in missing else policy.get("coverage")
    if embedded and isinstance(coverage, str):
        coverage = ["collision_damage" if coverage == "dommages collision" else coverage]
    if (not isinstance(coverage, list) or not all(isinstance(item, str) for item in coverage)
            or (start and end and end < start)):
        raise ClaimError("invalid_input", "Invalid policy coverage or effective dates")
    documented_amount = estimate_day = None
    if incident_type == "mechanical_failure":
        if not NO_COLLISION.fullmatch(description.strip()):
            issues.append("The incident description does not clearly establish a breakdown without a collision.")
        if not coverage or not SYNTHETIC_COVERAGES.issuperset(coverage):
            issues.append("The policy benefits require review for possible mechanical failure coverage.")
    elif incident_type != "collision":
        issues.append("The reported incident type requires individual coverage review.")
    elif "collision_damage" not in coverage:
        issues.append("The matched policy does not list collision coverage.")
    if (start and incident_day < start) or (end and incident_day > end):
        issues.append("The incident is outside the policy effective dates.")

    has_estimate = "ev-repair-estimate" in index
    if has_estimate and "ev-estimate-status" in index:
        raise ClaimError("invalid_input", "Conflicting repair estimate availability records")
    if has_estimate:
        estimate = _attributes(index, "ev-repair-estimate", ("pdf", "text"))
        documented_amount = _money(estimate.get("amount_eur"), "repair estimate")
        estimate_day = _date(estimate.get("date"), "repair estimate date")
    else:
        status = _attributes(index, "ev-estimate-status", "form")
        issues.append(_text(status.get("reason"), "repair estimate status"))

    image_conflicts = visual_conflicts(evidences, index["ev-form-incident"], MIN_AUTOMATIC_CONFIDENCE)
    fraud = aggregate_fraud(incident_type, declared_amount, incident_day, documented_amount, estimate_day, version)
    signals = fraud["signals"]
    unresolved = {}
    assessment_ids = []
    if assessments and version >= 2:
        from .visual_consistency import audit_photo_assessments
        conflicts, unresolved, assessment_ids = audit_photo_assessments(assessments, incident)
        image_conflicts.update(conflicts)
    issues.extend(unresolved.values())
    issues.extend(signals)
    issues.extend(image_conflicts.values())
    for failure in verification_failures:
        source = index[failure["photo_evidence_id"]]["source_ref"]
        issues.append(f"Photo verification failed for {source}: {failure['message']}")
    if signals or image_conflicts:
        status = "inconsistent"
    elif issues:
        status = "ambiguous"
    else:
        status = "consistent"
    consistency = {"status": status, "issues": issues}
    if attachment_issues:
        consistency["attachment_evidence_ids"] = attachment_issues
    if assessment_ids:
        consistency["assessment_ids"] = assessment_ids
    if image_conflicts or unresolved:
        consistency["image_evidence_ids"] = list(image_conflicts) + list(unresolved)
    return fraud, consistency


def assess_dossier(evidences, failures=(), assessments=(), version=1, *, compare_vehicles=False, group_quotes=False, check_payments=False):
    """Derive all decision inputs from the same evidence, on ingestion and replay."""
    fraud, consistency = assess(evidences, failures, assessments, version)
    if compare_vehicles:
        index = {row["evidence_id"]: row for row in evidences}
        if "ev-repair-estimate" in index:
            comparison = compare_vehicle_plates(index["ev-form-incident"], index["ev-repair-estimate"])
            if comparison:
                consistency["vehicle_identity_comparison"] = comparison
                if comparison["result"] == "mismatch":
                    consistency["status"] = "inconsistent"
                    consistency["issues"].append(
                        f"The claimant reports plate {comparison['claimant']['value']} and the workshop "
                        f"reports {comparison['workshop']['value']}. Confirm which vehicle the estimate covers."
                    )
    if group_quotes and fraud.get("findings"):
        rows = {row["evidence_id"]: row for row in evidences}
        group = preliminary_quote_group(fraud["findings"], rows["ev-form-incident"], rows["ev-repair-estimate"])
        if group:
            fraud["groups"] = [group]
            fraud["score"] = group["contribution"]
            consistency["issues"].append(group["reason"])
    if check_payments:
        rows = {row["evidence_id"]: row for row in evidences}
        if "ev-repair-estimate" in rows:
            finding = prior_reimbursement(rows["ev-repair-estimate"], consistency.get("vehicle_identity_comparison"),
                                          rows.get(RECORD_ID))
            if finding:
                fraud["prior_reimbursement"] = finding
                if finding["status"] == "matched_payment":
                    reason = "The authorized ledger shows a settled payment matching the reported prior claim, vehicle, repair reference and estimate amount. Investigate possible duplicate reimbursement."
                    fraud["score"] = 1.0
                    fraud["signals"].append(reason)
                    fraud["findings"].append({"signal_id": "matching_prior_payment", "reason": reason,
                                              "evidence_ids": ["ev-form-incident", "ev-repair-estimate", RECORD_ID]})
                else:
                    reason = "The workshop reports prior reimbursement. Confirm the payment and repair scope before deciding coverage."
                consistency["issues"].append(reason)
                if consistency["status"] == "consistent":
                    consistency["status"] = "ambiguous"
    contract = contract_finding(evidences, fraud, consistency, failures, version=version)
    if version >= 2 and contract["issues"]:
        for issue in contract["issues"]:
            if issue not in consistency["issues"]:
                consistency["issues"].append(issue)
        if consistency["status"] == "consistent":
            consistency["status"] = "ambiguous"
    return fraud, consistency, contract
