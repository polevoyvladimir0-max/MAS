"""Re-export all ORM models for convenient imports and Alembic discovery."""

from app.models.base import Base  # noqa: F401
from app.models.clinic import Clinic  # noqa: F401
from app.models.user import User  # noqa: F401
from app.models.patient import Patient  # noqa: F401
from app.models.encounter import Encounter  # noqa: F401
from app.models.audio_record import AudioRecord  # noqa: F401
from app.models.clinical_note import ClinicalNote  # noqa: F401
from app.models.pipeline_job import PipelineJob  # noqa: F401
from app.models.enums import (  # noqa: F401
    EncounterStatus,
    NoteStatus,
    PipelineJobStatus,
    PipelineStep,
    UserRole,
)

__all__ = [
    "Base",
    "Clinic",
    "User",
    "Patient",
    "Encounter",
    "AudioRecord",
    "ClinicalNote",
    "PipelineJob",
    "EncounterStatus",
    "NoteStatus",
    "PipelineJobStatus",
    "PipelineStep",
    "UserRole",
]
