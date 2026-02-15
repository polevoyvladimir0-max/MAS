"""PipelineJob Pydantic schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PipelineJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    encounter_id: UUID
    audio_record_id: UUID
    status: str
    current_step: str | None = None
    error_message: str | None = None
    error_step: str | None = None
    retry_count: int
    started_at: datetime | None = None
    completed_at: datetime | None = None
