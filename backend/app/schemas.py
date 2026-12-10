from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Name = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$")
]
Amount = Annotated[float, Field(ge=0, le=1e12, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Incident(Input):
    type: Literal["collision", "mechanical_failure", "unspecified"] = "unspecified"
    date: date
    description: Annotated[str, Field(min_length=1, max_length=8000)]
    estimated_amount_eur: Amount


class Policy(Input):
    policy_id: Name
    coverage: list[Name] = Field(default_factory=list, max_length=30)
    effective_from: date | None = None
    effective_to: date | None = None
    deductible_eur: Amount | None = None
    contract_ref: Name | None = None


class Submission(Input):
    claim_id: Name
    domain: Literal["auto"] = "auto"
    incident: Incident
    policy: Policy | None = None


Route = Literal["automatic", "human_review", "fraud_review"]


class Case(BaseModel):
    id: str
    claim_id: str
    description: str
    source: Literal["Organizer", "Submission", "Recorded replay"]
    status: Literal["ready", "analyzed", "invalid"]
    route: Route | None = None


class Decision(BaseModel):
    model_config = ConfigDict(extra="allow")
    claim_id: str
    decision: Literal["covered", "not_covered", "undetermined"]
    route: Route
    eligible_amount_eur: float | None = None
    needs_human_review: bool
    confidence: float
    fraud_score: float
    fraud_signals: list[str]
    explanation: str
    citations: list[str]


class Evidence(BaseModel):
    evidence_id: str
    source_type: str
    source_ref: str
    claim: str
    confidence: float
    attributes: dict = Field(default_factory=dict)


class Store(BaseModel):
    model_config = ConfigDict(extra="allow")
    claim_id: str
    domain: str
    evidences: list[Evidence]
    contract_finding: dict
    fraud: dict
    consistency: dict


class Analysis(BaseModel):
    decision: Decision
    store: Store


class Letter(BaseModel):
    subject: str
    body: str
