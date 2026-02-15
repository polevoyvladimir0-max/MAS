"""Unit tests for Pydantic schemas — validation logic, FDI numbers."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.clinical_note import DraftJsonSchema, NoteDraftUpdate, ToothSchema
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
