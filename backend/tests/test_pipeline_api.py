"""Integration tests for pipeline API endpoints — job status, encounter jobs, retry."""

import secrets
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.session import get_db
from app.main import app
from app.models.audio_record import AudioRecord
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus, PipelineJobStatus, UserRole
from app.models.patient import Patient
from app.models.pipeline_job import PipelineJob
from app.models.user import User

from tests.conftest import _get_session_factory


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _seed_full_data() -> tuple[Clinic, User, Patient, Encounter, AudioRecord, ClinicalNote]:
    """Create clinic + doctor + patient + encounter(processing) + audio_record + clinical_note."""
    clinic_id = uuid4()
    doctor_id = uuid4()
    patient_id = uuid4()
    encounter_id = uuid4()
    audio_id = uuid4()
    note_id = uuid4()

    async with _get_session_factory()() as session:
        clinic = Clinic(
            id=clinic_id, name="Pipeline Clinic", address="Addr", phone="+70001110000"
        )
        session.add(clinic)
        await session.flush()

        doctor = User(
            id=doctor_id,
            clinic_id=clinic_id,
            role=UserRole.DOCTOR.value,
            full_name="Pipeline Doctor",
            specialty="therapy",
        )
        session.add(doctor)

        patient = Patient(
            id=patient_id,
            clinic_id=clinic_id,
            full_name="Pipeline Patient",
            phone=f"+7{secrets.token_hex(5)}",
        )
        session.add(patient)
        await session.flush()

        encounter = Encounter(
            id=encounter_id,
            clinic_id=clinic_id,
            patient_id=patient_id,
            doctor_id=doctor_id,
            status=EncounterStatus.PROCESSING.value,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.flush()

        audio_record = AudioRecord(
            id=audio_id,
            clinic_id=clinic_id,
            encounter_id=encounter_id,
            file_uri="s3://audio/test/fake.opus",
        )
        session.add(audio_record)

        note = ClinicalNote(
            id=note_id,
            clinic_id=clinic_id,
            encounter_id=encounter_id,
            status=NoteStatus.PENDING.value,
        )
        session.add(note)
        await session.commit()

    return clinic, doctor, patient, encounter, audio_record, note


async def _create_pipeline_job(
    clinic: Clinic,
    encounter: Encounter,
    audio_record: AudioRecord,
    note: ClinicalNote,
    status: str = PipelineJobStatus.QUEUED.value,
    error_message: str | None = None,
    error_step: str | None = None,
) -> PipelineJob:
    """Insert a pipeline job."""
    async with _get_session_factory()() as session:
        job = PipelineJob(
            id=uuid4(),
            clinic_id=clinic.id,
            encounter_id=encounter.id,
            audio_record_id=audio_record.id,
            clinical_note_id=note.id,
            status=status,
            error_message=error_message,
            error_step=error_step,
        )
        session.add(job)
        await session.commit()
    return job


def _make_client():
    """Build HTTPX AsyncClient with DB override."""

    async def _override_get_db():
        async with _get_session_factory()() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _override_get_db
    transport = ASGITransport(app=app)
    return AsyncClient(transport=transport, base_url="http://test")


# ── Test: GET /pipeline/{job_id} ─────────────────────────────────────────────


@pytest.mark.asyncio
class TestGetPipelineJob:

    async def test_get_job_success(self):
        clinic, doctor, patient, enc, audio, note = await _seed_full_data()
        job = await _create_pipeline_job(clinic, enc, audio, note)
        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/{job.id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == str(job.id)
        assert data["status"] == "queued"
        assert data["encounter_id"] == str(enc.id)
        assert data["audio_record_id"] == str(audio.id)

    async def test_get_job_not_found(self):
        await _seed_full_data()
        fake_id = uuid4()
        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/{fake_id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 404

    async def test_get_job_cross_tenant_returns_404(self):
        """Job from clinic A is not visible to doctor of clinic B."""
        clinic_a, doctor_a, patient_a, enc_a, audio_a, note_a = await _seed_full_data()
        job = await _create_pipeline_job(clinic_a, enc_a, audio_a, note_a)

        # Create clinic B with its own doctor
        clinic_b_id = uuid4()
        doctor_b_id = uuid4()
        async with _get_session_factory()() as session:
            clinic_b = Clinic(
                id=clinic_b_id, name="Other Clinic", address="Other", phone="+70009999999"
            )
            session.add(clinic_b)
            await session.flush()
            doctor_b = User(
                id=doctor_b_id,
                clinic_id=clinic_b_id,
                role=UserRole.DOCTOR.value,
                full_name="Other Doctor",
                specialty="surgery",
            )
            session.add(doctor_b)
            await session.commit()

        # Override get_current_user to return doctor_b
        from app.api.deps import get_current_user

        app.dependency_overrides[get_current_user] = lambda: doctor_b

        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/{job.id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 404


# ── Test: GET /pipeline/encounter/{encounter_id} ────────────────────────────


@pytest.mark.asyncio
class TestGetPipelineJobsByEncounter:

    async def test_list_jobs_for_encounter(self):
        clinic, doctor, patient, enc, audio, note = await _seed_full_data()
        job1 = await _create_pipeline_job(clinic, enc, audio, note, status="done")
        job2 = await _create_pipeline_job(clinic, enc, audio, note, status="error", error_step="asr")
        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/encounter/{enc.id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        job_ids = {d["id"] for d in data}
        assert str(job1.id) in job_ids
        assert str(job2.id) in job_ids

    async def test_list_jobs_empty(self):
        clinic, doctor, patient, enc, audio, note = await _seed_full_data()
        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/encounter/{enc.id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        assert resp.json() == []

    async def test_list_jobs_encounter_not_found(self):
        await _seed_full_data()
        fake_id = uuid4()
        async with _make_client() as client:
            resp = await client.get(f"/api/v1/pipeline/encounter/{fake_id}")
        app.dependency_overrides.clear()
        assert resp.status_code == 404


# ── Test: POST /pipeline/{job_id}/retry ──────────────────────────────────────


@pytest.mark.asyncio
class TestRetryPipelineJob:

    @patch("workers.tasks.pipeline.trigger_pipeline", return_value=None)
    async def test_retry_error_job_success(self, mock_trigger):
        clinic, doctor, patient, enc, audio, note = await _seed_full_data()
        job = await _create_pipeline_job(
            clinic, enc, audio, note,
            status=PipelineJobStatus.ERROR.value,
            error_message="ASR timeout",
            error_step="asr",
        )
        async with _make_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{job.id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "queued"
        assert data["error_message"] is None
        assert data["error_step"] is None
        assert data["retry_count"] == 1

    async def test_retry_non_error_returns_409(self):
        clinic, doctor, patient, enc, audio, note = await _seed_full_data()
        job = await _create_pipeline_job(clinic, enc, audio, note, status="done")
        async with _make_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{job.id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 409

    async def test_retry_not_found(self):
        await _seed_full_data()
        fake_id = uuid4()
        async with _make_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{fake_id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 404
