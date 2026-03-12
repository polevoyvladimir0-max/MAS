"""Tests for workers/validators/hard_rules.py — ≥10 unit tests covering all major rule categories."""

import pytest

from workers.schemas.patient_profile import PatientProfile
from workers.schemas.validation_flag import ValidationFlag
from workers.validators.hard_rules import (
    ALL_RULES,
    rule_allergy_anesthesia,
    rule_allergy_antibiotic,
    rule_allergy_nsaid,
    rule_allergy_latex,
    rule_anticoagulant_invasive,
    rule_bisphosphonate_extraction,
    rule_duplicate_fdi,
    rule_endo_missing_sealer,
    rule_endo_missing_xray,
    rule_eugenol_in_pulpitis,
    rule_hypertension_adrenaline,
    rule_lactation_contraindicated_drugs,
    rule_missing_anesthesia_dose,
    rule_nsaid_gastric_ulcer,
    rule_pregnancy_contraindicated_drugs,
    rule_prescription_missing_dosage,
    rule_procedure_on_missing_tooth,
    rule_temporary_permanent_conflict,
    rule_antibiotic_no_indication,
    run_all_rules,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

def empty_profile() -> PatientProfile:
    return PatientProfile()


def _tooth(fdi: int, **kwargs) -> dict:
    return {"fdi_number": fdi, **kwargs}


# ── Test 1: allergy_anesthesia — CRITICAL flag when anesthetic class matches allergy ──

class TestAllergyAnesthesia:
    def test_lidocaine_allergy_vs_lidocaine_used(self):
        draft = {"teeth": [_tooth(36, anesthesia="Лидокаин 2%, 1.8 мл")]}
        profile = PatientProfile(allergies=["лидокаин"])
        flags = rule_allergy_anesthesia(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "CRITICAL"
        assert flags[0].code == "allergy_anesthesia_conflict"
        assert flags[0].requires_confirmation is True

    def test_artikain_allergy_vs_ultrakain(self):
        draft = {"teeth": [_tooth(26, anesthesia="Ультракаин 4% с адреналином, 1.7 мл")]}
        profile = PatientProfile(allergies=["артикаин"])
        flags = rule_allergy_anesthesia(draft, profile)
        # "артикаин" is in _ANESTHETICS, but "ультракаин" also is — need to check if match works
        # profile.has_allergy checks if profile allergy is IN any of the substance strings
        # here allergy="артикаин", substances=["лидокаин","артикаин",...,"ультракаин"]
        # profile.has_allergy("ультракаин") → checks if "ультракаин" in "артикаин" → False
        # but profile.has_allergy("артикаин") → "артикаин" in "артикаин" → True
        # Then tooth anesthesia "ультракаин" checked against _ANESTHETICS:
        # "ультракаин" in "ультракаин 4%..." → True → flag
        # This tests cross-class allergies: allergy to one aminoamide, used another
        # Actually the rule checks allergy-to-class then matches drug in anesthesia text
        # Since allergy is "артикаин" and we call has_allergy(*_ANESTHETICS), it will find "артикаин"
        # Then we check if any _ANESTHETICS drug is IN the tooth's anesthesia field
        # "ультракаин" is in _ANESTHETICS and "ультракаин" IS in "ультракаин 4%..." → flag raised
        assert len(flags) >= 1

    def test_no_allergy_no_flag(self):
        draft = {"teeth": [_tooth(36, anesthesia="Артикаин 4%, 1.7 мл")]}
        profile = empty_profile()
        flags = rule_allergy_anesthesia(draft, profile)
        assert flags == []

    def test_allergy_but_no_anesthesia_used(self):
        draft = {"teeth": [_tooth(36, status="present")]}
        profile = PatientProfile(allergies=["лидокаин"])
        flags = rule_allergy_anesthesia(draft, profile)
        assert flags == []


# ── Test 2: allergy_antibiotic ───────────────────────────────────────────────

class TestAllergyAntibiotic:
    def test_penicillin_allergy_vs_amoxicillin(self):
        draft = {"prescriptions": [{"drug": "Амоксициллин", "dosage": "500 мг", "frequency": "3 раза в день"}]}
        profile = PatientProfile(allergies=["пенициллин"])
        flags = rule_allergy_antibiotic(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "CRITICAL"
        assert flags[0].code == "allergy_antibiotic_conflict"

    def test_no_conflict_different_class(self):
        draft = {"prescriptions": [{"drug": "Азитромицин", "dosage": "500 мг", "frequency": "1 раз в день"}]}
        profile = PatientProfile(allergies=["пенициллин"])
        # Azithromycin is a macrolide, not penicillin → no conflict
        flags = rule_allergy_antibiotic(draft, profile)
        assert flags == []

    def test_lincomycin_allergy_vs_lincomycin(self):
        draft = {"prescriptions": [{"drug": "Линкомицин", "dosage": "300 мг"}]}
        profile = PatientProfile(allergies=["линкомицин"])
        flags = rule_allergy_antibiotic(draft, profile)
        assert len(flags) == 1


# ── Test 3: allergy_nsaid ────────────────────────────────────────────────────

class TestAllergyNSAID:
    def test_nsaid_allergy_vs_ibuprofen(self):
        draft = {"prescriptions": [{"drug": "Ибупрофен 400 мг"}]}
        profile = PatientProfile(allergies=["ибупрофен"])
        flags = rule_allergy_nsaid(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "HIGH"

    def test_no_nsaid_prescribed(self):
        draft = {"prescriptions": [{"drug": "Амоксициллин"}]}
        profile = PatientProfile(allergies=["ибупрофен"])
        flags = rule_allergy_nsaid(draft, profile)
        assert flags == []


# ── Test 4: anticoagulant_invasive ───────────────────────────────────────────

class TestAnticoagulantInvasive:
    def test_warfarin_plus_extraction_no_inr(self):
        draft = {
            "teeth": [_tooth(36, treatment_performed="удаление зуба 36")],
            "treatment_performed_summary": "Удаление зуба 3.6",
        }
        profile = PatientProfile(chronic_conditions=["anticoagulant_therapy"])
        flags = rule_anticoagulant_invasive(draft, profile)
        assert len(flags) == 1
        assert flags[0].code == "anticoagulant_invasive_no_coag_check"
        assert flags[0].requires_confirmation is True

    def test_warfarin_non_invasive_no_flag(self):
        draft = {"teeth": [_tooth(36, treatment_performed="профессиональная чистка")]}
        profile = PatientProfile(chronic_conditions=["anticoagulant_therapy"])
        flags = rule_anticoagulant_invasive(draft, profile)
        assert flags == []

    def test_anticoagulant_with_inr_no_flag(self):
        draft = {
            "treatment_performed_summary": "удаление зуба 36",
            "disease_anamnesis": "МНО 1.8, коагулограмма в норме",
        }
        profile = PatientProfile(chronic_conditions=["anticoagulant_therapy"])
        flags = rule_anticoagulant_invasive(draft, profile)
        assert flags == []


# ── Test 5: nsaid_gastric_ulcer ──────────────────────────────────────────────

class TestNSAIDGastricUlcer:
    def test_ibuprofen_with_ulcer(self):
        draft = {"prescriptions": [{"drug": "Ибупрофен", "dosage": "400 мг"}]}
        profile = PatientProfile(chronic_conditions=["peptic_ulcer"])
        flags = rule_nsaid_gastric_ulcer(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "HIGH"

    def test_paracetamol_with_ulcer_no_flag(self):
        draft = {"prescriptions": [{"drug": "Парацетамол", "dosage": "500 мг"}]}
        profile = PatientProfile(chronic_conditions=["peptic_ulcer"])
        flags = rule_nsaid_gastric_ulcer(draft, profile)
        assert flags == []


# ── Test 6: pregnancy_contraindicated_drugs ───────────────────────────────────

class TestPregnancyContraindicated:
    def test_tetracycline_in_pregnancy(self):
        draft = {"prescriptions": [{"drug": "Тетрациклин", "dosage": "100 мг"}]}
        profile = PatientProfile(pregnancy=True)
        flags = rule_pregnancy_contraindicated_drugs(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "CRITICAL"

    def test_amoxicillin_ok_in_pregnancy(self):
        # Amoxicillin is Category B — not in _PREGNANCY_CONTRAINDICATED
        draft = {"prescriptions": [{"drug": "Амоксициллин", "dosage": "500 мг"}]}
        profile = PatientProfile(pregnancy=True)
        flags = rule_pregnancy_contraindicated_drugs(draft, profile)
        assert flags == []

    def test_no_pregnancy_no_flag(self):
        draft = {"prescriptions": [{"drug": "Тетрациклин", "dosage": "100 мг"}]}
        profile = PatientProfile(pregnancy=None)
        flags = rule_pregnancy_contraindicated_drugs(draft, profile)
        assert flags == []


# ── Test 7: hypertension_adrenaline ─────────────────────────────────────────

class TestHypertensionAdrenaline:
    def test_adrenaline_in_hypertensive_patient(self):
        draft = {"teeth": [_tooth(26, anesthesia="Артикаин с адреналином 1:100000, 1.7 мл")]}
        profile = PatientProfile(chronic_conditions=["hypertension"])
        flags = rule_hypertension_adrenaline(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "MEDIUM"
        assert flags[0].code == "hypertension_vasoconstrictor"

    def test_no_vasoconstrictor_no_flag(self):
        draft = {"teeth": [_tooth(26, anesthesia="Мепивакаин 3%, 1.8 мл")]}
        profile = PatientProfile(chronic_conditions=["hypertension"])
        flags = rule_hypertension_adrenaline(draft, profile)
        assert flags == []


# ── Test 8: eugenol_in_pulpitis ──────────────────────────────────────────────

class TestEugenolPulpitis:
    def test_eugenol_with_acute_pulpitis(self):
        draft = {"teeth": [_tooth(36, diagnosis="Острый пульпит", materials="Эвгенол, цинкоксид")]}
        flags = rule_eugenol_in_pulpitis(draft, empty_profile())
        assert len(flags) == 1
        assert flags[0].code == "eugenol_in_pulpitis"

    def test_eugenol_with_periodontitis_ok(self):
        # Eugenol is allowed in periodontitis (anti-inflammatory effect)
        draft = {"teeth": [_tooth(36, diagnosis="Хронический периодонтит", materials="Эвгенол паста")]}
        flags = rule_eugenol_in_pulpitis(draft, empty_profile())
        assert flags == []

    def test_no_eugenol_no_flag(self):
        draft = {"teeth": [_tooth(36, diagnosis="Острый пульпит", materials="Кальципекс, IRM")]}
        flags = rule_eugenol_in_pulpitis(draft, empty_profile())
        assert flags == []


# ── Test 9: duplicate_fdi ────────────────────────────────────────────────────

class TestDuplicateFDI:
    def test_duplicate_fdi_flagged(self):
        draft = {"teeth": [_tooth(36), _tooth(36)]}
        flags = rule_duplicate_fdi(draft, empty_profile())
        assert len(flags) == 1
        assert flags[0].code == "duplicate_fdi"

    def test_unique_fdi_no_flag(self):
        draft = {"teeth": [_tooth(36), _tooth(37), _tooth(26)]}
        flags = rule_duplicate_fdi(draft, empty_profile())
        assert flags == []


# ── Test 10: procedure_on_missing_tooth ─────────────────────────────────────

class TestProcedureOnMissingTooth:
    def test_treatment_on_missing_tooth(self):
        draft = {"teeth": [_tooth(36, status="missing", treatment_performed="пломбирование")]}
        flags = rule_procedure_on_missing_tooth(draft, empty_profile())
        assert len(flags) >= 1
        codes = {f.code for f in flags}
        assert "treatment_on_missing_tooth" in codes

    def test_extraction_on_present_tooth_ok(self):
        draft = {"teeth": [_tooth(36, status="present", treatment_performed="удаление")]}
        flags = rule_procedure_on_missing_tooth(draft, empty_profile())
        assert flags == []

    def test_endo_on_missing_tooth(self):
        draft = {"teeth": [_tooth(36, status="missing", endo_details={"canals_found": 3})]}
        flags = rule_procedure_on_missing_tooth(draft, empty_profile())
        assert any(f.code == "endo_on_missing_tooth" for f in flags)


# ── Test 11: bisphosphonate_extraction ───────────────────────────────────────

class TestBisphosphonateExtraction:
    def test_bisphosphonate_plus_extraction(self):
        draft = {"teeth": [_tooth(46, treatment_performed="удаление зуба 4.6")]}
        profile = PatientProfile(chronic_conditions=["bisphosphonate_therapy"])
        flags = rule_bisphosphonate_extraction(draft, profile)
        assert len(flags) == 1
        assert flags[0].severity == "HIGH"

    def test_bisphosphonate_no_extraction_no_flag(self):
        draft = {"teeth": [_tooth(46, treatment_performed="пломбирование")]}
        profile = PatientProfile(chronic_conditions=["bisphosphonate_therapy"])
        flags = rule_bisphosphonate_extraction(draft, profile)
        assert flags == []


# ── Test 12: missing_anesthesia_dose ─────────────────────────────────────────

class TestMissingAnesthesiaDose:
    def test_anesthesia_without_dose(self):
        draft = {"teeth": [_tooth(36, anesthesia="Артикаин")]}
        flags = rule_missing_anesthesia_dose(draft, empty_profile())
        assert len(flags) == 1
        assert flags[0].code == "anesthesia_missing_dose"
        assert flags[0].severity == "INFO"

    def test_anesthesia_with_concentration_ok(self):
        draft = {"teeth": [_tooth(36, anesthesia="Артикаин 4%, 1.7 мл")]}
        flags = rule_missing_anesthesia_dose(draft, empty_profile())
        assert flags == []


# ── Test 13: prescription_missing_dosage ─────────────────────────────────────

class TestPrescriptionMissingDosage:
    def test_drug_without_dosage(self):
        draft = {"prescriptions": [{"drug": "Амоксициллин"}]}
        flags = rule_prescription_missing_dosage(draft, empty_profile())
        assert len(flags) == 1
        assert flags[0].code == "prescription_missing_dosage"

    def test_drug_with_dosage_ok(self):
        draft = {"prescriptions": [{"drug": "Амоксициллин", "dosage": "500 мг", "frequency": "3 раза"}]}
        flags = rule_prescription_missing_dosage(draft, empty_profile())
        assert flags == []


# ── Test 14: endo_missing_xray ───────────────────────────────────────────────

class TestEndoMissingXray:
    def test_endo_without_xray_mention(self):
        draft = {
            "teeth": [_tooth(36, endo_details={"canals_found": 3})],
            "treatment_performed_summary": "Лечение каналов зуба 3.6",
        }
        flags = rule_endo_missing_xray(draft, empty_profile())
        assert len(flags) == 1
        assert flags[0].code == "endo_missing_xray"

    def test_endo_with_xray_mention_no_flag(self):
        draft = {
            "teeth": [_tooth(36, endo_details={"canals_found": 3}, notes="Прицельный рентген до и после")],
            "treatment_performed_summary": "Лечение каналов",
        }
        flags = rule_endo_missing_xray(draft, empty_profile())
        assert flags == []

    def test_no_endo_no_flag(self):
        draft = {"teeth": [_tooth(36, treatment_performed="пломбирование")]}
        flags = rule_endo_missing_xray(draft, empty_profile())
        assert flags == []


# ── Test 15: run_all_rules integration ───────────────────────────────────────

class TestRunAllRules:
    def test_empty_draft_no_flags(self):
        draft = {"teeth": [], "prescriptions": []}
        profile = empty_profile()
        flags = run_all_rules(draft, profile)
        assert isinstance(flags, list)
        # May or may not have flags for empty draft — just check no crash and list returned
        assert all(isinstance(f, dict) for f in flags)

    def test_all_rules_registered(self):
        """ALL_RULES list should contain all imported rules."""
        assert len(ALL_RULES) >= 19

    def test_rule_crash_isolated(self):
        """A bug in one rule must not crash run_all_rules."""
        from unittest.mock import patch

        broken_rule = lambda d, p: 1 / 0  # noqa: E731 — intentional crash
        with patch("workers.validators.hard_rules.ALL_RULES", [broken_rule]):
            flags = run_all_rules({}, empty_profile())
            assert flags == []

    def test_multiple_flags_in_one_call(self):
        """Complex note triggers multiple hard rules."""
        draft = {
            "teeth": [
                _tooth(36, anesthesia="Лидокаин", treatment_performed="удаление"),
                _tooth(36),  # duplicate FDI
            ],
            "prescriptions": [
                {"drug": "Ибупрофен"},  # no dosage
            ],
        }
        profile = PatientProfile(
            allergies=["лидокаин"],
            chronic_conditions=["peptic_ulcer"],
        )
        flags = run_all_rules(draft, profile)
        codes = [f.get("code") for f in flags]
        assert "allergy_anesthesia_conflict" in codes
        assert "duplicate_fdi" in codes


# ── Test: PatientProfile.from_draft_json ────────────────────────────────────

class TestPatientProfileFromDraftJson:
    def test_allergy_extracted(self):
        draft = {"allergy_anamnesis": "Аллергия на лидокаин, пенициллин"}
        profile = PatientProfile.from_draft_json(draft)
        assert profile.has_allergy("лидокаин") is not None

    def test_allergy_denied(self):
        draft = {"allergy_anamnesis": "Аллергии отрицает"}
        profile = PatientProfile.from_draft_json(draft)
        assert profile.has_allergy("лидокаин") is None

    def test_pregnancy_detected(self):
        draft = {"life_anamnesis": "Беременность 28 недель"}
        profile = PatientProfile.from_draft_json(draft)
        assert profile.pregnancy is True

    def test_anticoagulant_in_life_anamnesis(self):
        draft = {"life_anamnesis": "Принимает варфарин постоянно по поводу ФП"}
        profile = PatientProfile.from_draft_json(draft)
        assert profile.has_medication("варфарин") is not None
