"""Tests for validate_rules — FDI coverage check + existing rules + v2 validators."""

import pytest

from workers.tasks.validate_rules import (
    _extract_fdi_from_draft,
    _extract_fdi_from_transcript,
    _validate_fdi_range,
    _validate_icd10_codes,
    _validate_prescriptions,
    _validate_tooth_status_consistency,
    _validate_treatment_plan_refs,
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

    def test_endo_canals_found_none_no_crash(self):
        """canals_found: null в JSON — не должно падать (regression: TypeError None > int)."""
        draft = {"teeth": [{
            "fdi_number": 26,
            "diagnosis": "периодонтит",
            "endo_details": {"canals_found": None, "irrigation_solution": "гипохлорит натрия"},
        }]}
        warnings = validate_clinical_rules(draft)
        # canals_found is None → treated as 0 → no endo_requires_diagnosis warning
        endo_warnings = [w for w in warnings if w["rule"] == "endo_requires_diagnosis"]
        assert len(endo_warnings) == 0

    def test_endo_details_non_dict_no_crash(self):
        """endo_details: true / string — LLM мусор, не должно падать."""
        for bad_endo in [True, "есть", 1, []]:
            draft = {"teeth": [{
                "fdi_number": 36,
                "diagnosis": "кариес",
                "endo_details": bad_endo,
            }]}
            warnings = validate_clinical_rules(draft)
            # Should not crash; no endo-related warnings since endo is not a dict
            endo_warnings = [w for w in warnings if w.get("rule", "").startswith("endo")]
            assert len(endo_warnings) == 0, f"Unexpected endo warning for endo_details={bad_endo}"

    def test_irrigation_without_material(self):
        draft = {"teeth": [{
            "fdi_number": 36,
            "diagnosis": "пульпит",
            "endo_details": {"canals_found": 3, "irrigation_used": True},
        }]}
        warnings = validate_clinical_rules(draft)
        irr_warnings = [w for w in warnings if w["rule"] == "irrigation_needs_material"]
        assert len(irr_warnings) == 1


# ── Tooth status consistency ───────────────────────────────────────────────


class TestToothStatusConsistency:
    def test_missing_with_endo_warns(self):
        draft = {"teeth": [{"fdi_number": 35, "status": "missing", "endo_details": {"canals_found": 3}}]}
        warnings = _validate_tooth_status_consistency(draft)
        assert any("status_conflict" in w for w in warnings)

    def test_present_with_endo_ok(self):
        draft = {"teeth": [{"fdi_number": 36, "status": "present", "endo_details": {"canals_found": 3}}]}
        assert len(_validate_tooth_status_consistency(draft)) == 0

    def test_no_status_no_warning(self):
        draft = {"teeth": [{"fdi_number": 36, "endo_details": {"canals_found": 3}}]}
        assert len(_validate_tooth_status_consistency(draft)) == 0

    def test_missing_with_treatment_performed_ok(self):
        """Удаление зуба: missing + treatment_performed допустимо."""
        draft = {"teeth": [{"fdi_number": 26, "status": "missing", "treatment_performed": "удаление"}]}
        warnings = _validate_tooth_status_consistency(draft)
        assert not any("status_conflict" in w for w in warnings)

    def test_implant_no_conflict(self):
        draft = {"teeth": [{"fdi_number": 35, "status": "implant", "existing_restorations": "коронка на имплантате"}]}
        assert len(_validate_tooth_status_consistency(draft)) == 0


# ── Treatment plan refs ────────────────────────────────────────────────────


class TestTreatmentPlanRefs:
    def test_unknown_tooth_warns(self):
        draft = {
            "teeth": [{"fdi_number": 28}],
            "treatment_plan": [{"description": "Удаление", "teeth_involved": [28, 99]}],
        }
        assert any("99" in w for w in _validate_treatment_plan_refs(draft))

    def test_all_teeth_known_ok(self):
        draft = {
            "teeth": [{"fdi_number": 28}, {"fdi_number": 38}],
            "treatment_plan": [{"description": "Удаление", "teeth_involved": [28, 38]}],
        }
        assert len(_validate_treatment_plan_refs(draft)) == 0

    def test_no_plan_ok(self):
        assert len(_validate_treatment_plan_refs({"teeth": []})) == 0

    def test_plan_step_no_teeth_ok(self):
        """Профгигиена — без привязки к зубам."""
        draft = {
            "teeth": [],
            "treatment_plan": [{"description": "Профгигиена", "teeth_involved": None}],
        }
        assert len(_validate_treatment_plan_refs(draft)) == 0


# ── FDI range validation v2 ───────────────────────────────────────────────


class TestFDIRangeV2:
    def test_all_valid(self):
        assert len(_validate_fdi_range({"teeth": [
            {"fdi_number": 11}, {"fdi_number": 18}, {"fdi_number": 21},
            {"fdi_number": 48}, {"fdi_number": 35},
        ]})) == 0

    def test_quadrant_5_invalid(self):
        assert any("quadrant" in w for w in _validate_fdi_range({"teeth": [{"fdi_number": 55}]}))

    def test_tooth_0_invalid(self):
        assert any("invalid" in w for w in _validate_fdi_range({"teeth": [{"fdi_number": 10}]}))

    def test_tooth_9_invalid(self):
        assert any("invalid" in w for w in _validate_fdi_range({"teeth": [{"fdi_number": 19}]}))

    def test_no_fdi_warns(self):
        assert any("no_fdi" in w for w in _validate_fdi_range({"teeth": [{"diagnosis": "кариес"}]}))


# ── Prescriptions validation ──────────────────────────────────────────────


class TestPrescriptionsValidation:
    def test_valid(self):
        assert len(_validate_prescriptions({"prescriptions": [{"drug": "Найз", "dosage": "1т"}]})) == 0

    def test_no_drug_warns(self):
        assert any("no_drug" in w for w in _validate_prescriptions({"prescriptions": [{"dosage": "1т"}]}))

    def test_none_prescriptions_ok(self):
        assert len(_validate_prescriptions({})) == 0

    def test_empty_prescriptions_ok(self):
        assert len(_validate_prescriptions({"prescriptions": []})) == 0


# ── Corner cases from real practice ───────────────────────────────────────


class TestCornerCasesV2:
    """Edge cases из реальной практики."""

    def test_same_tooth_diagnosis_and_treatment(self):
        """Зуб с диагнозом + лечение на том же визите (типичный сценарий)."""
        draft = {"teeth": [{
            "fdi_number": 26,
            "status": "present",
            "diagnosis": "К04.5 хронический периодонтит",
            "treatment_performed": "удаление",
        }]}
        assert len(_validate_tooth_status_consistency(draft)) == 0

    def test_multiple_teeth_same_diagnosis(self):
        """Несколько зубов с одним диагнозом (кариес 28, 38)."""
        draft = {"teeth": [
            {"fdi_number": 28, "diagnosis": "кариозный процесс"},
            {"fdi_number": 38, "diagnosis": "кариозный процесс"},
        ]}
        assert len(_validate_fdi_range(draft)) == 0

    def test_root_remnant_status(self):
        """Корень зуба (root_remnant) — не missing, не present."""
        draft = {"teeth": [{"fdi_number": 46, "status": "root_remnant", "diagnosis": "корень зуба"}]}
        assert len(_validate_tooth_status_consistency(draft)) == 0

    def test_golden_consultation_transcript(self):
        """Эталон: наш реальный m4a → ожидаемая структура карты."""
        draft = {
            "complaints": "частичное отсутствие зубов",
            "disease_anamnesis": "зубы удалены более года назад",
            "status_localis": {"periodontal_status": "зубные отложения"},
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
            "treatment_plan": [
                {"step": 1, "description": "Профгигиена", "category": "hygiene"},
                {"step": 2, "description": "Санация", "teeth_involved": [28, 38], "category": "therapy"},
                {"step": 3, "description": "Удаление 28, 38", "teeth_involved": [28, 38], "category": "surgery"},
                {"step": 4, "description": "Имплантация 35, 37", "teeth_involved": [35, 37], "category": "implantation"},
            ],
        }
        expected_fdi = {17, 16, 25, 27, 28, 38, 35, 37}
        assert {t["fdi_number"] for t in draft["teeth"]} == expected_fdi
        assert {t["fdi_number"] for t in draft["teeth"] if t.get("status") == "missing"} == {35, 37}
        assert {t["fdi_number"] for t in draft["teeth"] if t.get("existing_restorations")} == {17, 16, 25, 27}
        assert len(_validate_fdi_range(draft)) == 0
        assert len(_validate_treatment_plan_refs(draft)) == 0
        assert len(_validate_tooth_status_consistency(draft)) == 0

    def test_golden_extraction_transcript(self):
        """Эталон: удаление зуба 2.6 (пример из ТЗ)."""
        draft = {
            "complaints": "боль в зубе",
            "teeth": [{
                "fdi_number": 26,
                "status": "present",
                "condition": "разрушен на 2/3, перкуссия резкоболезненна, неподвижен",
                "diagnosis": "К04.5 хронический периодонтит в стадии обострения",
                "mobility": 0,
                "treatment_performed": "удаление с разъединением корней, кюретаж лунки, гемостаз",
                "anesthesia": "инфильтрационная Ultracain D-S 1.7ml",
            }],
            "prescriptions": [{"drug": "Найз", "dosage": "1 таблетка", "frequency": "при болях"}],
            "recommendations": "4-5 дней без нагрузок",
            "next_visit": "через 7 дней",
        }
        assert len(_validate_fdi_range(draft)) == 0
        assert len(_validate_prescriptions(draft)) == 0


# ── ICD-10 soft validation ────────────────────────────────────────────────


class TestICD10Validation:
    """ICD-10 soft validation — проверка формата кодов."""

    def test_valid_icd10_cyrillic_k(self):
        """К04.5 — кириллическая К, валидный формат после нормализации."""
        draft = {"diagnosis_summary": "К04.5 хронический периодонтит"}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0

    def test_valid_icd10_tooth(self):
        """Код в diagnosis зуба."""
        draft = {"teeth": [{"fdi_number": 26, "diagnosis": "К04.5 хронический периодонтит"}]}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0

    def test_valid_icd10_k02(self):
        """K02.1 кариес дентина — валидный."""
        draft = {"diagnosis_summary": "K02.1 кариес дентина"}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0

    def test_incomplete_icd10_no_decimal(self):
        """K04 без точки и десятичной части — неполный формат."""
        draft = {"diagnosis_summary": "K04 периодонтит"}
        warnings = _validate_icd10_codes(draft)
        assert any("icd10_format" in w for w in warnings)

    def test_no_icd10_no_warnings(self):
        """Текст без МКБ-кодов — нет warnings."""
        draft = {"diagnosis_summary": "хронический периодонтит зуба 2.6 в стадии обострения"}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0

    def test_null_fields_no_crash(self):
        """Null/отсутствующие поля — не падает."""
        assert len(_validate_icd10_codes({})) == 0
        assert len(_validate_icd10_codes({"diagnosis_summary": None})) == 0
        assert len(_validate_icd10_codes({"teeth": [{"fdi_number": 36}]})) == 0

    def test_multiple_codes_in_summary(self):
        """Несколько кодов в одном поле — все валидные."""
        draft = {"diagnosis_summary": "К04.5 периодонтит 2.6. К02.1 кариес дентина 3.7"}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0

    def test_mixed_valid_and_invalid(self):
        """Один код валидный, другой нет."""
        draft = {"diagnosis_summary": "К04.5 периодонтит, К00 адентия"}
        warnings = _validate_icd10_codes(draft)
        # К04.5 — ок, К00 без точки — warning
        assert len(warnings) == 1
        assert "К00" in warnings[0]

    def test_cyrillic_k_normalized(self):
        """Кириллическая К нормализуется в латинскую K."""
        draft = {"teeth": [{"fdi_number": 36, "diagnosis": "К04.01 острый пульпит"}]}
        warnings = _validate_icd10_codes(draft)
        assert len(warnings) == 0


# ── Extractor postprocess tests ──────────────────────────────────────────────

from workers.tasks.extract_json import (
    _postprocess_endo_status,
    _postprocess_invalid_fdi,
    _postprocess_surgery_hallucination,
    _postprocess_temporal_hallucination,
)


class TestPostprocessInvalidFdi:
    def test_drops_sequential_1_to_8(self):
        """FDI 1-8 (sequential, not valid FDI) → dropped."""
        parsed = {"teeth": [{"fdi_number": i} for i in range(1, 9)]}
        _postprocess_invalid_fdi(parsed)
        assert parsed["teeth"] == []

    def test_keeps_valid_fdi(self):
        parsed = {"teeth": [{"fdi_number": 26}, {"fdi_number": 31}, {"fdi_number": 47}]}
        _postprocess_invalid_fdi(parsed)
        assert len(parsed["teeth"]) == 3

    def test_mixed_valid_and_invalid(self):
        parsed = {"teeth": [{"fdi_number": 26}, {"fdi_number": 3}, {"fdi_number": 48}]}
        _postprocess_invalid_fdi(parsed)
        assert [t["fdi_number"] for t in parsed["teeth"]] == [26, 48]

    def test_empty_teeth(self):
        parsed = {"teeth": []}
        _postprocess_invalid_fdi(parsed)
        assert parsed["teeth"] == []


class TestPostprocessEndoStatus:
    def test_missing_with_endo_corrected(self):
        parsed = {"teeth": [{"fdi_number": 26, "status": "missing", "endo_details": {"canals_found": 3}}]}
        _postprocess_endo_status(parsed)
        assert parsed["teeth"][0]["status"] == "present"
        assert "auto: status corrected" in (parsed["teeth"][0].get("notes") or "")

    def test_present_with_endo_unchanged(self):
        parsed = {"teeth": [{"fdi_number": 26, "status": "present", "endo_details": {"canals_found": 3}}]}
        _postprocess_endo_status(parsed)
        assert parsed["teeth"][0]["status"] == "present"
        assert parsed["teeth"][0].get("notes") is None

    def test_no_endo_unchanged(self):
        parsed = {"teeth": [{"fdi_number": 26, "status": "missing"}]}
        _postprocess_endo_status(parsed)
        assert parsed["teeth"][0]["status"] == "missing"


class TestPostprocessSurgeryHallucination:
    def test_surgery_markers_no_real_surgery_clears_summary(self):
        """Summary с 'сепарация' но зубы без удаления → очистить + флаг."""
        parsed = {
            "treatment_performed_summary": (
                "Под инфильтрационной анестезией проведена сепарация круговой связки "
                "2.6 зуба, зуб удалён, кюретаж лунки, гемостаз."
            ),
            "teeth": [
                {"fdi_number": 31, "status": "implant", "treatment_performed": "установка импланта"},
                {"fdi_number": 32, "status": "implant", "treatment_performed": "установка импланта"},
            ],
        }
        _postprocess_surgery_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is None
        assert "possible_surgery_hallucination" in parsed["meta"]["flags"]

    def test_surgery_markers_with_real_extraction_keeps_summary(self):
        """Summary с 'кюретаж' И зуб с 'удаление' → НЕ очищать."""
        parsed = {
            "treatment_performed_summary": "Удаление зуба 2.6, кюретаж лунки, гемостаз.",
            "teeth": [
                {"fdi_number": 26, "status": "present", "treatment_performed": "удаление зуба"},
            ],
        }
        _postprocess_surgery_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is not None
        assert "meta" not in parsed

    def test_no_surgery_markers_unchanged(self):
        """Summary без хирургических маркеров → не трогать."""
        parsed = {
            "treatment_performed_summary": "Осмотр полости рта, рентген.",
            "teeth": [{"fdi_number": 36}],
        }
        _postprocess_surgery_hallucination(parsed)
        assert parsed["treatment_performed_summary"] == "Осмотр полости рта, рентген."

    def test_empty_summary_unchanged(self):
        parsed = {"treatment_performed_summary": None, "teeth": []}
        _postprocess_surgery_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is None


class TestPostprocessTemporalHallucination:
    def test_temporal_markers_no_current_treatment_clears_summary(self):
        """Summary describes past events, no per-tooth treatment → clear + flag."""
        parsed = {
            "treatment_performed_summary": (
                "В сентябре установлены импланты, в январе надели коронки. "
                "После этого пациентка заметила привкус."
            ),
            "teeth": [
                {"fdi_number": 35, "status": "implant", "treatment_performed": None},
                {"fdi_number": 36, "status": "implant", "treatment_performed": None},
            ],
        }
        _postprocess_temporal_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is None
        assert "possible_temporal_hallucination" in parsed["meta"]["flags"]

    def test_temporal_markers_with_current_treatment_keeps_summary(self):
        """Summary has temporal marker BUT a tooth has real treatment → keep."""
        parsed = {
            "treatment_performed_summary": (
                "Ранее проводилось лечение. Сегодня выполнена пломбировка 3.6."
            ),
            "teeth": [
                {"fdi_number": 36, "status": "present", "treatment_performed": "пломбировка"},
            ],
        }
        _postprocess_temporal_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is not None
        assert "meta" not in parsed

    def test_null_summary_unchanged(self):
        """Null summary → no-op."""
        parsed = {"treatment_performed_summary": None, "teeth": []}
        _postprocess_temporal_hallucination(parsed)
        assert parsed["treatment_performed_summary"] is None
        assert "meta" not in parsed


class TestSafeExtractMaxTokens:
    """Tests for LlamaCppLLMProvider.SAFE_EXTRACT_MAX_TOKENS cap."""

    def test_effective_max_tokens_capped(self):
        """configured=4096 → effective = SAFE_EXTRACT_MAX_TOKENS (2500)."""
        from workers.providers.llama_llm import LlamaCppLLMProvider

        configured = 4096
        effective = min(configured, LlamaCppLLMProvider.SAFE_EXTRACT_MAX_TOKENS)
        assert effective == 2500

    def test_effective_max_tokens_respects_lower_value(self):
        """configured=1200 (below safe cap) → effective = 1200."""
        from workers.providers.llama_llm import LlamaCppLLMProvider

        configured = 1200
        effective = min(configured, LlamaCppLLMProvider.SAFE_EXTRACT_MAX_TOKENS)
        assert effective == configured
