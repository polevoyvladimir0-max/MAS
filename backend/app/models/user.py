"""User model (doctor / admin / assistant)."""

from uuid import UUID

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin
from app.models.enums import UserRole


class User(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "users"

    clinic_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("clinics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default=UserRole.DOCTOR.value,
    )
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    specialty: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Relationships
    clinic = relationship("Clinic", back_populates="users", lazy="selectin")
    encounters = relationship(
        "Encounter",
        back_populates="doctor",
        foreign_keys="[Encounter.doctor_id]",
        lazy="selectin",
    )
