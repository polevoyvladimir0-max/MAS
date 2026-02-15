"""Seed script — loads demo data for local development.

Usage:
    python -m app.db.seed

Creates:
    - 1 Clinic
    - 2 Users (doctor + admin)
    - 3 Patients
    - 2 Encounters (scheduled + draft_ready)
    - 1 ClinicalNote with draft_json conforming to endo_therapy_schema
"""

import asyncio
import logging
import secrets
from datetime import date
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import async_session_factory
from app.models.clinic import Clinic
from app.models.clinical_note import ClinicalNote
from app.models.encounter import Encounter
from app.models.enums import EncounterStatus, NoteStatus, UserRole
from app.models.patient import Patient
from app.models.user import User

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


# Stable UUIDs for demo data — makes testing deterministic
CLINIC_ID = uuid4()
DOCTOR_ID = uuid4()
ADMIN_ID = uuid4()
PATIENT_1_ID = uuid4()
PATIENT_2_ID = uuid4()
PATIENT_3_ID = uuid4()
ENCOUNTER_1_ID = uuid4()
ENCOUNTER_2_ID = uuid4()
NOTE_1_ID = uuid4()

DEMO_DRAFT_JSON = {
    "chief_complaint": "Острая боль в зубе 36 при накусывании",
    "teeth": [
        {
            "fdi_number": 36,
            "surfaces_involved": ["O", "M"],
            "diagnosis": "Хронический пульпит",
            "endo_details": {
                "canals_found": 3,
                "irrigation_used": True,
            },
            "materials": ["гуттаперча", "AH Plus"],
        }
    ],
}


async def seed(session: AsyncSession) -> None:
    # Check if seed already exists
    result = await session.execute(select(Clinic).where(Clinic.id == CLINIC_ID))
    if result.scalar_one_or_none() is not None:
        logger.info("Seed data already exists. Skipping.")
        return

    # 1. Clinic
    clinic = Clinic(
        id=CLINIC_ID,
        name="Демо Стоматология",
        address="г. Москва, ул. Примерная, д. 42",
        phone="+7 (495) 123-45-67",
    )
    session.add(clinic)

    # 2. Users
    doctor = User(
        id=DOCTOR_ID,
        clinic_id=CLINIC_ID,
        role=UserRole.DOCTOR.value,
        full_name="Иванов Пётр Сергеевич",
        specialty="therapy",
    )
    admin = User(
        id=ADMIN_ID,
        clinic_id=CLINIC_ID,
        role=UserRole.ADMIN.value,
        full_name="Смирнова Анна Викторовна",
        specialty=None,
    )
    session.add_all([doctor, admin])

    # 3. Patients
    patient_1 = Patient(
        id=PATIENT_1_ID,
        clinic_id=CLINIC_ID,
        full_name="Козлов Алексей Дмитриевич",
        phone="+7 (916) 111-22-33",
        birth_date=date(1985, 3, 15),
    )
    patient_2 = Patient(
        id=PATIENT_2_ID,
        clinic_id=CLINIC_ID,
        full_name="Петрова Мария Ивановна",
        phone="+7 (926) 444-55-66",
        birth_date=date(1992, 7, 22),
    )
    patient_3 = Patient(
        id=PATIENT_3_ID,
        clinic_id=CLINIC_ID,
        full_name="Сидоров Дмитрий Олегович",
        phone="+7 (903) 777-88-99",
        birth_date=date(1978, 11, 8),
    )
    session.add_all([patient_1, patient_2, patient_3])

    # 4. Encounters
    encounter_1 = Encounter(
        id=ENCOUNTER_1_ID,
        clinic_id=CLINIC_ID,
        patient_id=PATIENT_1_ID,
        doctor_id=DOCTOR_ID,
        status=EncounterStatus.SCHEDULED.value,
        qr_token=secrets.token_urlsafe(16)[:24],
    )
    encounter_2 = Encounter(
        id=ENCOUNTER_2_ID,
        clinic_id=CLINIC_ID,
        patient_id=PATIENT_2_ID,
        doctor_id=DOCTOR_ID,
        status=EncounterStatus.DRAFT_READY.value,
        qr_token=secrets.token_urlsafe(16)[:24],
    )
    session.add_all([encounter_1, encounter_2])

    # 5. ClinicalNote for encounter_2 (draft_ready)
    note = ClinicalNote(
        id=NOTE_1_ID,
        clinic_id=CLINIC_ID,
        encounter_id=ENCOUNTER_2_ID,
        transcript_text=(
            "Пациентка обратилась с жалобами на острую боль в зубе 36 при накусывании. "
            "При осмотре обнаружена глубокая кариозная полость на окклюзионно-медиальной поверхности. "
            "Диагноз: хронический пульпит. Проведена эндодонтическая обработка — обнаружено 3 канала. "
            "Ирригация выполнена. Обтурация гуттаперчей с AH Plus."
        ),
        draft_json=DEMO_DRAFT_JSON,
        status=NoteStatus.DRAFT_READY.value,
    )
    session.add(note)

    await session.commit()
    logger.info("Seed data loaded successfully.")
    logger.info("  Clinic:    %s", CLINIC_ID)
    logger.info("  Doctor:    %s (%s)", DOCTOR_ID, doctor.full_name)
    logger.info("  Admin:     %s (%s)", ADMIN_ID, admin.full_name)
    logger.info("  Patients:  %s, %s, %s", PATIENT_1_ID, PATIENT_2_ID, PATIENT_3_ID)
    logger.info("  Encounters: %s (scheduled), %s (draft_ready)", ENCOUNTER_1_ID, ENCOUNTER_2_ID)
    logger.info("  Note:      %s (draft_ready with draft_json)", NOTE_1_ID)


async def main() -> None:
    async with async_session_factory() as session:
        await seed(session)


if __name__ == "__main__":
    asyncio.run(main())
