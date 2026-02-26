"""ClinicalNote Pydantic schemas with FDI validation."""

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.common import validate_fdi_number


class ToothSchema(BaseModel):
    """Single tooth entry conforming to endo_therapy_schema (legacy)."""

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
    """Top-level structure for LLM-extracted clinical JSON (legacy)."""

    chief_complaint: str | None = None
    teeth: list[ToothSchema] = []


# ── Extended dental clinical card models ────────────────────────────────────


class StatusLocalis(BaseModel):
    mucosa: Optional[str] = None
    periodontal_status: Optional[str] = None
    occlusion: Optional[str] = None
    other: Optional[str] = None


class EndoDetails(BaseModel):
    canals_found: Optional[int] = None
    working_lengths: Optional[list[float]] = None
    irrigation_solution: Optional[str] = None
    obturation_method: Optional[str] = None
    sealer: Optional[str] = None
    temporary_restoration: Optional[str] = None


class ToothEntry(BaseModel):
    fdi_number: int = Field(..., ge=11, le=48)
    status: Optional[str] = None
    condition: Optional[str] = None
    diagnosis: Optional[str] = None
    surfaces_involved: Optional[list[str]] = None
    mobility: Optional[int] = Field(None, ge=0, le=3)
    existing_restorations: Optional[str] = None
    treatment_performed: Optional[str] = None
    endo_details: Optional[EndoDetails] = None
    materials: Optional[list[str]] = None
    anesthesia: Optional[str] = None
    notes: Optional[str] = None


class TreatmentStep(BaseModel):
    step: Optional[int] = None
    description: str
    teeth_involved: Optional[list[int]] = None
    category: Optional[str] = None
    timeframe: Optional[str] = None


class Prescription(BaseModel):
    drug: str
    dosage: Optional[str] = None
    frequency: Optional[str] = None
    duration: Optional[str] = None


class DentalClinicalNote(BaseModel):
    """Амбулаторная стоматологическая карта — расширенная схема.
    Обратно совместима: старые draft_json с chief_complaint парсятся."""

    complaints: Optional[str] = None
    chief_complaint: Optional[str] = None  # backward compat alias
    general_condition: Optional[str] = None
    life_anamnesis: Optional[str] = None
    allergy_anamnesis: Optional[str] = None
    disease_anamnesis: Optional[str] = None
    status_localis: Optional[StatusLocalis] = None
    teeth: list[ToothEntry] = Field(default_factory=list)
    diagnosis_summary: Optional[str] = None
    treatment_plan: Optional[list[TreatmentStep]] = None
    treatment_performed_summary: Optional[str] = None
    recommendations: Optional[str] = None
    prescriptions: Optional[list[Prescription]] = None
    next_visit: Optional[str] = None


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
    validation_warnings: list[Any] | None = None
    updated_at: datetime
