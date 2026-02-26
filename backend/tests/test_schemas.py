"""Unit tests for Pydantic schemas — validation logic, FDI numbers."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.clinical_note import (
    DentalClinicalNote,
    DraftJsonSchema,
    NoteDraftUpdate,
    ToothSchema,
)
from app.schemas.encounter import EncounterCreate


# ── EncounterCreate ─────────────────────────────────────────────────────────

class TestEncounterCreate:
    def test_valid_encounter_with_patient(self):
        data = EncounterCreate(patient_id=uuid4(), doctor_id=uuid4())
        assert data.patient_id is not None
        assert data.doctor_id is not None

    def test_valid_encounter_without_patient(self):
        """patient_id is optional — encounter can be created before patient assignment."""
        data = EncounterCreate(doctor_id=uuid4())
        assert data.patient_id is None
        assert data.doctor_id is not None

    def test_missing_doctor_id(self):
        with pytest.raises(ValidationError) as exc_info:
            EncounterCreate(patient_id=uuid4())  # type: ignore[call-arg]
        assert "doctor_id" in str(exc_info.value)


# ── ToothSchema — FDI validation ──────────────────────────────────────────

class TestToothSchema:
    @pytest.mark.parametrize("fdi", [11, 18, 21, 28, 31, 38, 41, 48, 36, 14, 27, 45])
    def test_valid_fdi_numbers(self, fdi: int):
        tooth = ToothSchema(fdi_number=fdi)
        assert tooth.fdi_number == fdi

    @pytest.mark.parametrize("fdi", [0, 1, 10, 19, 20, 29, 30, 39, 40, 49, 50, 99])
    def test_invalid_fdi_numbers(self, fdi: int):
        with pytest.raises(ValidationError) as exc_info:
            ToothSchema(fdi_number=fdi)
        assert "FDI" in str(exc_info.value) or "fdi_number" in str(exc_info.value)

    def test_valid_surfaces(self):
        tooth = ToothSchema(fdi_number=36, surfaces_involved=["O", "M", "D"])
        assert tooth.surfaces_involved == ["O", "M", "D"]

    def test_invalid_surface(self):
        with pytest.raises(ValidationError) as exc_info:
            ToothSchema(fdi_number=36, surfaces_involved=["O", "X"])
        assert "surface" in str(exc_info.value).lower() or "X" in str(exc_info.value)


# ── DraftJsonSchema ────────────────────────────────────────────────────────

class TestDraftJsonSchema:
    def test_valid_draft(self):
        draft = DraftJsonSchema(
            chief_complaint="Боль в зубе",
            teeth=[
                {"fdi_number": 36, "diagnosis": "Пульпит", "surfaces_involved": ["O"]},
                {"fdi_number": 46, "diagnosis": "Кариес"},
            ],
        )
        assert len(draft.teeth) == 2

    def test_empty_draft(self):
        draft = DraftJsonSchema()
        assert draft.chief_complaint is None
        assert draft.teeth == []

    def test_invalid_fdi_in_teeth(self):
        with pytest.raises(ValidationError):
            DraftJsonSchema(teeth=[{"fdi_number": 99}])


# ── NoteDraftUpdate — nested validation ────────────────────────────────────

class TestNoteDraftUpdate:
    def test_valid_update(self):
        payload = NoteDraftUpdate(
            draft_json={
                "chief_complaint": "Test",
                "teeth": [{"fdi_number": 11}],
            }
        )
        assert payload.draft_json.chief_complaint == "Test"

    def test_invalid_fdi_in_update(self):
        with pytest.raises(ValidationError):
            NoteDraftUpdate(
                draft_json={
                    "chief_complaint": "Test",
                    "teeth": [{"fdi_number": 99}],
                }
            )

    def test_empty_draft_json_accepted(self):
        """Empty dict with no teeth should pass (no violations)."""
        payload = NoteDraftUpdate(draft_json={})
        assert payload.draft_json.chief_complaint is None
        assert payload.draft_json.teeth == []


# ── DentalClinicalNote — extended schema ──────────────────────────────────


class TestDentalClinicalNote:
    """Тесты расширенной схемы амбулаторной карты."""

    def test_full_card_consultation(self):
        """Полная карта: консультация с планом лечения (наш реальный транскрипт)."""
        data = {
            "complaints": "частичное отсутствие зубов",
            "general_condition": "удовлетворительное",
            "life_anamnesis": "без особенностей",
            "allergy_anamnesis": "аллергологический анамнез отрицает",
            "disease_anamnesis": "зубы нижней челюсти слева удалены более года назад",
            "status_localis": {
                "mucosa": "без патологических изменений",
                "periodontal_status": "зубные отложения, воспаление маргинальной слизистой",
            },
            "teeth": [
                {"fdi_number": 35, "status": "missing", "diagnosis": "отсутствует (удалён)"},
                {"fdi_number": 37, "status": "missing", "diagnosis": "отсутствует (удалён)"},
                {"fdi_number": 17, "status": "present", "existing_restorations": "композитная реставрация"},
                {"fdi_number": 16, "status": "present", "existing_restorations": "композитная реставрация"},
                {"fdi_number": 25, "status": "present", "existing_restorations": "композитная реставрация"},
                {"fdi_number": 27, "status": "present", "existing_restorations": "композитная реставрация"},
                {"fdi_number": 28, "status": "present", "diagnosis": "кариозный процесс"},
                {"fdi_number": 38, "status": "present", "diagnosis": "кариозный процесс"},
            ],
            "diagnosis_summary": "К00.01 частичная адентия нижней челюсти слева",
            "treatment_plan": [
                {"step": 1, "description": "Профессиональная гигиена", "category": "hygiene"},
                {"step": 2, "description": "Санация кариозных процессов", "teeth_involved": [28, 38], "category": "therapy"},
                {"step": 3, "description": "Удаление 28, 38", "teeth_involved": [28, 38], "category": "surgery"},
                {"step": 4, "description": "Имплантация 35, 37", "teeth_involved": [35, 37], "category": "implantation"},
            ],
            "recommendations": None,
            "prescriptions": None,
            "next_visit": None,
        }
        note = DentalClinicalNote(**data)
        assert note.complaints == "частичное отсутствие зубов"
        assert len(note.teeth) == 8
        assert len(note.treatment_plan) == 4
        assert note.prescriptions is None

    def test_full_card_extraction(self):
        """Полная карта: удаление зуба с назначениями и рекомендациями."""
        data = {
            "complaints": "боль в зубе верхней челюсти слева",
            "general_condition": "удовлетворительное",
            "life_anamnesis": "без особенностей",
            "allergy_anamnesis": "аллергологический анамнез отрицает",
            "disease_anamnesis": "зуб начал болеть 3-4 дня назад, на момент приёма острая боль",
            "status_localis": {
                "mucosa": "слизистая вокруг 2.6 без особенностей",
            },
            "teeth": [{
                "fdi_number": 26,
                "status": "present",
                "condition": "разрушен на 2/3, размягчённые ткани, перкуссия резкоболезненна, неподвижен",
                "diagnosis": "К04.5 хронический периодонтит в стадии обострения",
                "mobility": 0,
                "treatment_performed": "сепарация круговой связки, удаление с разъединением корней, кюретаж лунки, гемостаз",
                "anesthesia": "инфильтрационная Ultracain D-S 1.7ml",
            }],
            "diagnosis_summary": "К04.5 хронический периодонтит 2.6 зуба в стадии обострения",
            "treatment_plan": [
                {"step": 1, "description": "Удаление зуба с отсроченной имплантацией и протезированием", "teeth_involved": [26], "category": "surgery"},
            ],
            "treatment_performed_summary": "Под инфильтрационной анестезией проведена сепарация круговой связки 2.6, зуб удалён с разъединением корней, кюретаж лунки, гемостаз",
            "recommendations": "4-5 дней без физических нагрузок, бань и бассейнов, 2 часа не есть",
            "prescriptions": [
                {"drug": "Найз", "dosage": "1 таблетка", "frequency": "при болях"},
            ],
            "next_visit": "через 7 дней",
        }
        note = DentalClinicalNote(**data)
        assert note.teeth[0].mobility == 0
        assert note.teeth[0].treatment_performed is not None
        assert note.prescriptions[0].drug == "Найз"
        assert note.next_visit == "через 7 дней"

    def test_full_card_endo(self):
        """Полная карта: эндодонтическое лечение (обратная совместимость с endo_details)."""
        data = {
            "complaints": "боль в зубе 3.6",
            "teeth": [{
                "fdi_number": 36,
                "status": "present",
                "diagnosis": "К04.01 острый пульпит",
                "endo_details": {
                    "canals_found": 3,
                    "working_lengths": [21.5, 22.0, 20.0],
                    "irrigation_solution": "гипохлорит натрия 3%",
                    "obturation_method": "латеральная конденсация",
                    "sealer": "AH Plus",
                    "temporary_restoration": "Coltosol",
                },
                "materials": ["гуттаперча", "AH Plus", "Coltosol"],
                "surfaces_involved": ["O"],
                "anesthesia": "мандибулярная Septanest 1:100000 1.7ml",
            }],
            "treatment_performed_summary": "Проведено эндодонтическое лечение 3.6 зуба",
        }
        note = DentalClinicalNote(**data)
        assert note.teeth[0].endo_details.canals_found == 3
        assert len(note.teeth[0].endo_details.working_lengths) == 3

    def test_minimal_empty(self):
        """Минимальная карта — только teeth=[]."""
        note = DentalClinicalNote(teeth=[])
        assert note.complaints is None
        assert note.treatment_plan is None
        assert note.prescriptions is None
        assert note.next_visit is None

    def test_backward_compat_chief_complaint(self):
        """Старый формат с chief_complaint."""
        data = {"chief_complaint": "боль", "teeth": [{"fdi_number": 36}]}
        note = DentalClinicalNote(**data)
        assert note.chief_complaint == "боль"

    def test_backward_compat_old_draft_json(self):
        """Старый draft_json из endo_therapy_schema парсится без ошибок."""
        data = {
            "chief_complaint": "боль",
            "teeth": [
                {"fdi_number": 36, "diagnosis": "пульпит", "endo_details": {"canals_found": 3}, "materials": ["гуттаперча"], "surfaces_involved": ["O"]},
            ],
        }
        note = DentalClinicalNote(**data)
        assert note.teeth[0].fdi_number == 36

    def test_fdi_range_low(self):
        """FDI < 11 — ошибка."""
        with pytest.raises(ValidationError):
            DentalClinicalNote(teeth=[{"fdi_number": 5}])

    def test_fdi_range_high(self):
        """FDI > 48 — ошибка."""
        with pytest.raises(ValidationError):
            DentalClinicalNote(teeth=[{"fdi_number": 99}])

    def test_mobility_range_valid(self):
        note = DentalClinicalNote(teeth=[{"fdi_number": 36, "mobility": 3}])
        assert note.teeth[0].mobility == 3

    def test_mobility_range_invalid(self):
        with pytest.raises(ValidationError):
            DentalClinicalNote(teeth=[{"fdi_number": 36, "mobility": 5}])

    def test_prescription_requires_drug(self):
        with pytest.raises(ValidationError):
            DentalClinicalNote(teeth=[], prescriptions=[{"dosage": "1 таблетка"}])

    def test_multiple_prescriptions(self):
        data = {
            "teeth": [],
            "prescriptions": [
                {"drug": "Найз", "dosage": "1т", "frequency": "при болях"},
                {"drug": "Амоксиклав", "dosage": "625мг", "frequency": "3 раза в день", "duration": "7 дней"},
            ],
        }
        note = DentalClinicalNote(**data)
        assert len(note.prescriptions) == 2
        assert note.prescriptions[1].duration == "7 дней"

    def test_treatment_plan_with_timeframe(self):
        """План лечения с временными рамками."""
        data = {
            "teeth": [],
            "treatment_plan": [
                {"step": 1, "description": "Профгигиена", "category": "hygiene", "timeframe": "в этот визит"},
                {"step": 2, "description": "Санация", "teeth_involved": [28], "category": "therapy", "timeframe": "через 7 дней"},
                {"step": 3, "description": "Имплантация", "teeth_involved": [35, 37], "category": "implantation", "timeframe": "после приживления имплантатов (3-6 мес)"},
            ],
        }
        note = DentalClinicalNote(**data)
        assert note.treatment_plan[0].timeframe == "в этот визит"
        assert note.treatment_plan[2].timeframe is not None

    def test_treatment_plan_timeframe_null(self):
        """Timeframe не указан — null по умолчанию."""
        data = {
            "teeth": [],
            "treatment_plan": [
                {"step": 1, "description": "Гигиена", "category": "hygiene"},
            ],
        }
        note = DentalClinicalNote(**data)
        assert note.treatment_plan[0].timeframe is None
