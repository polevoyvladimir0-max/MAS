"""Encounter endpoints — CRUD + QR token lookup + note polling."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus
from app.models.patient import Patient
from app.models.pipeline_job import PipelineJob
from app.models.user import User
from app.schemas.clinical_note import NoteResponse
from app.schemas.encounter import (
    EncounterCreate,
    EncounterListResponse,
    EncounterRemoteResponse,
    EncounterResponse,
)
from app.schemas.pipeline_job import PipelineJobResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/encounters", tags=["encounters"])


# ── Private helpers ───────────────────────────────────────────────────────


async def _get_encounter_for_clinic(
    encounter_id: UUID,
    clinic_id: UUID,
    db: AsyncSession,
) -> Encounter:
    """Fetch encounter with tenant isolation."""
    result = await db.execute(
        select(Encounter).where(
            Encounter.id == encounter_id,
            Encounter.clinic_id == clinic_id,
            Encounter.is_deleted == False,  # noqa: E712
        )
    )
    encounter = result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Encounter {encounter_id} not found",
        )
    return encounter


# ── Endpoints ─────────────────────────────────────────────────────────────


@router.post(
    "/",
    response_model=EncounterResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_encounter(
    payload: EncounterCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Encounter:
    """Create a new encounter. Generates qr_token automatically."""
    # FK existence + tenant check for doctor
    doctor = await db.get(User, payload.doctor_id)
    if not doctor or doctor.clinic_id != current_user.clinic_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Doctor {payload.doctor_id} not found in current clinic",
        )

    # FK existence + tenant check for patient (optional)
    if payload.patient_id is not None:
        patient = await db.get(Patient, payload.patient_id)
        if not patient or patient.clinic_id != current_user.clinic_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Patient {payload.patient_id} not found in current clinic",
            )

    encounter = Encounter(
        clinic_id=current_user.clinic_id,
        patient_id=payload.patient_id,
        doctor_id=payload.doctor_id,
        status=EncounterStatus.SCHEDULED.value,
        created_by=current_user.id,
    )
    db.add(encounter)
    await db.flush()
    await db.refresh(encounter)
    logger.info(
        "Encounter created: id=%s qr_token=%s", encounter.id, encounter.qr_token
    )
    return encounter


@router.get("/", response_model=EncounterListResponse)
async def list_encounters(
    doctor_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """List encounters for current user's clinic. Optional doctor_id filter."""
    clinic_id = current_user.clinic_id

    query = select(Encounter).where(
        Encounter.clinic_id == clinic_id,
        Encounter.is_deleted == False,  # noqa: E712
    )
    if doctor_id is not None:
        query = query.where(Encounter.doctor_id == doctor_id)

    query = query.order_by(Encounter.created_at.desc())

    # Total count
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar_one()

    # Fetch items
    result = await db.execute(query)
    items = list(result.scalars().all())

    return {"items": items, "total": total}


@router.get(
    "/{qr_token}",
    response_model=EncounterRemoteResponse,
)
async def get_encounter_by_qr_token(
    qr_token: str,
    db: AsyncSession = Depends(get_db),
) -> Encounter:
    """Lookup encounter by QR token. Used by PWA remote — no auth required.

    Returns minimal data (no doctor_id, patient_id, clinic_id).
    """
    # TODO: add rate limiting (slowapi) — public endpoint, brute-force vector
    result = await db.execute(
        select(Encounter).where(
            Encounter.qr_token == qr_token,
            Encounter.is_deleted == False,  # noqa: E712
        )
    )
    encounter = result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Encounter not found for the provided QR token",
        )
    return encounter


@router.get(
    "/{encounter_id}/note-status",
)
async def get_encounter_note_status(
    encounter_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Get current note + pipeline status for encounter. Used by frontend for polling."""
    encounter = await _get_encounter_for_clinic(encounter_id, current_user.clinic_id, db)

    # Get clinical note (defense-in-depth: clinic_id filter)
    note_result = await db.execute(
        select(ClinicalNote).where(
            ClinicalNote.encounter_id == encounter_id,
            ClinicalNote.clinic_id == current_user.clinic_id,
        )
    )
    note = note_result.scalar_one_or_none()

    # Get latest pipeline job (defense-in-depth: clinic_id filter)
    pipeline_result = await db.execute(
        select(PipelineJob)
        .where(
            PipelineJob.encounter_id == encounter_id,
            PipelineJob.clinic_id == current_user.clinic_id,
        )
        .order_by(PipelineJob.created_at.desc())
        .limit(1)
    )
    job = pipeline_result.scalar_one_or_none()

    return {
        "encounter_id": str(encounter_id),
        "encounter_status": encounter.status,
        "note": NoteResponse.model_validate(note) if note else None,
        "pipeline": PipelineJobResponse.model_validate(job) if job else None,
    }
