"""Integration tests for encounter and note endpoints."""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.db.session import get_db
from app.main import app
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.user import User


# ── Encounter endpoints ────────────────────────────────────────────────────

@pytest.mark.asyncio
class TestEncounterEndpoints:

    async def test_create_encounter_returns_201(
        self,
        client: AsyncClient,
        demo_clinic: Clinic,
        demo_doctor: User,
        demo_patient,
    ):
        resp = await client.post(
            "/api/v1/encounters/",
            json={
                "patient_id": str(demo_patient.id),
                "doctor_id": str(demo_doctor.id),
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert "qr_token" in data
        assert data["status"] == "scheduled"
        assert len(data["qr_token"]) <= 24

    async def test_get_encounter_by_qr_token(
        self,
        client: AsyncClient,
        demo_encounter: Encounter,
    ):
        resp = await client.get(f"/api/v1/encounters/{demo_encounter.qr_token}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == str(demo_encounter.id)
        assert data["status"] == demo_encounter.status
        # EncounterRemoteResponse — no sensitive IDs (qr_token, doctor_id, clinic_id)
        assert "qr_token" not in data
        assert "doctor_id" not in data
        assert "clinic_id" not in data

    async def test_get_encounter_invalid_token_returns_404(
        self,
        client: AsyncClient,
    ):
        resp = await client.get("/api/v1/encounters/nonexistent_token_123")
        assert resp.status_code == 404

    async def test_list_encounters(
        self,
        client: AsyncClient,
        demo_encounter: Encounter,
    ):
        resp = await client.get("/api/v1/encounters/")
        assert resp.status_code == 200
        data = resp.json()
        assert "items" in data
        assert "total" in data
        assert data["total"] >= 1


# ── Note endpoints ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
class TestNoteEndpoints:

    async def test_get_note_by_encounter(
        self,
        client: AsyncClient,
        demo_note_draft_ready: ClinicalNote,
    ):
        resp = await client.get(
            f"/api/v1/notes/{demo_note_draft_ready.encounter_id}"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "draft_ready"
        assert data["draft_json"] is not None

    async def test_get_note_nonexistent_returns_404(
        self,
        client: AsyncClient,
        demo_doctor: User,  # needed so auth stub can find a doctor
    ):
        import uuid
        resp = await client.get(f"/api/v1/notes/{uuid.uuid4()}")
        assert resp.status_code == 404

    async def test_update_draft_json(
        self,
        client: AsyncClient,
        demo_note_draft_ready: ClinicalNote,
    ):
        new_draft = {
            "chief_complaint": "Обновлённая жалоба",
            "teeth": [
                {
                    "fdi_number": 46,
                    "surfaces_involved": ["O", "D"],
                    "diagnosis": "Кариес",
                    "materials": ["композит"],
                }
            ],
        }
        resp = await client.patch(
            f"/api/v1/notes/{demo_note_draft_ready.id}",
            json={"draft_json": new_draft},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["draft_json"]["chief_complaint"] == "Обновлённая жалоба"

    async def test_update_draft_invalid_fdi_returns_422(
        self,
        client: AsyncClient,
        demo_note_draft_ready: ClinicalNote,
    ):
        bad_draft = {
            "chief_complaint": "Test",
            "teeth": [{"fdi_number": 99}],
        }
        resp = await client.patch(
            f"/api/v1/notes/{demo_note_draft_ready.id}",
            json={"draft_json": bad_draft},
        )
        assert resp.status_code == 422

    async def test_approve_note_success(
        self,
        client: AsyncClient,
        demo_note_draft_ready: ClinicalNote,
    ):
        resp = await client.post(
            f"/api/v1/notes/{demo_note_draft_ready.id}/approve"
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "approved"
        assert data["approved_at"] is not None
        assert data["signed_by"] is not None

    async def test_approve_without_draft_json_returns_409(
        self,
        client: AsyncClient,
        demo_note_no_draft: ClinicalNote,
    ):
        resp = await client.post(
            f"/api/v1/notes/{demo_note_no_draft.id}/approve"
        )
        assert resp.status_code == 409
        assert "draft_json" in resp.json()["detail"]

    async def test_approve_already_approved_returns_409(
        self,
        client: AsyncClient,
        demo_note_draft_ready: ClinicalNote,
    ):
        # First approve
        resp1 = await client.post(
            f"/api/v1/notes/{demo_note_draft_ready.id}/approve"
        )
        assert resp1.status_code == 200

        # Second approve — should fail
        resp2 = await client.post(
            f"/api/v1/notes/{demo_note_draft_ready.id}/approve"
        )
        assert resp2.status_code == 409

    async def test_approve_wrong_clinic_returns_404(
        self,
        demo_note_draft_ready: ClinicalNote,
        demo_doctor_b: User,
    ):
        """Doctor from clinic B tries to approve note from clinic A → 404."""
        from tests.conftest import _get_session_factory

        # Build a client whose auth stub returns doctor_b (clinic B)
        async def _override_get_db_b():
            async with _get_session_factory()() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        async def _fake_get_current_user():
            return demo_doctor_b

        from app.api.deps import get_current_user
        app.dependency_overrides[get_db] = _override_get_db_b
        app.dependency_overrides[get_current_user] = _fake_get_current_user

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                f"/api/v1/notes/{demo_note_draft_ready.id}/approve"
            )
        app.dependency_overrides.clear()

        assert resp.status_code == 404
