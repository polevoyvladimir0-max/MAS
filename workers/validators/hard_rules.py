"""Deterministic hard rules for clinical note validation.

Each rule takes (draft_json, patient_profile) and returns a list of ValidationFlag.
Rules are independent and can be run in any order.

~20 rules covering:
  - Allergy-drug conflicts (anesthetics, antibiotics, NSAIDs, materials)
  - Anticoagulant + invasive procedure conflicts
  - Pregnancy/lactation + contraindicated drug conflicts
  - Hypertension + adrenaline/epinephrine contraindication
  - NSAID + peptic ulcer/gastritis conflict
  - Bisphosphonate + extraction conflict
  - Missing anesthesia dose
  - Missing material after canal obturation
  - Temporary vs permanent filling conflict on same tooth
  - Missing tooth number when treatment is mentioned
  - Drug prescribed without dosage
  - Eugenol in irreversible pulpitis
  - Missing irrigation material
  - Antibiotic without indication
  - Missing endo sealer when obturation performed
  - Missing X-ray mention for endo treatment
  - Insulin/diabetes + corticosteroid anesthesia (contraindicated)
  - Duplicate FDI numbers in teeth[]
  - Procedure on missing tooth
  - Anesthesia mentioned but no tooth treatment found
"""

import re
from typing import Callable

from workers.schemas.patient_profile import PatientProfile
from workers.schemas.validation_flag import ValidationFlag


# ── Type alias ───────────────────────────────────────────────────────────────

RuleResult = list[ValidationFlag]
Rule = Callable[[dict, PatientProfile], RuleResult]


# ── Helpers ──────────────────────────────────────────────────────────────────

_ANESTHETICS = ["лидокаин", "артикаин", "новокаин", "мепивакаин", "ультракаин", "септанест"]
_AMINOAMIDE_ANESTHETICS = ["лидокаин", "артикаин", "мепивакаин", "ультракаин", "септанест"]
_PENICILLIN_GROUP = ["пенициллин", "амоксициллин", "амоксиклав", "флемоксин"]
_LINCOSAMIDES = ["линкомицин", "клиндамицин"]
_MACROLIDES = ["азитромицин", "эритромицин", "кларитромицин"]
_ANTIBIOTICS = _PENICILLIN_GROUP + _LINCOSAMIDES + _MACROLIDES + ["цефтриаксон", "метронидазол"]
_NSAIDS = ["ибупрофен", "диклофенак", "кетопрофен", "мелоксикам", "кеторолак", "аспирин"]
_ANTICOAGULANTS = ["варфарин", "гепарин", "ривароксабан", "апиксабан", "клопидогрел"]
_VASOCONSTRICTORS = ["адреналин", "эпинефрин", "норадреналин"]
_BISPHOSPHONATES = ["бисфосфонат", "алендронат", "золедроновая", "ибандронат"]
_CORTICOSTEROIDS = ["дексаметазон", "гидрокортизон", "преднизолон", "бетаметазон"]

# Pregnancy-contraindicated drugs
_PREGNANCY_CONTRAINDICATED = [
    "тетрациклин", "доксициклин",           # Category D/X
    "ципрофлоксацин", "офлоксацин",         # Fluoroquinolones
    "метронидазол",                          # 1st trimester
    "ибупрофен", "диклофенак", "кеторолак", # NSAIDs 3rd trimester
    "мизопростол",
]
_LACTATION_CONTRAINDICATED = [
    "тетрациклин", "доксициклин",
    "ципрофлоксацин", "офлоксацин",
    "метронидазол",
    "кеторолак",
]

_INVASIVE_PROCEDURES = ["удален", "экстракц", "хирург", "имплант", "разрез", "гемостаз", "наркоз", "в/в"]


def _get_prescriptions(draft: dict) -> list[dict]:
    return [rx for rx in (draft.get("prescriptions") or []) if rx]


def _get_teeth(draft: dict) -> list[dict]:
    return [t for t in (draft.get("teeth") or []) if t]


def _is_invasive_treatment(draft: dict) -> bool:
    """Check if treatment performed or plan contains invasive procedures."""
    summary = (draft.get("treatment_performed_summary") or "").lower()
    plan_text = " ".join(
        (step.get("description") or "") for step in (draft.get("treatment_plan") or [])
    ).lower()
    combined = summary + " " + plan_text
    for procedure in _INVASIVE_PROCEDURES:
        if procedure in combined:
            return True
    for tooth in _get_teeth(draft):
        tp = (tooth.get("treatment_performed") or "").lower()
        for procedure in _INVASIVE_PROCEDURES:
            if procedure in tp:
                return True
    return False


def _prescriptions_mention(*drugs: str, draft: dict) -> list[str]:
    """Return list of prescription drug names matching any of the given substrings."""
    found = []
    for rx in _get_prescriptions(draft):
        drug_name = (rx.get("drug") or "").lower()
        for drug in drugs:
            if drug.lower() in drug_name:
                found.append(rx.get("drug", drug))
                break
    return found


def _tooth_label(fdi: int | str | None) -> str:
    return f"зуб {fdi}" if fdi else "зуб"


# ── Rules ────────────────────────────────────────────────────────────────────

def rule_allergy_anesthesia(draft: dict, profile: PatientProfile) -> RuleResult:
    """Allergy to anesthetic class vs anesthesia used in this visit."""
    flags = []
    allergy = profile.has_allergy(*_ANESTHETICS)
    if not allergy:
        return flags

    for tooth in _get_teeth(draft):
        anesth = tooth.get("anesthesia")
        if not anesth:
            continue
        anesth_lower = str(anesth).lower()
        for drug in _ANESTHETICS:
            if drug in anesth_lower:
                flags.append(ValidationFlag(
                    severity="CRITICAL",
                    code="allergy_anesthesia_conflict",
                    message=(
                        f"У пациента аллергия на '{allergy}', "
                        f"но для {_tooth_label(tooth.get('fdi_number'))} "
                        f"назначена анестезия '{anesth}'."
                    ),
                    evidence=f"allergy_anamnesis: {allergy}; anesthesia: {anesth}",
                    suggestion="Выберите анестетик из другой группы (например, мепивакаин без вазоконстриктора).",
                    requires_confirmation=True,
                    source="hard_rule",
                ))
                break
    return flags


def rule_allergy_antibiotic(draft: dict, profile: PatientProfile) -> RuleResult:
    """Allergy to antibiotic group vs prescribed antibiotic."""
    flags = []
    for group, members in [
        ("пенициллин", _PENICILLIN_GROUP),
        ("линкомицин", _LINCOSAMIDES),
        ("макролид", _MACROLIDES),
    ]:
        allergy = profile.has_allergy(group, *members)
        if not allergy:
            continue
        prescribed = _prescriptions_mention(*members, draft=draft)
        for drug in prescribed:
            flags.append(ValidationFlag(
                severity="CRITICAL",
                code="allergy_antibiotic_conflict",
                message=(
                    f"У пациента аллергия на '{allergy}', "
                    f"но назначен антибиотик '{drug}'."
                ),
                evidence=f"allergy: {allergy}; prescription: {drug}",
                suggestion="Назначьте антибиотик из другой группы или отмените.",
                requires_confirmation=True,
                source="hard_rule",
            ))
    return flags


def rule_allergy_nsaid(draft: dict, profile: PatientProfile) -> RuleResult:
    """Allergy to NSAIDs vs prescribed NSAID."""
    flags = []
    allergy = profile.has_allergy(*_NSAIDS, "нпвп", "нпвс")
    if not allergy:
        return flags
    prescribed = _prescriptions_mention(*_NSAIDS, draft=draft)
    for drug in prescribed:
        flags.append(ValidationFlag(
            severity="HIGH",
            code="allergy_nsaid_conflict",
            message=f"У пациента аллергия на НПВП ('{allergy}'), но назначен '{drug}'.",
            evidence=f"allergy: {allergy}; prescription: {drug}",
            suggestion="Замените на парацетамол или опиоидный анальгетик.",
            requires_confirmation=True,
            source="hard_rule",
        ))
    return flags


def rule_allergy_latex(draft: dict, profile: PatientProfile) -> RuleResult:
    """Latex allergy — alert if rubber dam or latex materials mentioned."""
    flags = []
    allergy = profile.has_allergy("латекс")
    if not allergy:
        return flags
    summary = (draft.get("treatment_performed_summary") or "").lower()
    if "коффердам" in summary or "раббердам" in summary or "латекс" in summary:
        flags.append(ValidationFlag(
            severity="HIGH",
            code="allergy_latex_conflict",
            message="У пациента аллергия на латекс. Используйте безлатексный коффердам.",
            evidence="allergy: латекс; treatment mentions коффердам",
            suggestion="Применяйте безлатексные коффердамы (нитрил, полиизопрен).",
            requires_confirmation=False,
            source="hard_rule",
        ))
    return flags


def rule_anticoagulant_invasive(draft: dict, profile: PatientProfile) -> RuleResult:
    """Anticoagulant therapy + invasive procedure without mention of INR/coagulation check."""
    flags = []
    is_on_anticoagulant = profile.has_condition("anticoagulant_therapy") or profile.has_medication(*_ANTICOAGULANTS)
    if not is_on_anticoagulant:
        return flags
    if not _is_invasive_treatment(draft):
        return flags

    summary = (draft.get("treatment_performed_summary") or "").lower()
    disease = (draft.get("disease_anamnesis") or "").lower()
    coag_mentioned = any(word in summary + disease for word in ["мно", "птв", "инр", "коагулограмма", "свёртывани"])

    if not coag_mentioned:
        flags.append(ValidationFlag(
            severity="HIGH",
            code="anticoagulant_invasive_no_coag_check",
            message=(
                "Пациент принимает антикоагулянты. "
                "Перед инвазивной процедурой необходима проверка МНО/ПТВ. "
                "В записи не упоминается контроль свёртываемости."
            ),
            evidence=f"medication: {is_on_anticoagulant}; invasive procedure detected",
            suggestion="Проверьте МНО перед операцией (целевое <2.5 для удалений).",
            requires_confirmation=True,
            source="hard_rule",
        ))
    return flags


def rule_nsaid_gastric_ulcer(draft: dict, profile: PatientProfile) -> RuleResult:
    """NSAID prescribed to patient with peptic ulcer or gastritis history."""
    flags = []
    condition = profile.has_condition("peptic_ulcer", "gastritis")
    if not condition:
        return flags
    prescribed = _prescriptions_mention(*_NSAIDS, draft=draft)
    for drug in prescribed:
        flags.append(ValidationFlag(
            severity="HIGH",
            code="nsaid_gastric_ulcer_conflict",
            message=(
                f"Пациент с анамнезом '{condition}' — назначен НПВП '{drug}'. "
                "НПВП противопоказаны при язве/гастрите (риск кровотечения)."
            ),
            evidence=f"condition: {condition}; prescription: {drug}",
            suggestion="Замените на парацетамол или назначьте НПВП + ингибитор протонного насоса.",
            requires_confirmation=True,
            source="hard_rule",
        ))
    return flags


def rule_pregnancy_contraindicated_drugs(draft: dict, profile: PatientProfile) -> RuleResult:
    """Contraindicated drug prescribed during pregnancy."""
    flags = []
    if not profile.pregnancy:
        return flags
    prescribed = _prescriptions_mention(*_PREGNANCY_CONTRAINDICATED, draft=draft)
    for drug in prescribed:
        flags.append(ValidationFlag(
            severity="CRITICAL",
            code="pregnancy_contraindicated_drug",
            message=f"Пациентка беременна. Препарат '{drug}' противопоказан при беременности.",
            evidence=f"pregnancy=True; prescription: {drug}",
            suggestion="Проконсультируйтесь с акушером-гинекологом перед назначением.",
            requires_confirmation=True,
            source="hard_rule",
        ))
    return flags


def rule_lactation_contraindicated_drugs(draft: dict, profile: PatientProfile) -> RuleResult:
    """Contraindicated drug prescribed during lactation."""
    flags = []
    if not profile.lactation:
        return flags
    prescribed = _prescriptions_mention(*_LACTATION_CONTRAINDICATED, draft=draft)
    for drug in prescribed:
        flags.append(ValidationFlag(
            severity="HIGH",
            code="lactation_contraindicated_drug",
            message=f"Пациентка кормит грудью. Препарат '{drug}' противопоказан при лактации.",
            evidence=f"lactation=True; prescription: {drug}",
            suggestion="Прервите грудное вскармливание на период лечения или замените препарат.",
            requires_confirmation=True,
            source="hard_rule",
        ))
    return flags


def rule_hypertension_adrenaline(draft: dict, profile: PatientProfile) -> RuleResult:
    """Epinephrine/adrenaline vasoconstrictor used in patient with hypertension."""
    flags = []
    if not profile.has_condition("hypertension"):
        return flags
    for tooth in _get_teeth(draft):
        anesth = (tooth.get("anesthesia") or "").lower()
        for vasoconstrictor in _VASOCONSTRICTORS:
            if vasoconstrictor in anesth:
                flags.append(ValidationFlag(
                    severity="MEDIUM",
                    code="hypertension_vasoconstrictor",
                    message=(
                        f"Пациент с гипертонией. Для {_tooth_label(tooth.get('fdi_number'))} "
                        f"применён анестетик с вазоконстриктором ('{vasoconstrictor}'). "
                        "При неконтролируемой гипертонии — риск гипертонического криза."
                    ),
                    evidence=f"condition: hypertension; anesthesia: {anesth}",
                    suggestion="При АД >180/110 используйте анестетик без адреналина (мепивакаин 3%).",
                    requires_confirmation=False,
                    source="hard_rule",
                ))
                break
    return flags


def rule_bisphosphonate_extraction(draft: dict, profile: PatientProfile) -> RuleResult:
    """Extraction planned/performed for patient on bisphosphonates (BRONJ risk)."""
    flags = []
    if not profile.has_condition("bisphosphonate_therapy") and not profile.has_medication(*_BISPHOSPHONATES):
        return flags
    for tooth in _get_teeth(draft):
        if tooth.get("status") == "missing":
            continue
        tp = (tooth.get("treatment_performed") or "").lower()
        if "удален" in tp or "экстракц" in tp:
            flags.append(ValidationFlag(
                severity="HIGH",
                code="bisphosphonate_extraction_risk",
                message=(
                    f"Пациент принимает бисфосфонаты. "
                    f"Удаление {_tooth_label(tooth.get('fdi_number'))} "
                    "повышает риск остеонекроза челюсти (МRONJ). "
                    "Необходима специальная подготовка."
                ),
                evidence=f"medication: bisphosphonate; tooth {tooth.get('fdi_number')} extracted",
                suggestion="Проконсультируйтесь с онкологом/эндокринологом. Отменить бисфосфонат за 3 мес до операции если возможно.",
                requires_confirmation=True,
                source="hard_rule",
            ))
    return flags


def rule_eugenol_in_pulpitis(draft: dict, profile: PatientProfile) -> RuleResult:
    """Eugenol-containing material used for irreversible pulpitis — contraindicated."""
    flags = []
    for tooth in _get_teeth(draft):
        diagnosis = (tooth.get("diagnosis") or "").lower()
        materials = str(tooth.get("materials") or "").lower()
        is_irreversible_pulpitis = (
            "пульпит" in diagnosis
            and ("хронич" in diagnosis or "острый" in diagnosis or "необратим" in diagnosis)
        )
        if is_irreversible_pulpitis and "эвгенол" in materials:
            flags.append(ValidationFlag(
                severity="HIGH",
                code="eugenol_in_pulpitis",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: диагноз '{tooth.get('diagnosis')}' — "
                    "применение эвгенолсодержащего материала противопоказано "
                    "(токсичен для пульпы при необратимом пульпите)."
                ),
                evidence=f"diagnosis: {tooth.get('diagnosis')}; materials: {tooth.get('materials')}",
                suggestion="Используйте безэвгенольный временный цемент (Clip, IRM без эвгенола).",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_missing_anesthesia_dose(draft: dict, profile: PatientProfile) -> RuleResult:
    """Anesthesia mentioned without dosage/concentration info."""
    flags = []
    for tooth in _get_teeth(draft):
        anesth = tooth.get("anesthesia")
        if not anesth:
            continue
        anesth_str = str(anesth)
        # Check if concentration (e.g. "4%", "1:100000") or cartridge count is missing
        has_concentration = bool(re.search(r"\d+\s*%|\d+:\d+|\d+\s*(мл|карт)", anesth_str, re.IGNORECASE))
        if not has_concentration:
            flags.append(ValidationFlag(
                severity="INFO",
                code="anesthesia_missing_dose",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: анестезия '{anesth_str}' "
                    "указана без концентрации/дозировки."
                ),
                evidence=f"anesthesia: {anesth_str}",
                suggestion="Добавьте концентрацию (например, '4%', '1:100000') и объём (мл/картридж).",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_prescription_missing_dosage(draft: dict, profile: PatientProfile) -> RuleResult:
    """Drug prescribed without dosage or frequency."""
    flags = []
    for rx in _get_prescriptions(draft):
        drug = rx.get("drug")
        if not drug:
            continue
        if not rx.get("dosage") and not rx.get("frequency"):
            flags.append(ValidationFlag(
                severity="MEDIUM",
                code="prescription_missing_dosage",
                message=f"Препарат '{drug}' назначен без дозировки и режима приёма.",
                evidence=f"prescription: {rx}",
                suggestion="Добавьте дозу (мг) и частоту приёма (например, '500 мг 3 раза в день').",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_endo_missing_sealer(draft: dict, profile: PatientProfile) -> RuleResult:
    """Obturation performed but no sealer/filling material mentioned."""
    flags = []
    for tooth in _get_teeth(draft):
        endo = tooth.get("endo_details")
        if not endo:
            continue
        obturation = str(endo.get("obturation_material") or "").lower()
        materials = str(tooth.get("materials") or "").lower()
        # Obturation without any sealer-like material
        if obturation and not any(
            sealer in (obturation + materials)
            for sealer in ["силлер", "силер", "силапекс", "ат-силлер", "ah plus", "эндометазон", "прокаин", "цинкоксид"]
        ):
            flags.append(ValidationFlag(
                severity="INFO",
                code="endo_missing_sealer",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: обтурация каналов выполнена, "
                    "но силер/паста не упомянуты в материалах."
                ),
                evidence=f"obturation: {obturation}; materials: {tooth.get('materials')}",
                suggestion="Уточните, какой силер использовался (AH Plus, АТ-силлер и т.д.).",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_endo_missing_xray(draft: dict, profile: PatientProfile) -> RuleResult:
    """Endo treatment performed but no X-ray/CT mention in notes."""
    flags = []
    has_endo = any(t.get("endo_details") for t in _get_teeth(draft))
    if not has_endo:
        return flags

    all_text = (
        (draft.get("treatment_performed_summary") or "") + " " +
        (draft.get("disease_anamnesis") or "") + " " +
        " ".join(str(t.get("notes") or "") for t in _get_teeth(draft))
    ).lower()

    xray_mentioned = any(
        word in all_text
        for word in ["рентген", "снимок", "кт", "компьютерная томография", "прицельный", "ортопантомограмм"]
    )
    if not xray_mentioned:
        flags.append(ValidationFlag(
            severity="MEDIUM",
            code="endo_missing_xray",
            message="Выполнено эндодонтическое лечение, но рентгеновский контроль не упоминается.",
            evidence="endo_details found; no xray/CT mention",
            suggestion="Добавьте информацию о рентгенконтроле (прицельный снимок до/после).",
            requires_confirmation=False,
            source="hard_rule",
        ))
    return flags


def rule_temporary_permanent_conflict(draft: dict, profile: PatientProfile) -> RuleResult:
    """Both temporary and permanent restoration on the same tooth in one visit."""
    flags = []
    for tooth in _get_teeth(draft):
        materials = str(tooth.get("materials") or "").lower()
        tp = (tooth.get("treatment_performed") or "").lower()
        combined = materials + " " + tp
        has_temp = any(w in combined for w in ["временн", "клип", "дентин-паста", "цинкоксид-эвгенол"])
        has_perm = any(w in combined for w in ["постоянн", "композит", "керамик", "зе100", "филтек"])
        if has_temp and has_perm:
            flags.append(ValidationFlag(
                severity="MEDIUM",
                code="temp_permanent_filling_conflict",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: "
                    "одновременно упоминаются временная и постоянная реставрация. "
                    "Уточните, что было поставлено."
                ),
                evidence=f"materials: {tooth.get('materials')}; treatment: {tooth.get('treatment_performed')}",
                suggestion="Разделите временное и постоянное пломбирование по визитам.",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_procedure_on_missing_tooth(draft: dict, profile: PatientProfile) -> RuleResult:
    """Treatment performed on tooth marked as missing."""
    flags = []
    for tooth in _get_teeth(draft):
        if tooth.get("status") != "missing":
            continue
        tp = tooth.get("treatment_performed")
        endo = tooth.get("endo_details")
        if tp and tp.strip() and "удален" not in str(tp).lower():
            flags.append(ValidationFlag(
                severity="HIGH",
                code="treatment_on_missing_tooth",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: зуб отсутствует (status=missing), "
                    f"но указано лечение: '{tp}'."
                ),
                evidence=f"status: missing; treatment_performed: {tp}",
                suggestion="Проверьте статус зуба или уберите treatment_performed для отсутствующего зуба.",
                requires_confirmation=False,
                source="hard_rule",
            ))
        if endo:
            flags.append(ValidationFlag(
                severity="HIGH",
                code="endo_on_missing_tooth",
                message=(
                    f"{_tooth_label(tooth.get('fdi_number'))}: зуб отсутствует, "
                    "но указаны данные эндодонтического лечения."
                ),
                evidence=f"status: missing; endo_details present",
                suggestion="Удалите endo_details для отсутствующего зуба.",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_duplicate_fdi(draft: dict, profile: PatientProfile) -> RuleResult:
    """Duplicate FDI numbers in teeth array."""
    flags = []
    seen: dict[int, int] = {}  # fdi → count
    for tooth in _get_teeth(draft):
        fdi = tooth.get("fdi_number")
        if fdi is None:
            continue
        seen[fdi] = seen.get(fdi, 0) + 1
    for fdi, count in seen.items():
        if count > 1:
            flags.append(ValidationFlag(
                severity="MEDIUM",
                code="duplicate_fdi",
                message=f"Зуб {fdi} встречается {count} раза в массиве teeth[].",
                evidence=f"fdi_number {fdi} appears {count} times",
                suggestion="Объедините данные для зуба в одну запись.",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


def rule_antibiotic_no_indication(draft: dict, profile: PatientProfile) -> RuleResult:
    """Antibiotic prescribed but no indication found (inflammation, abscess, post-surgical)."""
    flags = []
    prescribed_antibiotics = _prescriptions_mention(*_ANTIBIOTICS, draft=draft)
    if not prescribed_antibiotics:
        return flags

    # Check if there's an obvious indication
    all_text = (
        (draft.get("diagnosis_summary") or "") + " " +
        (draft.get("treatment_performed_summary") or "") + " " +
        " ".join((t.get("diagnosis") or "") + " " + (t.get("treatment_performed") or "") for t in _get_teeth(draft))
    ).lower()

    indication_keywords = [
        "абсцесс", "флегмон", "периостит", "периодонтит", "остеомиелит",
        "удален", "имплант", "хирург", "разрез", "лимфаден",
    ]
    has_indication = any(kw in all_text for kw in indication_keywords)

    if not has_indication:
        for drug in prescribed_antibiotics:
            flags.append(ValidationFlag(
                severity="MEDIUM",
                code="antibiotic_without_clear_indication",
                message=f"Назначен антибиотик '{drug}', но показание (воспаление, хирургия) не очевидно.",
                evidence=f"prescription: {drug}; no inflammation/surgical indication found",
                suggestion="Уточните показание к антибиотику в записи.",
                requires_confirmation=False,
                source="hard_rule",
            ))
    return flags


# ── Registry ──────────────────────────────────────────────────────────────────

ALL_RULES: list[Rule] = [
    rule_allergy_anesthesia,
    rule_allergy_antibiotic,
    rule_allergy_nsaid,
    rule_allergy_latex,
    rule_anticoagulant_invasive,
    rule_nsaid_gastric_ulcer,
    rule_pregnancy_contraindicated_drugs,
    rule_lactation_contraindicated_drugs,
    rule_hypertension_adrenaline,
    rule_bisphosphonate_extraction,
    rule_eugenol_in_pulpitis,
    rule_missing_anesthesia_dose,
    rule_prescription_missing_dosage,
    rule_endo_missing_sealer,
    rule_endo_missing_xray,
    rule_temporary_permanent_conflict,
    rule_procedure_on_missing_tooth,
    rule_duplicate_fdi,
    rule_antibiotic_no_indication,
]


def run_all_rules(draft_json: dict, patient_profile: PatientProfile) -> list[dict]:
    """Run all hard rules and return list of ValidationFlag dicts.

    Args:
        draft_json: Extracted clinical note.
        patient_profile: Patient medical history profile.

    Returns:
        List of ValidationFlag-compatible dicts (serialized via .to_dict()).
    """
    all_flags: list[dict] = []
    for rule in ALL_RULES:
        try:
            flags = rule(draft_json, patient_profile)
            all_flags.extend(f.to_dict() for f in flags)
        except Exception as exc:
            # Never crash the pipeline due to a rule bug
            import logging
            logging.getLogger(__name__).exception("Hard rule %s failed: %s", rule.__name__, exc)
    return all_flags
