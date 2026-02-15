"""Tests for PipelineJob model — state machine, constraints."""

import secrets
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.audio_record import AudioRecord
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import (
    EncounterStatus,
    NoteStatus,
    PipelineJobStatus,
    PipelineStep,
    UserRole,
)
from app.models.patient import Patient
from app.models.pipeline_job import PipelineJob
from app.models.user import User

from tests.conftest import _get_session_factory


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _seed() -> tuple[Clinic, User, Patient, Encounter, AudioRecord, ClinicalNote]:
    clinic_id = uuid4()
    doctor_id = uuid4()
    patient_id = uuid4()
    encounter_id = uuid4()
    audio_id = uuid4()
    note_id = uuid4()

    async with _get_session_factory()() as session:
        clinic = Clinic(id=clinic_id, name="PJ Clinic", address="A", phone="+70001110001")
        session.add(clinic)
        await session.flush()

        doctor = User(
            id=doctor_id,
            clinic_id=clinic_id,
            role=UserRole.DOCTOR.value,
            full_name="PJ Doctor",
            specialty="therapy",
        )
        session.add(doctor)

        patient = Patient(
            id=patient_id,
            clinic_id=clinic_id,
            full_name="PJ Patient",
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

        audio = AudioRecord(
            id=audio_id,
            clinic_id=clinic_id,
            encounter_id=encounter_id,
            file_uri="s3://audio/test.opus",
        )
        session.add(audio)

        note = ClinicalNote(
            id=note_id,
            clinic_id=clinic_id,
            encounter_id=encounter_id,
            status=NoteStatus.PENDING.value,
        )
        session.add(note)
        await session.commit()

    return clinic, doctor, patient, encounter, audio, note


# ── Tests ─────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestPipelineJobModel:

    async def test_create_job_defaults(self):
        """Job created with default queued status."""
        clinic, doctor, patient, enc, audio, note = await _seed()
        async with _get_session_factory()() as session:
            job = PipelineJob(
                clinic_id=clinic.id,
                encounter_id=enc.id,
                audio_record_id=audio.id,
                clinical_note_id=note.id,
            )
            session.add(job)
            await session.commit()
            await session.refresh(job)

            assert job.id is not None
            assert job.status == PipelineJobStatus.QUEUED.value
            assert job.current_step is None
            assert job.error_message is None
            assert job.error_step is None
            assert job.retry_count == 0
            assert job.vad_audio_uri is None
            assert job.transcript_uri is None
            assert job.extract_uri is None
            assert job.started_at is None
            assert job.completed_at is None
            assert job.created_at is not None
            assert job.updated_at is not None

    async def test_status_transitions(self):
        """Verify status can be updated through the full pipeline lifecycle."""
        clinic, doctor, patient, enc, audio, note = await _seed()
        async with _get_session_factory()() as session:
            job = PipelineJob(
                clinic_id=clinic.id,
                encounter_id=enc.id,
                audio_record_id=audio.id,
                clinical_note_id=note.id,
            )
            session.add(job)
            await session.commit()

            job_id = job.id

        # Walk through status transitions
        transitions = [
            PipelineJobStatus.VAD_PROCESSING.value,
            PipelineJobStatus.ASR_RUNNING.value,
            PipelineJobStatus.LLM_EXTRACTING.value,
            PipelineJobStatus.VALIDATING.value,
            PipelineJobStatus.DONE.value,
        ]
        for new_status in transitions:
            async with _get_session_factory()() as session:
                result = await session.execute(
                    select(PipelineJob).where(PipelineJob.id == job_id)
                )
                job = result.scalar_one()
                job.status = new_status
                await session.commit()

        # Verify final state
        async with _get_session_factory()() as session:
            result = await session.execute(
                select(PipelineJob).where(PipelineJob.id == job_id)
            )
            job = result.scalar_one()
            assert job.status == PipelineJobStatus.DONE.value

    async def test_error_state(self):
        """Job can transition to error state with details."""
        clinic, doctor, patient, enc, audio, note = await _seed()
        async with _get_session_factory()() as session:
            job = PipelineJob(
                clinic_id=clinic.id,
                encounter_id=enc.id,
                audio_record_id=audio.id,
                clinical_note_id=note.id,
                status=PipelineJobStatus.ASR_RUNNING.value,
                current_step=PipelineStep.ASR.value,
            )
            session.add(job)
            await session.commit()

            job.status = PipelineJobStatus.ERROR.value
            job.error_step = PipelineStep.ASR.value
            job.error_message = "ASR model timeout"
            await session.commit()
            await session.refresh(job)

            assert job.status == PipelineJobStatus.ERROR.value
            assert job.error_step == "asr"
            assert job.error_message == "ASR model timeout"

    async def test_artifact_uris(self):
        """Job stores S3 artifact URIs."""
        clinic, doctor, patient, enc, audio, note = await _seed()
        async with _get_session_factory()() as session:
            job = PipelineJob(
                clinic_id=clinic.id,
                encounter_id=enc.id,
                audio_record_id=audio.id,
                vad_audio_uri="s3://audio/vad/test.opus",
                transcript_uri="s3://audio/transcripts/test.json",
                extract_uri="s3://audio/extracts/test.json",
            )
            session.add(job)
            await session.commit()
            await session.refresh(job)

            assert job.vad_audio_uri == "s3://audio/vad/test.opus"
            assert job.transcript_uri == "s3://audio/transcripts/test.json"
            assert job.extract_uri == "s3://audio/extracts/test.json"

    async def test_clinical_note_id_nullable(self):
        """clinical_note_id can be null."""
        clinic, doctor, patient, enc, audio, note = await _seed()
        async with _get_session_factory()() as session:
            job = PipelineJob(
                clinic_id=clinic.id,
                encounter_id=enc.id,
                audio_record_id=audio.id,
                clinical_note_id=None,
            )
            session.add(job)
            await session.commit()
            await session.refresh(job)

            assert job.clinical_note_id is None

    async def test_enum_values(self):
        """Verify enum values match expected strings."""
        assert PipelineJobStatus.QUEUED.value == "queued"
        assert PipelineJobStatus.VAD_PROCESSING.value == "vad_processing"
        assert PipelineJobStatus.ASR_RUNNING.value == "asr_running"
        assert PipelineJobStatus.LLM_EXTRACTING.value == "llm_extracting"
        assert PipelineJobStatus.VALIDATING.value == "validating"
        assert PipelineJobStatus.DONE.value == "done"
        assert PipelineJobStatus.ERROR.value == "error"

        assert PipelineStep.VAD.value == "vad"
        assert PipelineStep.ASR.value == "asr"
        assert PipelineStep.LLM_EXTRACT.value == "llm_extract"
        assert PipelineStep.VALIDATE.value == "validate"
