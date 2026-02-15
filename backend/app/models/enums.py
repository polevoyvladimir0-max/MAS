"""Enum definitions for domain models."""

import enum


class UserRole(str, enum.Enum):
    DOCTOR = "doctor"
    ADMIN = "admin"
    ASSISTANT = "assistant"


class EncounterStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    RECORDING = "recording"
    PROCESSING = "processing"
    DRAFT_READY = "draft_ready"
    APPROVED = "approved"
    COMPLETED = "completed"


class NoteStatus(str, enum.Enum):
    PENDING = "pending"
    DRAFT_READY = "draft_ready"
    APPROVED = "approved"


class PipelineJobStatus(str, enum.Enum):
    QUEUED = "queued"
    VAD_PROCESSING = "vad_processing"
    ASR_RUNNING = "asr_running"
    LLM_EXTRACTING = "llm_extracting"
    VALIDATING = "validating"
    DONE = "done"
    ERROR = "error"


class PipelineStep(str, enum.Enum):
    VAD = "vad"
    ASR = "asr"
    LLM_EXTRACT = "llm_extract"
    VALIDATE = "validate"
