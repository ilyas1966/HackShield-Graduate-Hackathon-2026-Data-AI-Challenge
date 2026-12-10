class ClaimError(ValueError):
    """A claim-processing failure that can be reported to a CLI caller."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def stage_outcomes(evidences, verification_failures):
    """Describe recoverable failures using the same vocabulary at every boundary."""
    outcomes = []
    sources = {e["evidence_id"]: e["source_ref"] for e in evidences}

    def record(evidence_id, stage, code, fact, consequence, message):
        outcomes.append({"stage": stage, "error_code": code, "evidence_id": evidence_id,
                         "source_ref": sources[evidence_id], "affected_fact": fact,
                         "consequence": consequence, "message": message})

    for row in evidences:
        key = row["evidence_id"]
        attrs = row.get("attributes", {})
        code = attrs.get("error_code", "extraction_failed")
        if key == "ev-estimate-status":
            record(key, "repair_extraction", code, "repair estimate", "review_required", row["claim"])
        elif key == "ev-contract-status":
            record(key, "contract_ingestion", code, "policy clauses", "review_required", row["claim"])
        elif key.startswith("ev-attachment-") and key.endswith("-status"):
            record(key, attrs.get("stage", "classification"), code, "attachment evidence",
                   "review_required", row["claim"])
        elif row["source_type"] == "image" and "reason" in attrs:
            record(key, "image_extraction", "low_quality", "visual observation",
                   "observation_unavailable", row["claim"])

    for failure in verification_failures:
        record(failure["photo_evidence_id"], "photo_verification", failure["status"],
               "verified visual statement", "review_required", failure["message"])
    return outcomes
