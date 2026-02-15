"""Edge case tests — B.1 duplicate upload, B.2 retry edge cases,
B.3 unknown provider, B.4 invalid LLM output, B.5 trigger_pipeline chain."""

import secrets
import os
import sys
from unittest.mock import AsyncMock, patch, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.storage import get_storage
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

# Add workers to path for provider/task imports
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _seed() -> tuple[Clinic, User, Patient, Encounter]:
    """Insert clinic + doctor + patient + processing encounter."""
    clinic_id = uuid4()
    doctor_id = uuid4()
    patient_id = uuid4()
    encounter_id = uuid4()

    async with _get_session_factory()() as session:
        clinic = Clinic(id=clinic_id, name="Edge Clinic", address="A", phone="+70001112200")
        session.add(clinic)
        await session.flush()

        doctor = User(
            id=doctor_id, clinic_id=clinic_id,
            role=UserRole.DOCTOR.value, full_name="Edge Doc", specialty="therapy",
        )
        session.add(doctor)

        patient = Patient(
            id=patient_id, clinic_id=clinic_id,
            full_name="Edge Patient", phone=f"+7{secrets.token_hex(5)}",
        )
        session.add(patient)
        await session.flush()

        encounter = Encounter(
            id=encounter_id, clinic_id=clinic_id,
            patient_id=patient_id, doctor_id=doctor_id,
            status=EncounterStatus.PROCESSING.value,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.commit()

    return clinic, doctor, patient, encounter


async def _seed_with_audio_note(
    status: str = EncounterStatus.PROCESSING.value,
) -> tuple[Clinic, User, Patient, Encounter, AudioRecord, ClinicalNote]:
    """Insert full chain: clinic → doctor → patient → encounter → audio → note."""
    clinic, doctor, patient, encounter = await _seed()

    async with _get_session_factory()() as session:
        # Update encounter status if needed
        enc = await session.get(Encounter, encounter.id)
        enc.status = status
        await session.flush()

        audio = AudioRecord(
            id=uuid4(), clinic_id=clinic.id,
            encounter_id=encounter.id, file_uri="s3://audio/test/edge.opus",
        )
        session.add(audio)

        note = ClinicalNote(
            id=uuid4(), clinic_id=clinic.id,
            encounter_id=encounter.id, status=NoteStatus.PENDING.value,
        )
        session.add(note)
        await session.commit()
        await session.refresh(audio)
        await session.refresh(note)

    return clinic, doctor, patient, encounter, audio, note


async def _create_pipeline_job(
    clinic: Clinic, encounter: Encounter,
    audio: AudioRecord, note: ClinicalNote,
    status: str = PipelineJobStatus.QUEUED.value,
    **kwargs,
) -> PipelineJob:
    async with _get_session_factory()() as session:
        job = PipelineJob(
            id=uuid4(), clinic_id=clinic.id,
            encounter_id=encounter.id, audio_record_id=audio.id,
            clinical_note_id=note.id, status=status, **kwargs,
        )
        session.add(job)
        await session.commit()
    return job


def _make_upload_client():
    """Build client with mock storage for upload tests."""
    mock_storage = AsyncMock()
    mock_storage.upload_file.return_value = "s3://audio/test/edge.opus"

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
    return AsyncClient(transport=transport, base_url="http://test")


def _make_api_client():
    """Build client for non-upload API tests."""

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


# ── B.1: Duplicate upload guard ──────────────────────────────────────────────


@pytest.mark.asyncio
class TestDuplicateUploadGuard:

    async def test_first_upload_succeeds(self):
        """First upload for encounter → 200."""
        clinic, doctor, patient, encounter = await _seed()
        async with _make_upload_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(encounter.id)},
                files={"file": ("test.opus", b"OggS\x00\x02" + b"\x00" * 50, "audio/opus")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        assert resp.json()["status"] == "uploaded"
        assert "pipeline_job_id" in resp.json()

    async def test_duplicate_upload_blocked(self):
        """Second upload while pipeline active → 409."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        # Create active pipeline job
        await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.ASR_RUNNING.value,
        )

        async with _make_upload_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(encounter.id)},
                files={"file": ("test.opus", b"OggS\x00\x02" + b"\x00" * 50, "audio/opus")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 409
        assert "Pipeline already active" in resp.json()["detail"]

    async def test_upload_allowed_after_error(self):
        """Upload allowed if previous pipeline is in error status."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.ERROR.value,
        )

        async with _make_upload_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(encounter.id)},
                files={"file": ("test.opus", b"OggS\x00\x02" + b"\x00" * 50, "audio/opus")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200

    async def test_upload_allowed_after_done(self):
        """Upload allowed if previous pipeline is done."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.DONE.value,
        )

        async with _make_upload_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(encounter.id)},
                files={"file": ("test.opus", b"OggS\x00\x02" + b"\x00" * 50, "audio/opus")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200


# ── B.2: Retry edge cases ────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestRetryEdgeCases:

    async def test_retry_done_job_returns_409(self):
        """Retry a completed job → 409 with specific message."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        job = await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.DONE.value,
        )
        async with _make_api_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{job.id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 409
        assert "already completed" in resp.json()["detail"]

    async def test_retry_queued_job_returns_409(self):
        """Retry a queued job → 409."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        job = await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.QUEUED.value,
        )
        async with _make_api_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{job.id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 409
        assert "Only 'error' jobs can be retried" in resp.json()["detail"]

    async def test_retry_running_job_returns_409(self):
        """Retry a running (vad_processing) job → 409."""
        clinic, doctor, patient, encounter, audio, note = await _seed_with_audio_note()
        job = await _create_pipeline_job(
            clinic, encounter, audio, note,
            status=PipelineJobStatus.VAD_PROCESSING.value,
        )
        async with _make_api_client() as client:
            resp = await client.post(f"/api/v1/pipeline/{job.id}/retry")
        app.dependency_overrides.clear()
        assert resp.status_code == 409


# ── B.3: Unknown provider → job error ────────────────────────────────────────


class TestUnknownProvider:

    def test_unknown_asr_provider_raises(self):
        """get_asr_provider with unknown name raises ValueError."""
        from workers.providers import get_asr_provider

        original = os.environ.get("ASR_PROVIDER")
        os.environ["ASR_PROVIDER"] = "nonexistent_xxx"
        try:
            with pytest.raises(ValueError, match="Unknown ASR provider"):
                get_asr_provider()
        finally:
            if original is not None:
                os.environ["ASR_PROVIDER"] = original
            else:
                os.environ.pop("ASR_PROVIDER", None)

    def test_unknown_llm_provider_raises(self):
        """get_llm_provider with unknown name raises ValueError."""
        from workers.providers import get_llm_provider

        original = os.environ.get("LLM_PROVIDER")
        os.environ["LLM_PROVIDER"] = "nonexistent_xxx"
        try:
            with pytest.raises(ValueError, match="Unknown LLM provider"):
                get_llm_provider()
        finally:
            if original is not None:
                os.environ["LLM_PROVIDER"] = original
            else:
                os.environ.pop("LLM_PROVIDER", None)


# ── B.4: Invalid LLM output stops chain (schema validation) ──────────────────


class TestInvalidLLMOutputValidation:

    def test_invalid_fdi_rejected_by_draft_schema(self):
        """DraftJsonSchema rejects invalid FDI numbers."""
        from app.schemas.clinical_note import DraftJsonSchema

        with pytest.raises(Exception):
            DraftJsonSchema.model_validate({
                "chief_complaint": "test",
                "teeth": [{"fdi_number": 99, "diagnosis": "test"}],
            })

    def test_missing_teeth_accepted_by_draft_schema(self):
        """DraftJsonSchema accepts data without teeth (empty list default)."""
        from app.schemas.clinical_note import DraftJsonSchema

        result = DraftJsonSchema.model_validate({"chief_complaint": "test"})
        assert result.teeth == []

    def test_completely_invalid_json_rejected(self):
        """DraftJsonSchema rejects data with wrong types."""
        from app.schemas.clinical_note import DraftJsonSchema

        # teeth should be list, not string
        with pytest.raises(Exception):
            DraftJsonSchema.model_validate({"teeth": "not a list"})


# ── B.5: trigger_pipeline sends Celery chain ─────────────────────────────────
# Idempotency is now enforced by backend API (B.1 duplicate guard + B.2 retry
# validation), NOT by trigger_pipeline() itself. Tests below verify that
# trigger_pipeline() simply builds and dispatches the 4-task chain.


class TestTriggerPipelineSendsChain:

    def test_trigger_pipeline_sends_chain(self):
        """trigger_pipeline() builds 4-task chain and calls apply_async."""
        from workers.tasks.pipeline import trigger_pipeline

        with patch("workers.tasks.pipeline.chain") as mock_chain:
            mock_workflow = MagicMock()
            mock_chain.return_value = mock_workflow

            trigger_pipeline("job-1", "audio-1", "note-1")

            mock_chain.assert_called_once()
            mock_workflow.apply_async.assert_called_once()

    def test_trigger_pipeline_chain_has_4_tasks(self):
        """Chain is built with exactly 4 task signatures."""
        from workers.tasks.pipeline import trigger_pipeline

        with patch("workers.tasks.pipeline.chain") as mock_chain:
            mock_chain.return_value = MagicMock()
            trigger_pipeline("job-1", "audio-1", "note-1")

            args = mock_chain.call_args[0]
            assert len(args) == 4, f"Expected 4 tasks in chain, got {len(args)}"
