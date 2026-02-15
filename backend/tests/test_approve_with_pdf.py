"""Tests for approve flow with PDF generation + note polling endpoint."""

import secrets
import os
import sys
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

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

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


# ── Helpers ───────────────────────────────────────────────────────────────


async def _seed_full(
    encounter_status: str = EncounterStatus.DRAFT_READY.value,
    note_status: str = NoteStatus.DRAFT_READY.value,
    draft_json: dict | None = None,
) -> tuple:
    """Seed clinic + doctor + patient + encounter + note with given statuses."""
    clinic_id = uuid4()
    doctor_id = uuid4()
    patient_id = uuid4()
    encounter_id = uuid4()
    note_id = uuid4()

    if draft_json is None:
        draft_json = {
            "chief_complaint": "Test complaint",
            "teeth": [{"fdi_number": 36, "diagnosis": "Pulpitis"}],
        }

    async with _get_session_factory()() as session:
        clinic = Clinic(id=clinic_id, name="PDF Clinic", address="Test Addr", phone="+70001112233")
        session.add(clinic)
        await session.flush()

        doctor = User(
            id=doctor_id, clinic_id=clinic_id,
            role=UserRole.DOCTOR.value, full_name="PDF Doctor", specialty="therapy",
        )
        session.add(doctor)

        patient = Patient(
            id=patient_id, clinic_id=clinic_id,
            full_name="PDF Patient", phone=f"+7{secrets.token_hex(5)}",
        )
        session.add(patient)
        await session.flush()

        encounter = Encounter(
            id=encounter_id, clinic_id=clinic_id,
            patient_id=patient_id, doctor_id=doctor_id,
            status=encounter_status,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.flush()

        note = ClinicalNote(
            id=note_id, clinic_id=clinic_id,
            encounter_id=encounter_id, status=note_status,
            draft_json=draft_json,
        )
        session.add(note)
        await session.commit()

    return clinic_id, doctor_id, patient_id, encounter_id, note_id


def _make_client():
    """Build HTTPX client with mock storage."""
    mock_storage = AsyncMock()
    mock_storage.upload_file.return_value = "s3://audio/pdfs/test/note.pdf"
    mock_storage.download_file.return_value = b"%PDF-1.4 fake pdf content"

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


# ── Approve Tests ─────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestApproveWithPDF:

    async def test_approve_note_sets_approved_status(self):
        """Approve note → note.status == 'approved'."""
        _, _, _, encounter_id, note_id = await _seed_full()
        client, _ = _make_client()

        # Mock WeasyPrint to avoid system deps
        with patch("app.services.pdf_generator.PDFGenerator.generate_pdf", return_value=b"%PDF-fake"):
            async with client:
                resp = await client.post(f"/api/v1/notes/{note_id}/approve")
            app.dependency_overrides.clear()
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "approved"
            assert data["signed_by"] is not None
            assert data["approved_at"] is not None

    async def test_approve_generates_pdf_uri(self):
        """Approve note → pdf_uri is set."""
        _, _, _, encounter_id, note_id = await _seed_full()
        client, _ = _make_client()

        with patch("app.services.pdf_generator.PDFGenerator.generate_pdf", return_value=b"%PDF-fake"):
            async with client:
                resp = await client.post(f"/api/v1/notes/{note_id}/approve")
            app.dependency_overrides.clear()
            data = resp.json()
            assert data["pdf_uri"] is not None
            assert "s3://" in data["pdf_uri"]

    async def test_approve_generates_final_html(self):
        """Approve note → final_html contains patient data."""
        _, _, _, encounter_id, note_id = await _seed_full()
        client, _ = _make_client()

        with patch("app.services.pdf_generator.PDFGenerator.generate_pdf", return_value=b"%PDF-fake"):
            async with client:
                resp = await client.post(f"/api/v1/notes/{note_id}/approve")
            app.dependency_overrides.clear()
            data = resp.json()
            assert data["final_html"] is not None
            assert "PDF Patient" in data["final_html"]

    async def test_approve_pdf_failure_doesnt_block(self):
        """If PDF generation fails, note is still approved."""
        _, _, _, encounter_id, note_id = await _seed_full()
        client, _ = _make_client()

        with patch("app.services.pdf_generator.PDFGenerator.generate_pdf", side_effect=Exception("WeasyPrint failed")):
            async with client:
                resp = await client.post(f"/api/v1/notes/{note_id}/approve")
            app.dependency_overrides.clear()
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "approved"
            # PDF URI should be None because generation failed
            assert data["pdf_uri"] is None


# ── PDF Download Tests ────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPDFDownload:

    async def test_download_pdf_success(self):
        """GET /notes/{id}/pdf returns PDF content."""
        _, _, _, encounter_id, note_id = await _seed_full(
            note_status=NoteStatus.APPROVED.value,
            encounter_status=EncounterStatus.APPROVED.value,
        )

        # Set pdf_uri on the note
        async with _get_session_factory()() as session:
            note = await session.get(ClinicalNote, note_id)
            note.status = NoteStatus.APPROVED.value
            note.pdf_uri = "s3://audio/pdfs/test/note.pdf"
            await session.commit()

        client, mock_storage = _make_client()
        # Patch get_minio_storage which is called directly in download_pdf
        with patch("app.api.v1.endpoints.notes.get_minio_storage", return_value=mock_storage):
            async with client:
                resp = await client.get(f"/api/v1/notes/{note_id}/pdf")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "application/pdf"
        assert b"%PDF" in resp.content

    async def test_download_pdf_not_generated_returns_404(self):
        """GET /notes/{id}/pdf for note without pdf_uri → 404."""
        _, _, _, encounter_id, note_id = await _seed_full(
            note_status=NoteStatus.APPROVED.value,
            encounter_status=EncounterStatus.APPROVED.value,
        )

        # Ensure no pdf_uri
        async with _get_session_factory()() as session:
            note = await session.get(ClinicalNote, note_id)
            note.status = NoteStatus.APPROVED.value
            note.pdf_uri = None
            await session.commit()

        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/notes/{note_id}/pdf")
        app.dependency_overrides.clear()
        assert resp.status_code == 404
        assert "PDF not generated" in resp.json()["detail"]


# ── Note Polling Tests ────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestNotePolling:

    async def test_note_status_returns_encounter_and_note(self):
        """GET /encounters/{id}/note-status returns encounter + note data."""
        _, _, _, encounter_id, note_id = await _seed_full()
        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/encounters/{encounter_id}/note-status")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert data["encounter_id"] == str(encounter_id)
        assert data["encounter_status"] == "draft_ready"
        assert data["note"] is not None
        assert data["note"]["status"] == "draft_ready"

    async def test_note_status_without_note(self):
        """GET /encounters/{id}/note-status when no note exists."""
        clinic_id = uuid4()
        doctor_id = uuid4()
        encounter_id = uuid4()

        async with _get_session_factory()() as session:
            clinic = Clinic(id=clinic_id, name="Poll Clinic", address="A", phone="+70001112244")
            session.add(clinic)
            await session.flush()
            doctor = User(
                id=doctor_id, clinic_id=clinic_id,
                role=UserRole.DOCTOR.value, full_name="Poll Doctor", specialty="therapy",
            )
            session.add(doctor)
            await session.flush()
            encounter = Encounter(
                id=encounter_id, clinic_id=clinic_id,
                doctor_id=doctor_id,
                status=EncounterStatus.SCHEDULED.value,
                qr_token=secrets.token_urlsafe(16)[:24],
            )
            session.add(encounter)
            await session.commit()

        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/encounters/{encounter_id}/note-status")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert data["note"] is None
        assert data["pipeline"] is None

    async def test_note_status_cross_tenant_returns_404(self):
        """GET /encounters/{id}/note-status for other clinic → 404."""
        # Auth stub returns first doctor. We create a doctor in clinic A,
        # but the encounter is in clinic B → tenant mismatch → 404.
        doctor_clinic_id = uuid4()
        other_clinic_id = uuid4()
        encounter_id = uuid4()

        async with _get_session_factory()() as session:
            # Clinic A — doctor's clinic (auth stub will find this doctor)
            clinic_a = Clinic(id=doctor_clinic_id, name="Doctor Clinic", address="A", phone="+70001112255")
            session.add(clinic_a)
            await session.flush()
            doctor = User(
                id=uuid4(), clinic_id=doctor_clinic_id,
                role=UserRole.DOCTOR.value, full_name="Tenant Doctor", specialty="therapy",
            )
            session.add(doctor)

            # Clinic B — encounter's clinic (different from doctor's)
            clinic_b = Clinic(id=other_clinic_id, name="Other Clinic", address="X", phone="+70009998800")
            session.add(clinic_b)
            await session.flush()
            encounter = Encounter(
                id=encounter_id, clinic_id=other_clinic_id,
                status=EncounterStatus.SCHEDULED.value,
                qr_token=secrets.token_urlsafe(16)[:24],
            )
            session.add(encounter)
            await session.commit()

        client, _ = _make_client()
        async with client:
            resp = await client.get(f"/api/v1/encounters/{encounter_id}/note-status")
        app.dependency_overrides.clear()
        assert resp.status_code == 404
