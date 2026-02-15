"""Cross-tenant isolation tests for Phase 5 endpoints.

Ensures that notes/encounters from clinic A cannot be accessed by a doctor from clinic B.
Uses the auth stub which returns the first doctor found in the DB —
so we seed clinic_a's doctor first to make the auth stub pick them up.
"""

import secrets
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.storage import get_storage
from app.db.session import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus, UserRole
from app.models.patient import Patient
from app.models.user import User

from tests.conftest import _get_session_factory


# ── Helpers ──────────────────────────────────────────────────────────────


async def _seed_two_clinics(
    encounter_status: str = EncounterStatus.DRAFT_READY.value,
    note_status: str = NoteStatus.DRAFT_READY.value,
    with_note: bool = True,
    pdf_uri: str | None = None,
) -> dict:
    """Seed two clinics: A (auth doctor) and B (target encounter/note).

    The auth stub picks the first doctor in DB — so clinic_a's doctor
    is inserted first, making them the "current user".
    The encounter and note belong to clinic_b — cross-tenant.
    """
    clinic_a_id = uuid4()
    clinic_b_id = uuid4()
    doctor_a_id = uuid4()
    patient_b_id = uuid4()
    encounter_id = uuid4()
    note_id = uuid4()

    async with _get_session_factory()() as session:
        # Clinic A — auth doctor's clinic
        clinic_a = Clinic(id=clinic_a_id, name="Clinic A", address="Addr A", phone="+70001110001")
        session.add(clinic_a)
        await session.flush()

        doctor_a = User(
            id=doctor_a_id, clinic_id=clinic_a_id,
            role=UserRole.DOCTOR.value, full_name="Doctor A", specialty="therapy",
        )
        session.add(doctor_a)

        # Clinic B — target resources
        clinic_b = Clinic(id=clinic_b_id, name="Clinic B", address="Addr B", phone="+70001110002")
        session.add(clinic_b)
        await session.flush()

        patient_b = Patient(
            id=patient_b_id, clinic_id=clinic_b_id,
            full_name="Patient B", phone=f"+7{secrets.token_hex(5)}",
        )
        session.add(patient_b)
        await session.flush()

        encounter = Encounter(
            id=encounter_id, clinic_id=clinic_b_id,
            patient_id=patient_b_id,
            status=encounter_status,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.flush()

        if with_note:
            note = ClinicalNote(
                id=note_id, clinic_id=clinic_b_id,
                encounter_id=encounter_id, status=note_status,
                draft_json={
                    "chief_complaint": "Cross-tenant test",
                    "teeth": [{"fdi_number": 11, "diagnosis": "Caries"}],
                },
                pdf_uri=pdf_uri,
            )
            session.add(note)

        await session.commit()

    return {
        "clinic_a_id": clinic_a_id,
        "clinic_b_id": clinic_b_id,
        "doctor_a_id": doctor_a_id,
        "encounter_id": encounter_id,
        "note_id": note_id if with_note else None,
    }


def _make_client():
    """Build HTTPX client with mock storage DI override."""
    from unittest.mock import AsyncMock

    mock_storage = AsyncMock()
    mock_storage.upload_file.return_value = "s3://audio/pdfs/test/note.pdf"
    mock_storage.download_by_uri.return_value = b"%PDF-1.4 fake content"

    async def _override_get_db():
        async with _get_session_factory()() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_storage] = lambda: mock_storage
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test"), mock_storage


# ── Tests ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPhase5TenantIsolation:

    async def test_download_pdf_wrong_clinic_returns_404(self):
        """E.1: GET /notes/{id}/pdf for note in another clinic → 404."""
        ids = await _seed_two_clinics(
            encounter_status=EncounterStatus.APPROVED.value,
            note_status=NoteStatus.APPROVED.value,
            pdf_uri="s3://audio/pdfs/test/note.pdf",
        )
        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/notes/{ids['note_id']}/pdf")
        app.dependency_overrides.clear()
        assert resp.status_code == 404

    async def test_regenerate_pdf_wrong_clinic_returns_404(self):
        """E.2: POST /notes/{id}/pdf/regenerate for note in another clinic → 404."""
        ids = await _seed_two_clinics(
            encounter_status=EncounterStatus.APPROVED.value,
            note_status=NoteStatus.APPROVED.value,
        )
        client, _ = _make_client()
        async with client:
            resp = await client.post(f"/api/v1/notes/{ids['note_id']}/pdf/regenerate")
        app.dependency_overrides.clear()
        assert resp.status_code == 404

    async def test_approve_wrong_clinic_returns_404(self):
        """E.3: POST /notes/{id}/approve for note in another clinic → 404."""
        ids = await _seed_two_clinics(
            encounter_status=EncounterStatus.DRAFT_READY.value,
            note_status=NoteStatus.DRAFT_READY.value,
        )
        client, _ = _make_client()
        async with client:
            resp = await client.post(f"/api/v1/notes/{ids['note_id']}/approve")
        app.dependency_overrides.clear()
        assert resp.status_code == 404

    async def test_note_status_polling_wrong_clinic_returns_404(self):
        """E.4: GET /encounters/{id}/note-status for encounter in another clinic → 404."""
        ids = await _seed_two_clinics(with_note=False)
        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/encounters/{ids['encounter_id']}/note-status")
        app.dependency_overrides.clear()
        assert resp.status_code == 404
