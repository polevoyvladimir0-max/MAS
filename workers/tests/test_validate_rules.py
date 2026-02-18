"""Tests for validate_rules — FDI coverage check + existing rules."""

import pytest

from workers.tasks.validate_rules import (
    _extract_fdi_from_draft,
    _extract_fdi_from_transcript,
    validate_clinical_rules,
)


# ── FDI extraction from transcript ──────────────────────────────────────────


class TestExtractFDIFromTranscript:
    def test_basic_fdi_extraction(self):
        text = "зубы 3.5, 3.7 отсутствуют. На зубах 1.7, 1.6 реставрации."
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == {35, 37, 17, 16}

    def test_all_quadrants(self):
        text = "зубы 1.1, 2.3, 3.8, 4.5 осмотрены"
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == {11, 23, 38, 45}

    def test_ignores_invalid_quadrant(self):
        text = "версия 5.3 программы"
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == set()

    def test_ignores_invalid_tooth(self):
        text = "зуб 3.9 не существует"
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == set()

    def test_empty_transcript(self):
        assert _extract_fdi_from_transcript("") == set()
        assert _extract_fdi_from_transcript(None) == set()

    def test_no_fdi_in_text(self):
        text = "Пациент обратился с жалобами на боль."
        assert _extract_fdi_from_transcript(text) == set()

    def test_duplicate_fdi_deduplicated(self):
        text = "зуб 3.6 пульпит. Лечение зуба 3.6 завершено."
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == {36}

    def test_real_transcript(self):
        """FDI extraction from the actual E2E transcript."""
        text = (
            "зубы 3.5, 3.7 отсутствуют удалены более года назад. "
            "На зубах 1.7, 1.6, 2.5, 2.7 определяются композитные реставрации, "
            "зубы 2.8, 3.8 признаки кариозного процесса. "
            "удаления зубов 2.8, 3.8 одной операцией вместе с дентальной "
            "имплантацией в позиции отсутствующих зубов 3.5, 3.7."
        )
        fdi = _extract_fdi_from_transcript(text)
        assert fdi == {35, 37, 17, 16, 25, 27, 28, 38}


# ── FDI extraction from draft ───────────────────────────────────────────────


class TestExtractFDIFromDraft:
    def test_basic_extraction(self):
        draft = {"teeth": [
            {"fdi_number": 17, "diagnosis": "реставрация"},
            {"fdi_number": 28, "diagnosis": "кариес"},
        ]}
        assert _extract_fdi_from_draft(draft) == {17, 28}

    def test_empty_draft(self):
        assert _extract_fdi_from_draft({}) == set()
        assert _extract_fdi_from_draft(None) == set()
        assert _extract_fdi_from_draft({"teeth": []}) == set()

    def test_teeth_without_fdi_skipped(self):
        draft = {"teeth": [
            {"fdi_number": 36, "diagnosis": "пульпит"},
            {"diagnosis": "кариес"},  # no fdi_number
        ]}
        assert _extract_fdi_from_draft(draft) == {36}


# ── FDI coverage gap detection ──────────────────────────────────────────────


class TestFDICoverage:
    def test_coverage_gap_detected(self):
        """If transcript mentions teeth not in draft, warning should appear."""
        transcript = "зубы 3.5, 3.7 отсутствуют. Зуб 2.8 кариес."
        draft = {"teeth": [{"fdi_number": 28, "diagnosis": "кариес"}]}

        warnings = validate_clinical_rules(draft, transcript_text=transcript)

        fdi_warnings = [w for w in warnings if w["rule"] == "fdi_coverage"]
        assert len(fdi_warnings) == 1
        assert "35" in fdi_warnings[0]["message"]
        assert "37" in fdi_warnings[0]["message"]

    def test_no_gap_when_all_covered(self):
        """No warning when all transcript FDI are in draft."""
        transcript = "зуб 2.8 кариес"
        draft = {"teeth": [{"fdi_number": 28, "diagnosis": "кариес"}]}

        warnings = validate_clinical_rules(draft, transcript_text=transcript)

        fdi_warnings = [w for w in warnings if w["rule"] == "fdi_coverage"]
        assert len(fdi_warnings) == 0

    def test_no_transcript_no_coverage_warning(self):
        """Without transcript, FDI coverage check is skipped."""
        draft = {"teeth": [{"fdi_number": 28}]}

        warnings = validate_clinical_rules(draft, transcript_text=None)
        fdi_warnings = [w for w in warnings if w["rule"] == "fdi_coverage"]
        assert len(fdi_warnings) == 0

    def test_empty_draft_with_transcript_fdi(self):
        """All transcript FDI missing from empty draft → one warning."""
        transcript = "зубы 3.5, 3.7 отсутствуют"
        draft = {"teeth": []}

        warnings = validate_clinical_rules(draft, transcript_text=transcript)
        fdi_warnings = [w for w in warnings if w["rule"] == "fdi_coverage"]
        assert len(fdi_warnings) == 1
        assert "35" in fdi_warnings[0]["message"]
        assert "37" in fdi_warnings[0]["message"]

    def test_real_e2e_gap(self):
        """Simulates the actual E2E result: teeth 35, 37 missing from draft."""
        transcript = (
            "зубы 3.5, 3.7 отсутствуют. На зубах 1.7, 1.6, 2.5, 2.7 реставрации. "
            "зубы 2.8, 3.8 кариозный процесс."
        )
        draft = {"teeth": [
            {"fdi_number": 17}, {"fdi_number": 16},
            {"fdi_number": 25}, {"fdi_number": 27},
            {"fdi_number": 28, "diagnosis": "кариозный процесс"},
            {"fdi_number": 38, "diagnosis": "кариозный процесс"},
        ]}

        warnings = validate_clinical_rules(draft, transcript_text=transcript)
        fdi_warnings = [w for w in warnings if w["rule"] == "fdi_coverage"]
        assert len(fdi_warnings) == 1
        assert "35" in fdi_warnings[0]["message"]
        assert "37" in fdi_warnings[0]["message"]


# ── Existing endo rules (regression) ────────────────────────────────────────


class TestEndoRules:
    def test_endo_without_pulpitis_diagnosis(self):
        draft = {"teeth": [{
            "fdi_number": 36,
            "diagnosis": "кариес",
            "endo_details": {"canals_found": 3, "irrigation_used": True},
            "materials": ["гуттаперча"],
        }]}
        warnings = validate_clinical_rules(draft)
        endo_warnings = [w for w in warnings if w["rule"] == "endo_requires_diagnosis"]
        assert len(endo_warnings) == 1

    def test_endo_with_pulpitis_no_warning(self):
        draft = {"teeth": [{
            "fdi_number": 36,
            "diagnosis": "острый пульпит",
            "endo_details": {"canals_found": 3, "irrigation_used": True},
            "materials": ["гуттаперча"],
        }]}
        warnings = validate_clinical_rules(draft)
        endo_warnings = [w for w in warnings if w["rule"] == "endo_requires_diagnosis"]
        assert len(endo_warnings) == 0

    def test_irrigation_without_material(self):
        draft = {"teeth": [{
            "fdi_number": 36,
            "diagnosis": "пульпит",
            "endo_details": {"canals_found": 3, "irrigation_used": True},
        }]}
        warnings = validate_clinical_rules(draft)
        irr_warnings = [w for w in warnings if w["rule"] == "irrigation_needs_material"]
        assert len(irr_warnings) == 1
