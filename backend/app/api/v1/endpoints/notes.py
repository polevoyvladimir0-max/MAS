"""ClinicalNote endpoints — read, update draft, approve, PDF download/regenerate."""

import logging
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.storage import MinIOStorage, get_storage
from app.db.session import get_db
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus
from app.models.patient import Patient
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


async def _generate_and_upload_pdf(
    note: ClinicalNote,
    encounter: Encounter,
    doctor: User,
    db: AsyncSession,
    storage: MinIOStorage,
) -> str | None:
    """Generate PDF, upload to MinIO, set note fields. Returns pdf_uri or None on failure.

    NOTE: Does NOT flush — caller is responsible for a single flush.
    """
    try:
        from app.services.pdf_generator import get_pdf_generator

        # Load related entities
        patient = await db.get(Patient, encounter.patient_id)
        clinic = await db.get(Clinic, encounter.clinic_id)

        if patient is None or clinic is None:
            logger.error("Missing patient or clinic for PDF generation: note=%s", note.id)
            return None

        pdf_generator = get_pdf_generator()
        html = pdf_generator.render_html(
            note=note,
            encounter=encounter,
            patient=patient,
            doctor=doctor,
            clinic=clinic,
        )
        pdf_bytes = pdf_generator.generate_pdf(html)

        # Upload PDF to MinIO
        pdf_key = f"pdfs/{encounter.id}/{note.id}.pdf"
        pdf_uri = await storage.upload_file(
            pdf_bytes, pdf_key, content_type="application/pdf"
        )

        # Set fields (no flush — caller handles it)
        note.final_html = html
        note.pdf_uri = pdf_uri

        logger.info("PDF generated: note=%s uri=%s size=%d", note.id, pdf_uri, len(pdf_bytes))
        return pdf_uri

    except Exception:
        # PDF generation failure should NOT block approve
        logger.exception("PDF generation failed for note=%s", note.id)
        return None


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
    storage: MinIOStorage = Depends(get_storage),
) -> ClinicalNote:
    """Approve a clinical note. Generates PDF and updates encounter to completed."""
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

    # Fetch parent encounter (defense-in-depth: clinic_id filter)
    enc_result = await db.execute(
        select(Encounter).where(
            Encounter.id == note.encounter_id,
            Encounter.clinic_id == current_user.clinic_id,
        )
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

    logger.info("Note %s approved by doctor %s at %s", note_id, current_user.id, now.isoformat())

    # Generate PDF (non-blocking — failure doesn't undo approve)
    pdf_uri = await _generate_and_upload_pdf(note, encounter, current_user, db, storage)

    # Set encounter status: completed if PDF ok, approved otherwise
    encounter.status = EncounterStatus.COMPLETED.value if pdf_uri else EncounterStatus.APPROVED.value
    encounter.updated_by = current_user.id

    # Single flush for all changes
    await db.flush()
    await db.refresh(note)
    return note


@router.get(
    "/{note_id}/pdf",
)
async def download_pdf(
    note_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: MinIOStorage = Depends(get_storage),
) -> Response:
    """Download the generated PDF for a clinical note."""
    note = await _get_note_for_clinic(note_id, current_user.clinic_id, db)

    if not note.pdf_uri:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="PDF not generated yet. Approve the note first.",
        )

    # Download from MinIO via URI
    try:
        pdf_data = await storage.download_by_uri(note.pdf_uri)
    except Exception:
        logger.exception("Failed to download PDF: note=%s uri=%s", note_id, note.pdf_uri)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to download PDF from storage",
        )

    filename = f"clinical_note_{note.encounter_id}.pdf"
    return Response(
        content=pdf_data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/{note_id}/pdf/regenerate",
    response_model=NoteResponse,
)
async def regenerate_pdf(
    note_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    storage: MinIOStorage = Depends(get_storage),
) -> ClinicalNote:
    """Regenerate PDF for an approved note (e.g. after initial generation failure)."""
    note = await _get_note_for_clinic(note_id, current_user.clinic_id, db)

    if note.status != NoteStatus.APPROVED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Can only regenerate PDF for approved notes. Current status: '{note.status}'.",
        )

    # Fetch encounter (defense-in-depth: clinic_id filter)
    enc_result = await db.execute(
        select(Encounter).where(
            Encounter.id == note.encounter_id,
            Encounter.clinic_id == current_user.clinic_id,
        )
    )
    encounter = enc_result.scalar_one_or_none()
    if encounter is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Parent encounter not found",
        )

    pdf_uri = await _generate_and_upload_pdf(note, encounter, current_user, db, storage)

    if pdf_uri is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF regeneration failed. Check server logs.",
        )

    # If encounter was stuck at approved, move to completed
    if encounter.status == EncounterStatus.APPROVED.value:
        encounter.status = EncounterStatus.COMPLETED.value

    await db.flush()
    await db.refresh(note)
    return note
