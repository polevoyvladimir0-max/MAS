"""Pipeline endpoints — job status, encounter jobs, retry."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.encounter import Encounter
from app.models.pipeline_job import PipelineJob
from app.models.enums import PipelineJobStatus
from app.models.user import User
from app.schemas.pipeline_job import PipelineJobResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["pipeline"])


@router.get(
    "/pipeline/{job_id}",
    response_model=PipelineJobResponse,
)
async def get_pipeline_job(
    job_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PipelineJob:
    """Get pipeline job status by ID. Tenant-isolated via clinic_id."""
    result = await db.execute(
        select(PipelineJob).where(
            PipelineJob.id == job_id,
            PipelineJob.clinic_id == current_user.clinic_id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"PipelineJob {job_id} not found",
        )
    return job


@router.get(
    "/pipeline/encounter/{encounter_id}",
    response_model=list[PipelineJobResponse],
)
async def get_pipeline_jobs_by_encounter(
    encounter_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[PipelineJob]:
    """List all pipeline jobs for an encounter. Tenant-isolated."""
    # Verify encounter belongs to user's clinic
    enc_result = await db.execute(
        select(Encounter).where(
            Encounter.id == encounter_id,
            Encounter.clinic_id == current_user.clinic_id,
            Encounter.is_deleted == False,  # noqa: E712
        )
    )
    encounter = enc_result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Encounter {encounter_id} not found",
        )

    result = await db.execute(
        select(PipelineJob)
        .where(PipelineJob.encounter_id == encounter_id)
        .order_by(PipelineJob.created_at.desc())
    )
    return list(result.scalars().all())


@router.post(
    "/pipeline/{job_id}/retry",
    response_model=PipelineJobResponse,
)
async def retry_pipeline_job(
    job_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PipelineJob:
    """Retry a failed pipeline job. Resets status to queued and re-triggers."""
    result = await db.execute(
        select(PipelineJob).where(
            PipelineJob.id == job_id,
            PipelineJob.clinic_id == current_user.clinic_id,
        )
    )
    job = result.scalar_one_or_none()
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"PipelineJob {job_id} not found",
        )

    if job.status == PipelineJobStatus.DONE.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Job already completed successfully. Create new encounter for re-processing.",
        )

    if job.status != PipelineJobStatus.ERROR.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot retry job in status '{job.status}'. Only 'error' jobs can be retried.",
        )

    # Reset job state
    job.status = PipelineJobStatus.QUEUED.value
    job.current_step = None
    job.error_message = None
    job.error_step = None
    job.retry_count += 1
    job.started_at = None
    job.completed_at = None
    job.vad_audio_uri = None
    job.transcript_uri = None
    job.extract_uri = None

    await db.flush()
    await db.refresh(job)

    # Re-trigger pipeline
    try:
        from workers.tasks.pipeline import trigger_pipeline

        trigger_pipeline(
            job_id=str(job.id),
            audio_record_id=str(job.audio_record_id),
            note_id=str(job.clinical_note_id),
        )
        logger.info("Pipeline retried: job=%s retry_count=%d", job.id, job.retry_count)
    except Exception:
        logger.exception("Failed to re-trigger pipeline for job=%s", job.id)

    return job
