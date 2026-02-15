"""ClinicalNote endpoints — read, update draft, approve."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus
from app.models.user import User
from app.schemas.clinical_note import NoteDraftUpdate, NoteResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/notes", tags=["notes"])


# ── Private helpers ───────────────────────────────────────────────────────


async def _get_note_for_clinic(
    note_id: UUID,
    clinic_id: UUID,
    db: AsyncSession,
) -> ClinicalNote:
    """Fetch note with tenant isolation. Returns 404 if not found or wrong clinic."""
    result = await db.execute(
        select(ClinicalNote).where(
            ClinicalNote.id == note_id,
            ClinicalNote.clinic_id == clinic_id,
        )
    )
    note = result.scalar_one_or_none()
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Clinical note {note_id} not found",
        )
    return note


# ── Endpoints ─────────────────────────────────────────────────────────────


@router.get(
    "/{encounter_id}",
    response_model=NoteResponse,
)
async def get_note_by_encounter(
    encounter_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ClinicalNote:
    """Get the clinical note for a given encounter."""
    result = await db.execute(
        select(ClinicalNote).where(
            ClinicalNote.encounter_id == encounter_id,
            ClinicalNote.clinic_id == current_user.clinic_id,
        )
    )
    note = result.scalar_one_or_none()
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No clinical note found for encounter {encounter_id}",
        )
    return note


@router.patch(
    "/{note_id}",
    response_model=NoteResponse,
)
async def update_note_draft(
    note_id: UUID,
    payload: NoteDraftUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ClinicalNote:
    """Update draft_json. Only allowed when note status is draft_ready."""
    note = await _get_note_for_clinic(note_id, current_user.clinic_id, db)

    if note.status != NoteStatus.DRAFT_READY.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot edit note in status '{note.status}'. Must be '{NoteStatus.DRAFT_READY.value}'.",
        )

    note.draft_json = payload.draft_json.model_dump(mode="json")
    await db.flush()
    await db.refresh(note)
    logger.info("Note %s draft_json updated by user %s", note_id, current_user.id)
    return note


@router.post(
    "/{note_id}/approve",
    response_model=NoteResponse,
)
async def approve_note(
    note_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ClinicalNote:
    """Approve a clinical note. Validates state machine constraints."""
    note = await _get_note_for_clinic(note_id, current_user.clinic_id, db)

    # State machine: must be draft_ready
    if note.status != NoteStatus.DRAFT_READY.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot approve note in status '{note.status}'. Must be '{NoteStatus.DRAFT_READY.value}'.",
        )

    # Must have draft_json
    if not note.draft_json:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot approve note without draft_json.",
        )

    # Fetch parent encounter
    enc_result = await db.execute(
        select(Encounter).where(Encounter.id == note.encounter_id)
    )
    encounter = enc_result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Parent encounter not found",
        )

    # Verify encounter status
    if encounter.status != EncounterStatus.DRAFT_READY.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Encounter status is '{encounter.status}', expected '{EncounterStatus.DRAFT_READY.value}'.",
        )

    # Approve note
    now = datetime.now(timezone.utc)
    note.status = NoteStatus.APPROVED.value
    note.signed_by = current_user.id
    note.approved_at = now

    # Update encounter status (Encounter has AuditMixin → updated_by exists)
    encounter.status = EncounterStatus.APPROVED.value
    encounter.updated_by = current_user.id

    await db.flush()
    await db.refresh(note)

    logger.info(
        "Note %s approved by doctor %s at %s", note_id, current_user.id, now.isoformat()
    )
    # TODO Phase 5: trigger PDF generation via Celery task here
    return note
