"""Test fixtures — async test DB, test client, demo data.

All async fixtures and tests share one event loop (session-scoped).
The test engine is created once and reused across all tests.
Fixture data is committed+closed before tests; truncated after.
"""

import secrets
from datetime import date
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.db.session import get_db
from app.models.base import Base
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus, UserRole
from app.models.patient import Patient
from app.models.user import User
from app.main import app

_ALL_TABLES = "pipeline_jobs, clinical_notes, audio_records, encounters, patients, users, clinics"

# These will be set once in the session-scoped fixture
_test_engine = None
_TestSessionLocal = None


def _get_engine():
    global _test_engine
    if _test_engine is None:
        _test_engine = create_async_engine(
            settings.DATABASE_URL, echo=False, pool_size=5, max_overflow=10
        )
    return _test_engine


def _get_session_factory():
    global _TestSessionLocal
    if _TestSessionLocal is None:
        _TestSessionLocal = async_sessionmaker(
            _get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _TestSessionLocal


@pytest.fixture(scope="session")
def event_loop_policy():
    """Use the default event loop policy."""
    import asyncio
    return asyncio.DefaultEventLoopPolicy()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def _setup_database():
    """Create all tables once, drop after all tests."""
    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def _truncate_after_test(_setup_database):
    """Truncate all tables AFTER each test for isolation."""
    yield
    engine = _get_engine()
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {_ALL_TABLES} CASCADE"))


@pytest_asyncio.fixture(loop_scope="session")
async def demo_clinic() -> Clinic:
    async with _get_session_factory()() as session:
        clinic = Clinic(
            id=uuid4(), name="Test Clinic", address="Test addr", phone="+70001112233"
        )
        session.add(clinic)
        await session.commit()
    return clinic


@pytest_asyncio.fixture(loop_scope="session")
async def demo_doctor(demo_clinic: Clinic) -> User:
    async with _get_session_factory()() as session:
        user = User(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            role=UserRole.DOCTOR.value,
            full_name="Test Doctor",
            specialty="therapy",
        )
        session.add(user)
        await session.commit()
    return user


@pytest_asyncio.fixture(loop_scope="session")
async def demo_patient(demo_clinic: Clinic) -> Patient:
    async with _get_session_factory()() as session:
        patient = Patient(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            full_name="Test Patient",
            phone=f"+7{secrets.token_hex(5)}",
            birth_date=date(1990, 1, 1),
        )
        session.add(patient)
        await session.commit()
    return patient


@pytest_asyncio.fixture(loop_scope="session")
async def demo_encounter(
    demo_clinic: Clinic,
    demo_doctor: User,
    demo_patient: Patient,
) -> Encounter:
    async with _get_session_factory()() as session:
        encounter = Encounter(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            patient_id=demo_patient.id,
            doctor_id=demo_doctor.id,
            status=EncounterStatus.SCHEDULED.value,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.commit()
    return encounter


@pytest_asyncio.fixture(loop_scope="session")
async def demo_encounter_draft_ready(
    demo_clinic: Clinic,
    demo_doctor: User,
    demo_patient: Patient,
) -> Encounter:
    async with _get_session_factory()() as session:
        encounter = Encounter(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            patient_id=demo_patient.id,
            doctor_id=demo_doctor.id,
            status=EncounterStatus.DRAFT_READY.value,
            qr_token=secrets.token_urlsafe(16)[:24],
        )
        session.add(encounter)
        await session.commit()
    return encounter


@pytest_asyncio.fixture(loop_scope="session")
async def demo_note_draft_ready(
    demo_clinic: Clinic,
    demo_encounter_draft_ready: Encounter,
) -> ClinicalNote:
    async with _get_session_factory()() as session:
        note = ClinicalNote(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            encounter_id=demo_encounter_draft_ready.id,
            transcript_text="Test transcript",
            draft_json={
                "chief_complaint": "Toothache 36",
                "teeth": [{"fdi_number": 36, "diagnosis": "Pulpitis"}],
            },
            status=NoteStatus.DRAFT_READY.value,
        )
        session.add(note)
        await session.commit()
    return note


@pytest_asyncio.fixture(loop_scope="session")
async def demo_note_no_draft(
    demo_clinic: Clinic,
    demo_encounter_draft_ready: Encounter,
) -> ClinicalNote:
    async with _get_session_factory()() as session:
        note = ClinicalNote(
            id=uuid4(),
            clinic_id=demo_clinic.id,
            encounter_id=demo_encounter_draft_ready.id,
            transcript_text="Test transcript",
            draft_json=None,
            status=NoteStatus.DRAFT_READY.value,
        )
        session.add(note)
        await session.commit()
    return note


@pytest_asyncio.fixture(loop_scope="session")
async def demo_clinic_b() -> Clinic:
    """Second clinic for cross-tenant isolation tests."""
    async with _get_session_factory()() as session:
        clinic = Clinic(
            id=uuid4(), name="Other Clinic", address="Other addr", phone="+70009998877"
        )
        session.add(clinic)
        await session.commit()
    return clinic


@pytest_asyncio.fixture(loop_scope="session")
async def demo_doctor_b(demo_clinic_b: Clinic) -> User:
    """Doctor belonging to clinic B — for cross-tenant tests."""
    async with _get_session_factory()() as session:
        user = User(
            id=uuid4(),
            clinic_id=demo_clinic_b.id,
            role=UserRole.DOCTOR.value,
            full_name="Doctor B",
            specialty="surgery",
        )
        session.add(user)
        await session.commit()
    return user


@pytest_asyncio.fixture(loop_scope="session")
async def client():
    """HTTPX async test client with get_db overridden."""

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
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()
