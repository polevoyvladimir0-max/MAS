"""Recording endpoints — start/stop recording, capture upload, agent status."""

import logging
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.v1.endpoints.ws import capture_manager
from app.core.config import settings
from app.core.storage import MinIOStorage, get_storage
from app.db.session import get_db
from app.models.audio_record import AudioRecord
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus, PipelineJobStatus
from app.models.pipeline_job import PipelineJob
from app.models.user import User
from app.schemas.capture import CaptureUploadResponse
from app.schemas.encounter import EncounterResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["recording"])

MAX_UPLOAD_BYTES = 200 * 1024 * 1024  # 200 MB
ALLOWED_AUDIO_TYPES = {"audio/opus", "audio/ogg", "audio/wav", "application/octet-stream"}


# ── Private helpers ───────────────────────────────────────────────────────────


async def _get_encounter_by_qr(
    qr_token: str,
    db: AsyncSession,
    *,
    require_clinic_id: UUID | None = None,
) -> Encounter:
    """Fetch encounter by qr_token. Optional tenant isolation."""
    query = select(Encounter).where(
        Encounter.qr_token == qr_token,
        Encounter.is_deleted == False,  # noqa: E712
    )
    if require_clinic_id is not None:
        query = query.where(Encounter.clinic_id == require_clinic_id)

    result = await db.execute(query)
    encounter = result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Encounter not found",
        )
    return encounter


def _validate_capture_key(x_capture_key: str = Header(...)) -> str:
    """Validate X-Capture-Key header against configured CAPTURE_API_KEY."""
    if x_capture_key != settings.CAPTURE_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid capture API key",
        )
    return x_capture_key


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.post(
    "/encounters/{qr_token}/record/start",
    response_model=EncounterResponse,
)
async def start_recording(
    qr_token: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Encounter:
    """Start recording for encounter. Sends command to capture-agent via WS."""
    encounter = await _get_encounter_by_qr(
        qr_token, db, require_clinic_id=current_user.clinic_id
    )

    # State machine: must be scheduled
    if encounter.status != EncounterStatus.SCHEDULED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot start recording: encounter status is '{encounter.status}', "
                f"expected '{EncounterStatus.SCHEDULED.value}'."
            ),
        )

    # Check capture-agent connected
    if not capture_manager.is_connected(qr_token):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Capture agent is not connected",
        )

    # Send start command
    sent = await capture_manager.send_command(
        qr_token,
        {
            "command": "start_recording",
            "encounter_id": str(encounter.id),
            "qr_token": qr_token,
        },
    )
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send command to capture agent",
        )

    # Transition state
    encounter.status = EncounterStatus.RECORDING.value
    encounter.updated_by = current_user.id
    await db.flush()
    await db.refresh(encounter)

    logger.info(
        "Recording started: encounter=%s qr_token=%s by user=%s",
        encounter.id,
        qr_token,
        current_user.id,
    )
    return encounter


@router.post(
    "/encounters/{qr_token}/record/stop",
    response_model=EncounterResponse,
)
async def stop_recording(
    qr_token: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Encounter:
    """Stop recording for encounter. Sends command to capture-agent via WS."""
    encounter = await _get_encounter_by_qr(
        qr_token, db, require_clinic_id=current_user.clinic_id
    )

    # State machine: must be recording
    if encounter.status != EncounterStatus.RECORDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot stop recording: encounter status is '{encounter.status}', "
                f"expected '{EncounterStatus.RECORDING.value}'."
            ),
        )

    # Send stop command
    sent = await capture_manager.send_command(
        qr_token,
        {
            "command": "stop_recording",
            "encounter_id": str(encounter.id),
            "qr_token": qr_token,
        },
    )
    if not sent:
        # Don't transition if WS send failed — leave as recording
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to send stop command to capture agent",
        )

    # Transition state
    encounter.status = EncounterStatus.PROCESSING.value
    encounter.updated_by = current_user.id
    await db.flush()
    await db.refresh(encounter)

    logger.info(
        "Recording stopped: encounter=%s qr_token=%s by user=%s",
        encounter.id,
        qr_token,
        current_user.id,
    )
    return encounter


@router.post(
    "/capture/upload",
    response_model=CaptureUploadResponse,
)
async def capture_upload(
    encounter_id: UUID = Form(...),
    file: UploadFile = File(...),
    device_info: str | None = Form(default=None),
    db: AsyncSession = Depends(get_db),
    storage: MinIOStorage = Depends(get_storage),
    _key: str = Depends(_validate_capture_key),
) -> dict:
    """Upload audio from capture-agent. Auth via X-Capture-Key header."""
    # Find encounter
    result = await db.execute(
        select(Encounter).where(
            Encounter.id == encounter_id,
            Encounter.is_deleted == False,  # noqa: E712
        )
    )
    encounter = result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Encounter {encounter_id} not found",
        )

    # State machine: must be processing
    if encounter.status != EncounterStatus.PROCESSING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot upload: encounter status is '{encounter.status}', "
                f"expected '{EncounterStatus.PROCESSING.value}'."
            ),
        )

    # Check for active pipeline — prevent duplicate uploads
    active_job_result = await db.execute(
        select(PipelineJob).where(
            PipelineJob.encounter_id == encounter_id,
            PipelineJob.status.not_in([
                PipelineJobStatus.ERROR.value,
                PipelineJobStatus.DONE.value,
            ]),
        )
    )
    active_job = active_job_result.scalar_one_or_none()
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Pipeline already active for this encounter "
                f"(job_id={active_job.id}, status={active_job.status})"
            ),
        )

    # Validate content type (Fix 3)
    if file.content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                f"Unsupported media type: {file.content_type}. "
                f"Expected one of: {', '.join(sorted(ALLOWED_AUDIO_TYPES))}"
            ),
        )

    # Read with size limit (Fix 2)
    file_data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(file_data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum size of {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )

    file_ext = file.filename.rsplit(".", 1)[-1] if file.filename and "." in file.filename else "opus"
    s3_key = f"audio/{encounter_id}/{uuid4()}.{file_ext}"

    # Upload to MinIO
    file_uri = await storage.upload_file(
        file_data=file_data,
        key=s3_key,
        content_type=file.content_type or "audio/opus",
    )

    # Create AudioRecord
    audio_record = AudioRecord(
        clinic_id=encounter.clinic_id,
        encounter_id=encounter_id,
        file_uri=file_uri,
        device_info=device_info,
    )
    db.add(audio_record)

    # Create ClinicalNote with status pending (if not exists)
    existing_note_result = await db.execute(
        select(ClinicalNote).where(ClinicalNote.encounter_id == encounter_id)
    )
    clinical_note = existing_note_result.scalar_one_or_none()
    if clinical_note is None:
        clinical_note = ClinicalNote(
            clinic_id=encounter.clinic_id,
            encounter_id=encounter_id,
            status=NoteStatus.PENDING.value,
        )
        db.add(clinical_note)
        await db.flush()
        await db.refresh(clinical_note)
        logger.info("Created pending ClinicalNote for encounter=%s", encounter_id)

    await db.flush()
    await db.refresh(audio_record)

    # Create PipelineJob and trigger Celery pipeline
    pipeline_job = PipelineJob(
        clinic_id=encounter.clinic_id,
        encounter_id=encounter_id,
        audio_record_id=audio_record.id,
        clinical_note_id=clinical_note.id,
        status=PipelineJobStatus.QUEUED.value,
    )
    db.add(pipeline_job)
    await db.flush()
    await db.refresh(pipeline_job)

    # CRITICAL: commit BEFORE triggering Celery — worker must see data in DB.
    # get_db() does commit() after yield, but that's too late if Celery picks up
    # the task before the request finishes. Explicit commit here is safe —
    # the second commit() in get_db() is a no-op on already-committed session.
    await db.commit()

    logger.info(
        "Audio uploaded: audio_id=%s encounter=%s uri=%s pipeline_job=%s",
        audio_record.id,
        encounter_id,
        file_uri,
        pipeline_job.id,
    )

    # Trigger Celery pipeline (import locally to avoid circular deps)
    try:
        from workers.tasks.pipeline import trigger_pipeline

        trigger_pipeline(
            job_id=str(pipeline_job.id),
            audio_record_id=str(audio_record.id),
            note_id=str(clinical_note.id),
        )
        logger.info("Pipeline triggered for job=%s", pipeline_job.id)
    except Exception:
        # Log but don't fail the upload — pipeline can be retried
        logger.exception("Failed to trigger pipeline for job=%s", pipeline_job.id)

    return {
        "audio_id": str(audio_record.id),
        "status": "uploaded",
        "pipeline_job_id": str(pipeline_job.id),
    }


@router.get(
    "/encounters/{qr_token}/agent-status",
)
async def agent_status(qr_token: str) -> dict:
    """Check if capture-agent is connected for this encounter."""
    connected = capture_manager.is_connected(qr_token)
    return {"connected": connected}
