"""ValidationFlag schema — structured validation result for clinical notes."""

from typing import Literal
from pydantic import BaseModel, Field


class ValidationFlag(BaseModel):
    """A single clinical validation finding."""

    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "INFO"] = Field(
        description="CRITICAL=blocks signing, HIGH=strong warning, MEDIUM=advisory, INFO=informational"
    )
    code: str = Field(
        description="Machine-readable rule code, e.g. 'allergy_anesthesia_conflict'"
    )
    message: str = Field(
        description="Human-readable Russian message for the doctor"
    )
    evidence: str | None = Field(
        default=None,
        description="Quote from transcript or draft_json that triggered this flag"
    )
    suggestion: str | None = Field(
        default=None,
        description="Suggested correction or alternative"
    )
    requires_confirmation: bool = Field(
        default=False,
        description="True if doctor must explicitly confirm before note can be signed"
    )
    source: Literal["hard_rule", "llm_validator"] = Field(
        default="hard_rule",
        description="Which component generated this flag"
    )

    def to_dict(self) -> dict:
        return self.model_dump(mode="json", exclude_none=False)
