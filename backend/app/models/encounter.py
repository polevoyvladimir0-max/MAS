"""Encounter model with state machine, audit and soft-delete."""

import secrets
from uuid import UUID

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import AuditMixin, Base, SoftDeleteMixin, UUIDPrimaryKeyMixin
from app.models.enums import EncounterStatus


def _generate_qr_token() -> str:
    """Generate a URL-safe token truncated to 24 chars."""
    return secrets.token_urlsafe(16)[:24]


class Encounter(UUIDPrimaryKeyMixin, AuditMixin, SoftDeleteMixin, Base):
    __tablename__ = "encounters"

    clinic_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    patient_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("patients.id", ondelete="SET NULL"),
        nullable=True,
    )
    doctor_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(50),
        default=EncounterStatus.SCHEDULED.value,
        nullable=False,
    )
    qr_token: Mapped[str] = mapped_column(
        String(24),
        unique=True,
        nullable=False,
        default=_generate_qr_token,
    )

    # Relationships
    clinic = relationship("Clinic", back_populates="encounters", lazy="selectin")
    patient = relationship("Patient", back_populates="encounters", lazy="selectin")
    doctor = relationship(
        "User",
        back_populates="encounters",
        foreign_keys=[doctor_id],
        lazy="selectin",
    )
    audio_records = relationship(
        "AudioRecord",
        back_populates="encounter",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    clinical_notes = relationship(
        "ClinicalNote",
        back_populates="encounter",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
