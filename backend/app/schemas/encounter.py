"""Encounter Pydantic schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class EncounterCreate(BaseModel):
    patient_id: UUID | None = None
    doctor_id: UUID


class EncounterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    patient_id: UUID | None = None
    doctor_id: UUID | None = None
    status: str
    qr_token: str
    created_at: datetime


class EncounterRemoteResponse(BaseModel):
    """Minimal response for PWA remote — no sensitive IDs."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: str
    created_at: datetime


class EncounterListResponse(BaseModel):
    items: list[EncounterResponse]
    total: int
