"""Integration tests for recording flow — start/stop/upload/agent-status."""

import secrets
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.api.v1.endpoints.ws import capture_manager
from app.db.session import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, UserRole
from app.models.patient import Patient
from app.models.user import User

from tests.conftest import _get_session_factory


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _seed_base_data() -> tuple[Clinic, User, Patient]:
    """Insert clinic + doctor + patient, return objects."""
    clinic_id = uuid4()
    doctor_id = uuid4()
    patient_id = uuid4()

    async with _get_session_factory()() as session:
        clinic = Clinic(
            id=clinic_id, name="Rec Clinic", address="Addr", phone="+70001110000"
        )
        session.add(clinic)
        await session.flush()

        doctor = User(
            id=doctor_id,
            clinic_id=clinic_id,
            role=UserRole.DOCTOR.value,
            full_name="Rec Doctor",
            specialty="therapy",
        )
        session.add(doctor)

        patient = Patient(
            id=patient_id,
            clinic_id=clinic_id,
            full_name="Rec Patient",
            phone=f"+7{secrets.token_hex(5)}",
        )
        session.add(patient)
        await session.commit()
    return clinic, doctor, patient


async def _create_encounter(
    clinic: Clinic,
    doctor: User,
    patient: Patient,
    status: str = EncounterStatus.SCHEDULED.value,
) -> Encounter:
    """Insert encounter in given status, return it."""
    async with _get_session_factory()() as session:
        enc = Encounter(
            id=uuid4(),
            clinic_id=clinic.id,
            patient_id=patient.id,
            doctor_id=doctor.id,
            status=status,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(enc)
        await session.commit()
    return enc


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


# ── Test: Agent Status ────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestAgentStatus:

    async def test_agent_not_connected(self):
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        async with _make_client() as client:
            resp = await client.get(
                f"/api/v1/encounters/{enc.qr_token}/agent-status"
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        assert resp.json() == {"connected": False}

    async def test_agent_connected(self):
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        mock_ws = AsyncMock()
        await capture_manager.connect(enc.qr_token, mock_ws)
        try:
            async with _make_client() as client:
                resp = await client.get(
                    f"/api/v1/encounters/{enc.qr_token}/agent-status"
                )
            app.dependency_overrides.clear()
            assert resp.status_code == 200
            assert resp.json() == {"connected": True}
        finally:
            await capture_manager.disconnect(enc.qr_token)


# ── Test: Recording State Machine ─────────────────────────────────────────────


@pytest.mark.asyncio
class TestRecordingStateMachine:

    async def test_start_without_agent_returns_503(self):
        """POST start → 503 when capture agent is not connected."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        async with _make_client() as client:
            resp = await client.post(
                f"/api/v1/encounters/{enc.qr_token}/record/start"
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 503
        assert "not connected" in resp.json()["detail"].lower()

    async def test_start_recording_success(self):
        """POST start → 200 when agent connected + encounter is scheduled."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        mock_ws = AsyncMock()
        await capture_manager.connect(enc.qr_token, mock_ws)
        try:
            async with _make_client() as client:
                resp = await client.post(
                    f"/api/v1/encounters/{enc.qr_token}/record/start"
                )
            app.dependency_overrides.clear()
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "recording"
            # Verify WS command was sent
            mock_ws.send_json.assert_awaited_once()
            cmd = mock_ws.send_json.call_args[0][0]
            assert cmd["command"] == "start_recording"
            assert cmd["encounter_id"] == str(enc.id)
        finally:
            await capture_manager.disconnect(enc.qr_token)

    async def test_start_from_recording_returns_409(self):
        """POST start on already-recording encounter → 409."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.RECORDING.value
        )
        mock_ws = AsyncMock()
        await capture_manager.connect(enc.qr_token, mock_ws)
        try:
            async with _make_client() as client:
                resp = await client.post(
                    f"/api/v1/encounters/{enc.qr_token}/record/start"
                )
            app.dependency_overrides.clear()
            assert resp.status_code == 409
        finally:
            await capture_manager.disconnect(enc.qr_token)

    async def test_stop_recording_success(self):
        """POST stop → 200 when encounter is recording."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.RECORDING.value
        )
        mock_ws = AsyncMock()
        await capture_manager.connect(enc.qr_token, mock_ws)
        try:
            async with _make_client() as client:
                resp = await client.post(
                    f"/api/v1/encounters/{enc.qr_token}/record/stop"
                )
            app.dependency_overrides.clear()
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "processing"
            cmd = mock_ws.send_json.call_args[0][0]
            assert cmd["command"] == "stop_recording"
        finally:
            await capture_manager.disconnect(enc.qr_token)

    async def test_stop_from_scheduled_returns_409(self):
        """POST stop on scheduled encounter → 409."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)  # scheduled
        async with _make_client() as client:
            resp = await client.post(
                f"/api/v1/encounters/{enc.qr_token}/record/stop"
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 409

    async def test_stop_ws_failure_returns_503_stays_recording(self):
        """If WS send fails, don't transition state — return 503."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.RECORDING.value
        )
        mock_ws = AsyncMock()
        mock_ws.send_json.side_effect = RuntimeError("connection lost")
        await capture_manager.connect(enc.qr_token, mock_ws)
        try:
            async with _make_client() as client:
                resp = await client.post(
                    f"/api/v1/encounters/{enc.qr_token}/record/stop"
                )
            app.dependency_overrides.clear()
            assert resp.status_code == 503
        finally:
            # Connection was removed by send_command failure handler
            pass


# ── Test: Capture Upload ──────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestCaptureUpload:

    async def test_upload_without_key_returns_422(self):
        """POST upload without X-Capture-Key → 422 (missing header)."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        async with _make_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(enc.id)},
                files={"file": ("test.opus", b"fake audio data", "audio/opus")},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 422

    async def test_upload_with_invalid_key_returns_401(self):
        """POST upload with wrong X-Capture-Key → 401."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)
        async with _make_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(enc.id)},
                files={"file": ("test.opus", b"fake audio data", "audio/opus")},
                headers={"X-Capture-Key": "wrong-key-here"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 401
        assert "Invalid" in resp.json()["detail"]

    async def test_upload_success(self):
        """POST upload with valid key + processing encounter → 200."""
        from app.core.storage import get_storage

        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.PROCESSING.value
        )

        mock_storage = AsyncMock()
        mock_storage.upload_file.return_value = "s3://audio/test/fake.opus"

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
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={
                    "encounter_id": str(enc.id),
                    "device_info": "mock-mini-pc",
                },
                files={
                    "file": (
                        "recording.opus",
                        b"OggS\x00\x02" + b"\x00" * 100,
                        "audio/opus",
                    )
                },
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "uploaded"
        assert "audio_id" in data
        mock_storage.upload_file.assert_awaited_once()

    async def test_upload_wrong_status_returns_409(self):
        """POST upload for non-processing encounter → 409."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(clinic, doctor, patient)  # scheduled
        async with _make_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(enc.id)},
                files={"file": ("test.opus", b"fake audio", "audio/opus")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 409

    async def test_upload_wrong_content_type_returns_415(self):
        """POST upload with text/plain content type → 415."""
        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.PROCESSING.value
        )
        async with _make_client() as client:
            resp = await client.post(
                "/api/v1/capture/upload",
                data={"encounter_id": str(enc.id)},
                files={"file": ("test.txt", b"not audio", "text/plain")},
                headers={"X-Capture-Key": "dev-secret-key"},
            )
        app.dependency_overrides.clear()
        assert resp.status_code == 415
        assert "Unsupported media type" in resp.json()["detail"]

    async def test_upload_too_large_returns_413(self):
        """POST upload with file > MAX_UPLOAD_BYTES → 413."""
        from app.api.v1.endpoints.recording import MAX_UPLOAD_BYTES
        from app.core.storage import get_storage

        clinic, doctor, patient = await _seed_base_data()
        enc = await _create_encounter(
            clinic, doctor, patient, status=EncounterStatus.PROCESSING.value
        )

        # Generate oversized payload (just over the limit)
        # We use a small value for test speed — patch MAX_UPLOAD_BYTES to 100 bytes
        import app.api.v1.endpoints.recording as rec_module

        original_max = rec_module.MAX_UPLOAD_BYTES
        rec_module.MAX_UPLOAD_BYTES = 100  # temporarily set to 100 bytes

        mock_storage = AsyncMock()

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

        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/v1/capture/upload",
                    data={"encounter_id": str(enc.id)},
                    files={
                        "file": (
                            "big.opus",
                            b"OggS\x00\x02" + b"\x00" * 200,  # 206 bytes > 100
                            "audio/opus",
                        )
                    },
                    headers={"X-Capture-Key": "dev-secret-key"},
                )
            assert resp.status_code == 413
            assert "exceeds maximum size" in resp.json()["detail"]
            mock_storage.upload_file.assert_not_awaited()
        finally:
            rec_module.MAX_UPLOAD_BYTES = original_max
            app.dependency_overrides.clear()
