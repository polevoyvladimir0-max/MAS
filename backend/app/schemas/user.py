"""User Pydantic schemas."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.enums import UserRole


class UserCreate(BaseModel):
    clinic_id: UUID
    role: UserRole
    full_name: str
    specialty: str | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    clinic_id: UUID
    role: str
    full_name: str
    specialty: str | None = None
