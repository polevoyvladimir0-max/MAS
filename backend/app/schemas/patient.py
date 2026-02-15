"""Patient Pydantic schemas."""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PatientCreate(BaseModel):
    clinic_id: UUID
    full_name: str
    phone: str | None = None
    birth_date: date | None = None


class PatientResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    full_name: str
    phone: str | None = None
    birth_date: date | None = None
