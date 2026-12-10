"""Deterministic coverage and review rules for the synthetic auto policy."""

from .contextual import apply_context_review
from .errors import ClaimError
from .validation import validate_citations, validate_store
from .auditing import MIN_AUTOMATIC_CONFIDENCE, assess_dossier


# A prototype routing threshold for extracted facts and contract clauses.
FRAUD_REVIEW_SCORE = 1.0


def _covered_collision(evidence, confidence, eligible):
    amount = evidence["ev-repair-estimate"]["attributes"]["amount_eur"]
    deductible = evidence["ev-policy-terms"]["attributes"]["deductible_eur"]
    return {
        "decision": "covered", "route": "automatic", "needs_human_review": False,
        "fraud_risk": "low", "eligible_amount_eur": eligible, "confidence": confidence,
        "explanation": (
            f"The reported collision falls within the policy period and the declared amount "
            f"matches the repair estimate of EUR {amount:.2f}. The policy deductible is "
            f"EUR {deductible:.2f}, leaving EUR {eligible:.2f} eligible."
        ),
    }


def decide(store):
    """Produce a decision using only the supplied EvidenceStore."""
    validate_store(store)
    evidence = {e["evidence_id"]: e for e in store["evidences"]}
    failures = store.get("photo_verification_failures", [])
    fraud, consistency, contract = assess_dossier(
        store["evidences"], failures, store.get("photo_assessments", []), store.get("schema_version", 1),
        check_payments=store.get("payment_check_version") == 1,
        group_quotes=store.get("quote_grouping_version") == 1,
        compare_vehicles=store.get("identity_check_version") == 1,
    )
    has_estimate = "ev-repair-estimate" in evidence
    incident = evidence["ev-form-incident"]["attributes"]
    mechanical = incident["type"] == "mechanical_failure"
    fraud_review = fraud["score"] >= FRAUD_REVIEW_SCORE
    issues = list(consistency["issues"])

    if store.get("schema_version", 1) == 2 and store.get("contract_finding") != contract:
        raise ClaimError("invalid_input", "Stored contract reasoning disagrees with its supporting clauses.")
    issues.extend(issue for issue in contract["issues"] if issue not in issues)
    citations = ["ev-form-incident", "ev-policy-terms"]
    if not mechanical:
        citations = ["ev-form-incident", "ev-form-amount", "ev-policy-terms",
                     "ev-repair-estimate" if has_estimate else "ev-estimate-status"]
    elif not has_estimate:
        citations.append("ev-estimate-status")
    citations.extend(contract["citations"])
    citations.extend(consistency.get("attachment_evidence_ids", []))
    citations.extend(consistency.get("image_evidence_ids", []))
    citations.extend(consistency.get("assessment_ids", []))
    citations.extend(f["photo_evidence_id"] for f in failures)
    result = {
        "claim_id": store["claim_id"],
        "fraud_score": fraud["score"],
        "fraud_signals": fraud["signals"],
        "citations": citations,
    }
    payment = fraud.get("prior_reimbursement")
    if payment:
        result["prior_reimbursement"] = payment
        for key in (payment["workshop"]["evidence_id"], payment.get("record_evidence_id")):
            if key and key not in citations:
                citations.append(key)
    if "groups" in fraud:
        result["fraud_groups"] = fraud["groups"]
    comparison = consistency.get("vehicle_identity_comparison")
    if comparison:
        result["vehicle_identity_comparison"] = comparison
        for side in ("claimant", "workshop"):
            evidence_id = comparison[side]["evidence_id"]
            if evidence_id not in citations:
                citations.append(evidence_id)
    if store["fraud"] != fraud or store["consistency"] != consistency:
        raise ClaimError("invalid_input", "Stored assessment disagrees with the supporting evidence")

    if not issues:
        confidence = min(
            row["confidence"] for row in evidence.values()
            if row["evidence_id"] in citations or row.get("attributes", {}).get("clause_id") in citations
        )
        if confidence < MIN_AUTOMATIC_CONFIDENCE:
            issues.append(
                f"Supporting evidence confidence ({confidence:g}) is below "
                f"the automatic coverage threshold ({MIN_AUTOMATIC_CONFIDENCE:g})."
            )
    if fraud_review:
        declared = evidence["ev-form-amount"]["attributes"]["amount_eur"]
        estimate = evidence["ev-repair-estimate"]["attributes"]
        result.update(
            decision="undetermined", route="fraud_review", needs_human_review=True,
            fraud_risk="high", confidence=0.0,
            explanation=(
                f"The form declares EUR {declared} for an incident on {incident['date']}. "
                f"The repair estimate totals EUR {estimate['amount_eur']} and predates the incident "
                f"({estimate['date']}). A fraud reviewer must investigate both discrepancies "
                "before coverage can be determined."
            ),
        )
        if payment and payment["status"] == "matched_payment":
            result["explanation"] = " ".join(fraud["signals"])
        other_issues = [issue for issue in issues if issue not in fraud["signals"]]
        if other_issues:
            result["explanation"] += " " + " ".join(other_issues)
    elif issues:
        result.update(
            decision="undetermined", route="human_review", needs_human_review=True,
            fraud_risk="flagged" if fraud["signals"] else "unknown", confidence=0.0,
            explanation=" ".join(issues) + " A reviewer must assess coverage.",
        )
    elif mechanical:
        result.update(
            decision="not_covered", route="automatic", needs_human_review=False,
            fraud_risk="low", confidence=confidence,
            explanation=(
                f"The form reports mechanical failure without a collision. Clause {contract['citations'][0]} excludes "
                "this event from collision coverage and the policy lists no applicable breakdown benefit."
            ),
        )
    else:
        result.update(_covered_collision(evidence, confidence, contract["eligible_amount_eur"]))
    if "context_review" in store or "context_failure" in store:
        apply_context_review(result, store)
    expects_audio = any(item["role"] == "audio_statement" for item in store.get("attachment_manifest", []))
    if (store.get("specialist_version") == 1 or expects_audio or any(e["source_type"] == "audio" for e in evidence.values())) and "specialist_findings" not in store:
        raise ClaimError("invalid_input", "A specialist-enabled dossier requires saved findings.")
    if "specialist_findings" in store:
        from .specialists import apply_specialists
        apply_specialists(result, store)
    validate_citations(result, store)
    return result
