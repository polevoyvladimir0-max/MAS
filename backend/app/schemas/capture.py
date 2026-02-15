"""Schemas for capture upload endpoint."""

from uuid import UUID

from pydantic import BaseModel


class CaptureUploadResponse(BaseModel):
    audio_id: str
    status: str
    pipeline_job_id: str | None = None
