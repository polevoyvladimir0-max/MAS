"""Clinic model — tenant root."""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin


class Clinic(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "clinics"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Relationships
    users = relationship("User", back_populates="clinic", lazy="selectin")
    patients = relationship("Patient", back_populates="clinic", lazy="selectin")
    encounters = relationship("Encounter", back_populates="clinic", lazy="selectin")
