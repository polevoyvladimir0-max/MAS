"""PatientProfile — structured view of patient medical history for validation.

Built from:
  1. draft_json fields: allergy_anamnesis, life_anamnesis
  2. Patient DB record: birth_date → age

Used by hard_rules.py and Gemma validator prompt.
"""

import re
from datetime import date, datetime
from typing import Any


class PatientProfile:
    """Parsed patient profile for rule-based validation."""

    def __init__(
        self,
        allergies: list[str] | None = None,
        chronic_conditions: list[str] | None = None,
        current_medications: list[str] | None = None,
        pregnancy: bool | None = None,
        lactation: bool | None = None,
        age: int | None = None,
    ):
        self.allergies: list[str] = [a.lower() for a in (allergies or [])]
        self.chronic_conditions: list[str] = [c.lower() for c in (chronic_conditions or [])]
        self.current_medications: list[str] = [m.lower() for m in (current_medications or [])]
        self.pregnancy: bool | None = pregnancy
        self.lactation: bool | None = lactation
        self.age: int | None = age

    def has_allergy(self, *substances: str) -> str | None:
        """Return the first matched allergy substring, or None."""
        for substance in substances:
            for allergy in self.allergies:
                if substance.lower() in allergy:
                    return allergy
        return None

    def has_condition(self, *conditions: str) -> str | None:
        """Return the first matched chronic condition substring, or None."""
        for condition in conditions:
            for cond in self.chronic_conditions:
                if condition.lower() in cond:
                    return cond
        return None

    def has_medication(self, *drugs: str) -> str | None:
        """Return the first matched current medication substring, or None."""
        for drug in drugs:
            for med in self.current_medications:
                if drug.lower() in med:
                    return med
        return None

    def to_dict(self) -> dict:
        return {
            "allergies": self.allergies,
            "chronic_conditions": self.chronic_conditions,
            "current_medications": self.current_medications,
            "pregnancy": self.pregnancy,
            "lactation": self.lactation,
            "age": self.age,
        }

    @classmethod
    def from_draft_json(
        cls,
        draft_json: dict,
        birth_date: date | None = None,
        transcript_text: str | None = None,
    ) -> "PatientProfile":
        """Build PatientProfile from draft_json fields + optional DB birth_date.

        transcript_text is used as a fallback source for condition extraction when
        the LLM failed to populate life_anamnesis correctly.
        """
        allergy_text = draft_json.get("allergy_anamnesis") or ""
        life_text = draft_json.get("life_anamnesis") or ""
        disease_text = draft_json.get("disease_anamnesis") or ""
        complaints_text = str(draft_json.get("complaints") or "")

        # Fallback: also scan raw transcript for conditions the LLM may have missed
        fallback_text = transcript_text or ""

        allergies = _extract_allergies(allergy_text)
        conditions = _extract_conditions(life_text)
        # Merge conditions found directly in transcript (LLM may have omitted them)
        for cond in _extract_conditions(fallback_text):
            if cond not in conditions:
                conditions.append(cond)
        medications = _extract_medications(life_text + " " + disease_text)
        pregnancy, lactation = _extract_pregnancy_lactation(
            life_text + " " + complaints_text + " " + fallback_text
        )

        age = None
        if birth_date:
            today = datetime.now().date()
            age = (today - birth_date).days // 365

        return cls(
            allergies=allergies,
            chronic_conditions=conditions,
            current_medications=medications,
            pregnancy=pregnancy,
            lactation=lactation,
            age=age,
        )


# ── Text extraction helpers ───────────────────────────────────────────────────

_ALLERGY_DENIES = re.compile(r"отрицает|нет\s+аллергии|без\s+аллергии|аллергии\s+нет", re.IGNORECASE)

_ALLERGY_SUBSTANCES = [
    "лидокаин", "лидокаина",
    "артикаин", "артикаина",
    "новокаин", "новокаина",
    "мепивакаин", "мепивакаина",
    "ультракаин", "ультракаина",
    "пенициллин", "пенициллина",
    "амоксициллин", "амоксициллина",
    "линкомицин", "линкомицина",
    "азитромицин", "азитромицина",
    "клиндамицин", "клиндамицина",
    "эритромицин", "эритромицина",
    "цефтриаксон", "цефтриаксона",
    "ибупрофен", "ибупрофена",
    "аспирин", "аспирина",
    "диклофенак", "диклофенака",
    "латекс",
    "эвгенол", "эвгенола",
    "метакрилат",
]


def _extract_allergies(text: str) -> list[str]:
    if not text or _ALLERGY_DENIES.search(text):
        return []
    found = []
    lower = text.lower()
    for substance in _ALLERGY_SUBSTANCES:
        if substance in lower:
            found.append(substance)
    # Also capture free-text after "аллергия на"
    for match in re.finditer(r"аллерги[яи]\s+на\s+([\w\s,]+?)(?:\.|,|;|$)", lower):
        found.append(match.group(1).strip())
    return list(set(found))


_CONDITIONS = {
    "язв": "peptic_ulcer",
    "гастрит": "gastritis",
    "диабет": "diabetes",
    "гипертон": "hypertension",
    "бисфосфонат": "bisphosphonate_therapy",
    "остеопороз": "osteoporosis",
    "варфарин": "anticoagulant_therapy",
    "антикоагул": "anticoagulant_therapy",
    "гепарин": "anticoagulant_therapy",
    "ксарелто": "anticoagulant_therapy",
    "ривароксабан": "anticoagulant_therapy",
    "беременн": "pregnancy",
    "лактац": "lactation",
    "кормит грудь": "lactation",
    "онкол": "oncology",
    "иммунодепрессант": "immunosuppression",
    "лучевая терапия": "radiotherapy",
}


def _extract_conditions(text: str) -> list[str]:
    if not text:
        return []
    lower = text.lower()
    found = []
    for keyword, condition in _CONDITIONS.items():
        if keyword in lower and condition not in found:
            found.append(condition)
    return found


_MEDICATIONS = [
    "варфарин", "гепарин", "ривароксабан", "апиксабан", "клопидогрел",
    "аспирин", "аспирина",
    "ибупрофен", "диклофенак", "кетопрофен", "мелоксикам",
    "метформин", "инсулин",
    "бисфосфонаты", "алендронат", "золедроновая кислота",
]


def _extract_medications(text: str) -> list[str]:
    if not text:
        return []
    lower = text.lower()
    found = []
    for drug in _MEDICATIONS:
        if drug in lower and drug not in found:
            found.append(drug)
    return found


def _extract_pregnancy_lactation(text: str) -> tuple[bool | None, bool | None]:
    lower = text.lower()
    pregnancy = None
    lactation = None
    if "беременн" in lower:
        pregnancy = True
    if "лактац" in lower or "кормит грудь" in lower or "грудное вскармл" in lower:
        lactation = True
    return pregnancy, lactation
