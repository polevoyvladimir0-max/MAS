"""ClinicalNote Pydantic schemas with FDI validation."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from app.schemas.common import validate_fdi_number


class ToothSchema(BaseModel):
    """Single tooth entry conforming to endo_therapy_schema."""

    fdi_number: int
    surfaces_involved: list[str] | None = None
    diagnosis: str | None = None
    endo_details: dict[str, Any] | None = None
    materials: list[str] | None = None

    @field_validator("fdi_number")
    @classmethod
    def check_fdi(cls, v: int) -> int:
        return validate_fdi_number(v)

    @field_validator("surfaces_involved")
    @classmethod
    def check_surfaces(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return v
        valid = {"O", "M", "D", "V", "L", "I"}
        for s in v:
            if s not in valid:
                raise ValueError(f"Invalid surface '{s}'. Must be one of: {valid}")
        return v


class DraftJsonSchema(BaseModel):
    """Top-level structure for LLM-extracted clinical JSON."""

    chief_complaint: str | None = None
    teeth: list[ToothSchema] = []


class NoteDraftUpdate(BaseModel):
    """Payload for PATCH /notes/{id} — updating draft_json."""

    draft_json: DraftJsonSchema


class NoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    encounter_id: UUID
    transcript_text: str | None = None
    draft_json: dict[str, Any] | None = None
    final_html: str | None = None
    pdf_uri: str | None = None
    status: str
    signed_by: UUID | None = None
    approved_at: datetime | None = None
    validation_warnings: dict[str, Any] | None = None
    updated_at: datetime
