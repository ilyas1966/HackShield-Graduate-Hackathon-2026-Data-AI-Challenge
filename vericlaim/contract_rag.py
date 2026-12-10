"""Evidence-bound contract review. Model proposals may only add reviewer questions."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .contract_local import local_contract_question
from .contract_retrieval import contract_packet, packet_hash
from .errors import ClaimError
from .model_config import model_identity


class ContractQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    question: str = Field(max_length=800)
    policy_passage: str = Field(max_length=200)
    claim_fact: str = Field(max_length=120)

    @model_validator(mode="after")
    def material_question_has_two_sources(self):
        if (
            len({bool(self.question), bool(self.policy_passage), bool(self.claim_fact)})
            != 1
        ):
            raise ValueError("A question needs both a policy passage and a claim fact.")
        return self


class ContractInference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["deterministic", "local", "injected", "recorded"]
    model_id: str = Field(min_length=1, max_length=300)
    packet_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    question: ContractQuestion | None = None
    failure: (
        Literal["provider_unavailable", "invalid_model_response", "citation_invalid"]
        | None
    ) = None

    @model_validator(mode="after")
    def result_or_failure(self):
        if self.mode == "deterministic":
            if self.question or self.failure or self.model_id != "none":
                raise ValueError(
                    "Deterministic retrieval cannot include a model result."
                )
        elif (self.question is None) == (self.failure is None):
            raise ValueError("An inference requires a response or a failure.")
        return self


def _result(store, packet, inference):
    if packet is None:
        return {
            "stage": "contract",
            "mode": "deterministic",
            "status": "review",
            "summary": "The file lacks a bound, readable policy inventory. Obtain the applicable wording.",
            "citations": ["ev-contract-status"]
            if any(r["evidence_id"] == "ev-contract-status" for r in store["evidences"])
            else ["ev-policy-terms"],
            "details": {"passages": []},
        }
    if inference.packet_sha256 != packet_hash(packet):
        raise ClaimError(
            "citation_invalid",
            "Contract interpretation belongs to different policy or claim evidence.",
        )
    passages = {row["passage_id"]: row for row in packet["passages"]}
    # Candidate passages are available for inspection. Only the verified basis
    # and any specifically cited review question are decision grounds.
    citations = list(store["contract_finding"]["citations"])
    summary = "Retrieved the applicable policy wording for the arbiter."
    issues = list(store["contract_finding"]["issues"])
    if packet["omitted_passages"]:
        issues.append(
            "Some linked or required passages exceed the review packet budget."
        )
    if inference.question and inference.question.question:
        item = inference.question
        if (
            item.policy_passage not in passages
            or item.claim_fact not in packet["facts"]
        ):
            raise ClaimError(
                "citation_invalid",
                "Contract question cites a source outside the reviewed packet.",
            )
        issues.append(item.question)
        citations = list(
            dict.fromkeys(
                [
                    passages[item.policy_passage]["evidence_id"],
                    item.claim_fact,
                    *citations,
                ]
            )
        )
    status = "ok"
    if issues:
        status, summary = "review", " ".join(issues)
    if inference.failure:
        status, summary = (
            "failed",
            f"Contract interpretation failed ({inference.failure}). Verify the policy manually.",
        )
    return {
        "stage": "contract",
        "mode": inference.mode,
        "status": status,
        "summary": summary,
        "citations": citations,
        "details": {**packet, "inference": inference.model_dump()},
    }


def analyze_contract(
    store: dict,
    folder: Path,
    *,
    model_path: Path | None = None,
    reasoner: Callable[[dict], dict] | None = None,
    model_id: str = "injected",
) -> dict:
    """Use only the bound store. Model location is operator configuration, never an upload."""
    packet = contract_packet(store)
    if packet is None:
        return _result(store, None, None)
    model = model_path
    mode = "injected" if reasoner else ("local" if model else "deterministic")
    error = None
    question = None
    identity = model_id if reasoner else ("unavailable" if model else "none")
    try:
        if reasoner is not None:
            question = ContractQuestion.model_validate(reasoner(packet))
        elif model is not None:
            identity = model_identity(model)
            question = ContractQuestion.model_validate(
                local_contract_question(packet, model)
            )
    except (OSError, subprocess.SubprocessError):
        error = "provider_unavailable"
    except (ValueError, TypeError):
        error = "invalid_model_response"
    digest = packet_hash(packet)
    inference = ContractInference(
        mode=mode,
        model_id=identity,
        packet_sha256=digest,
        question=question,
        failure=error,
    )
    try:
        return _result(store, packet, inference)
    except ClaimError:
        failed = inference.model_copy(
            update={"question": None, "failure": "citation_invalid"}
        )
        return _result(store, packet, failed)


def validate_contract(result: dict, store: dict) -> None:
    """Recompute retrieval and disposition without accessing source documents or providers."""
    packet = contract_packet(store)
    try:
        inference = (
            ContractInference.model_validate(result["details"]["inference"])
            if packet is not None
            else None
        )
    except (ValidationError, TypeError, KeyError) as exc:
        raise ClaimError("invalid_input", "Invalid contract inference record.") from exc
    if result != _result(store, packet, inference):
        raise ClaimError(
            "citation_invalid",
            "Stored contract review disagrees with its supporting evidence.",
        )
