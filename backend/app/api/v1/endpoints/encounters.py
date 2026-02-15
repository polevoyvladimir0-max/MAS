"""Encounter endpoints — CRUD + QR token lookup."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus
from app.models.patient import Patient
from app.models.user import User
from app.schemas.encounter import (
    EncounterCreate,
    EncounterListResponse,
    EncounterResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/encounters", tags=["encounters"])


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
    # Fix 4: FK existence + tenant check for doctor
    doctor = await db.get(User, payload.doctor_id)
    if not doctor or doctor.clinic_id != current_user.clinic_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Doctor {payload.doctor_id} not found in current clinic",
        )

    # Fix 4: FK existence + tenant check for patient (optional)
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
    response_model=EncounterResponse,
)
async def get_encounter_by_qr_token(
    qr_token: str,
    db: AsyncSession = Depends(get_db),
) -> Encounter:
    """Lookup encounter by QR token. Used by PWA remote — no auth required."""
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
