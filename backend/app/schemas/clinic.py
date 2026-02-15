"""Clinic Pydantic schemas."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ClinicCreate(BaseModel):
    name: str
    address: str | None = None
    phone: str | None = None


class ClinicResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    address: str | None = None
    phone: str | None = None
