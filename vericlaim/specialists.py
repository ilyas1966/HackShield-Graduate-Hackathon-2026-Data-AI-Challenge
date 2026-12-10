"""Apply persisted specialist findings to an already derived decision during blind replay."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .errors import ClaimError


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: Literal["contract", "audio", "vision"]
    mode: str
    status: Literal["ok", "review", "failed"]
    summary: str
    citations: list[str]
    details: dict


def apply_specialists(decision, store):
    from .audio_agent import validate_audio
    from .contract_rag import validate_contract
    from .vision_agent import validate_vision

    validators = {
        "audio": validate_audio,
        "contract": validate_contract,
        "vision": validate_vision,
    }
    findings = store["specialist_findings"]
    if not isinstance(findings, list):
        raise ClaimError("invalid_input", "Expected a list of specialist findings.")
    seen = set()
    reasons = []
    requests = {
        "contract": "Please provide the applicable policy wording and any endorsements for the reported loss.",
        "audio": "Please clarify the recorded statement and how it relates to the written account.",
        "vision": "Please provide a clear view of the disputed component and identify the damage claimed.",
    }
    outstanding = []
    for item in findings:
        try:
            finding = Finding.model_validate(item)
        except ValidationError as exc:
            raise ClaimError("invalid_input", "Invalid specialist finding.") from exc
        if finding.stage in seen:
            raise ClaimError("invalid_input", "Duplicate specialist finding.")
        seen.add(finding.stage)
        validators[finding.stage](item, store)
        for ref in finding.citations:
            if ref not in decision["citations"]:
                decision["citations"].append(ref)
        if finding.status != "ok":
            reasons.append(finding.summary)
            outstanding.append(requests[finding.stage])
    expected = {"contract"}
    source_types = {r["source_type"] for r in store["evidences"]}
    if "image" in source_types:
        expected.add("vision")
    if "audio" in source_types or any(
        r["role"] == "audio_statement" for r in store.get("attachment_manifest", [])
    ):
        expected.add("audio")
    if seen != expected:
        raise ClaimError(
            "invalid_input", "Specialist findings are incomplete for this dossier."
        )
    if reasons:
        decision["information_requests"] = outstanding
        if decision["route"] == "automatic":
            decision.update(
                route="human_review",
                decision="undetermined",
                confidence=0.0,
                needs_human_review=True,
                explanation="Coverage requires human review.",
            )
            decision.pop("eligible_amount_eur", None)
        decision["explanation"] += " " + " ".join(reasons)
