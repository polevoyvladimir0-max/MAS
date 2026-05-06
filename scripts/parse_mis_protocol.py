#!/usr/bin/env python3
"""Parse MIS Interin dental protocols (PDF/DOCX) -> structured JSON.

v1.1 — fixes from doctor review:
  F1: FDI as string "X.Y"
  F2: PDF stuck-together words postprocessing
  F3: Target vs context teeth filtering
  F4: status_before / status_after
  F5: Per-tooth treatment (no full-text duplication)
  F6: Materials — implants, anesthetics, endo mats
  F7: Status localis per-tooth splitting
  F8: __37__ -> 3.7 (not 1.7)
  F9: _raw_sections
  F10: treatment_performed deduplication
"""

import json
import logging
import os
import re
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("mis_parser")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "data" / "mis_protocols" / "parsed"

_patient_counter = 0


def _next_patient_id() -> str:
    global _patient_counter
    _patient_counter += 1
    return f"Пациент_{_patient_counter:03d}"


# ---------------------------------------------------------------------------
# FDI helpers  (F1: string "X.Y")
# ---------------------------------------------------------------------------

def fdi_int_to_str(n: int) -> str:
    """Convert integer FDI 46 -> '4.6'."""
    return f"{n // 10}.{n % 10}"


def fdi_str_to_int(s: str) -> int:
    """Convert string FDI '4.6' -> 46."""
    q, t = s.split(".")
    return int(q) * 10 + int(t)


# ---------------------------------------------------------------------------
# Text extraction  (F2: PDF postprocessing)
# ---------------------------------------------------------------------------

# Common prefixes that get stuck to next word in PDF extraction
_STUCK_PREFIXES = [
    "на", "не", "без", "при", "по", "от", "до", "за", "из", "об", "во",
    "со", "ко", "ни", "ну",
]
# Words that start with these prefixes legitimately (do NOT split)
_NO_SPLIT = {
    "надкостничн", "надкостнич", "наложен", "направлен", "назначен", "наблюд",
    "набор", "накладыв", "наруш", "начат", "нанесен",
    "небн", "некроз", "нерв",
    "безболезн", "безопасн",
    "привкус", "приживл", "прикус", "примен", "приготовл", "прилегающ",
    "поверхн", "получ", "полимериз", "положен", "полност", "после", "поставл", "постоян",
    "порош", "помощ", "позици", "подвижен",
    "определя", "опера", "обработ", "обтурац", "обнаруж", "обследован", "област",
    "отслоен", "открыван", "отсутств", "относит", "отметк",
    "соответств", "состоян",
    "колл", "композит", "контрольн", "коронк", "костн",
    "восстановл", "возможн", "воспал",
    "измен", "импланта", "инфильтрац", "инструмент",
    "зондирован", "зубодесневой", "зубов",
}


_STUCK_DIRECT = [
    # Common stuck phrases in PDF: "вобласти" -> "в области"
    (r"\bвобласти\b", "в области"),
    (r"\bнавыпадение\b", "на выпадение"),
    (r"\bнадентальн", "на дентальн"),
    (r"\bнаудаление\b", "на удаление"),
    (r"\bртабледно", "рта бледно"),
    (r"\bибоковых\b", "и боковых"),
    (r"\bнетребует\b", "не требует"),
    (r"\bнепальпируются\b", "не пальпируются"),
    (r"\bполябез\b", "поля без"),
]


def _fix_stuck_words(text: str) -> str:
    """F2: Split stuck-together words in PDF text."""
    result = text

    # Phase 1: Direct replacements for known stuck phrases
    for pat, repl in _STUCK_DIRECT:
        result = re.sub(pat, repl, result, flags=re.IGNORECASE)

    # Phase 2: General rule — insert space at lowercase→uppercase boundary
    result = re.sub(r"([а-яё])([А-ЯЁ])", r"\1 \2", result)

    # Phase 3: Prefix-based splitting for remaining stuck words
    for prefix in _STUCK_PREFIXES:
        pattern = re.compile(
            rf"\b({re.escape(prefix)})([а-яё]{{3,}})",
            re.IGNORECASE,
        )
        def _replacer(m, pfx=prefix):
            full = m.group(0).lower()
            for ns in _NO_SPLIT:
                if full.startswith(ns):
                    return m.group(0)
            return m.group(1) + " " + m.group(2)

        result = pattern.sub(_replacer, result)

    return result


def extract_text_pdf(path: Path) -> str:
    import pdfplumber
    texts = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            t = page.extract_text()
            if t:
                texts.append(t)
    raw = "\n".join(texts)
    return _fix_stuck_words(raw)  # F2


def extract_text_docx(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return extract_text_pdf(path)
    elif ext == ".docx":
        return extract_text_docx(path)
    else:
        raise ValueError(f"Unsupported format: {ext}")


# ---------------------------------------------------------------------------
# Section parsing
# ---------------------------------------------------------------------------

SECTION_PATTERNS = [
    ("header", r"^(?:АК\s*№.*|Прием\s+врача)"),
    ("general_condition", r"^Общее\s+состояние\s*:"),
    ("complaints", r"^Жалобы\s*:"),
    ("life_anamnesis", r"^Анамнез\s+жизни\s*:"),
    ("allergy_anamnesis", r"^Аллергологический\s+анамнез\s*:"),
    ("disease_anamnesis", r"^Анамнез\s+заболевания\s*:"),
    ("external_exam", r"^Внешний\s+осмотр\s*:"),
    ("occlusion", r"^Прикус\s*:"),
    ("oral_exam", r"^Осмотр\s+полости\s+рта\s*:"),
    ("status_localis", r"^Status\s+localis\s*:"),
    ("xray_data", r"^Данные\s+рентгенологических"),
    ("treatment_plan_text", r"^Предварительный\s+план\s+лечения\s*:"),
    ("anesthesia", r"^Анестезия\s*:"),
    ("treatment_performed_text", r"^Выполненное\s+лечение\s*:"),
    ("control_xray", r"^Контрольная\s+рентгенография\s*:"),
    ("recommendations", r"^Рекомендации\s*:"),
    ("special_notes", r"^Особые\s+отметки\s*:"),
    ("protocol_text", r"^Протокол\s+лечения\s*:"),
    ("next_visit", r"^Дата\s+следующего\s+визита\s*:"),
    ("diagnosis", r"^Диагноз\s*:"),
    ("consent_footer", r"^С\s*предварительным\s+планом"),
]


def parse_sections(text: str) -> dict[str, str]:
    lines = text.split("\n")
    sections: dict[str, list[str]] = {}
    current_section = "header"
    sections[current_section] = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue

        matched = False
        for sec_name, pattern in SECTION_PATTERNS:
            if re.match(pattern, stripped, re.IGNORECASE):
                current_section = sec_name
                if current_section not in sections:
                    sections[current_section] = []
                cleaned = re.sub(pattern, "", stripped, flags=re.IGNORECASE).strip().lstrip(":").strip()
                if cleaned:
                    sections[current_section].append(cleaned)
                matched = True
                break

        if not matched:
            if current_section not in sections:
                sections[current_section] = []
            sections[current_section].append(stripped)

    return {k: " ".join(v).strip() for k, v in sections.items()}


# ---------------------------------------------------------------------------
# FDI number extraction  (F8: __37__ -> 3.7)
# ---------------------------------------------------------------------------

_FDI_PATTERN = re.compile(r"(\d)\s*[.\-]\s*(\d)")
_FDI_UNDERSCORE = re.compile(r"_+(\d)(\d)_*")


def extract_fdi_numbers(text: str) -> list[int]:
    """Extract FDI tooth numbers from text. Returns sorted unique int list."""
    found = set()

    # Pattern "3.5", "1.6" — but NOT ICD codes "K02.2", "K04.5", not "0,05"
    for m in _FDI_PATTERN.finditer(text):
        start = m.start()
        if start > 0 and text[start - 1].isalpha():
            continue
        if start > 0 and text[start - 1].isdigit():
            continue
        quadrant, tooth = int(m.group(1)), int(m.group(2))
        if 1 <= quadrant <= 4 and 1 <= tooth <= 8:
            found.add(quadrant * 10 + tooth)

    # F8: "__37__" -> quadrant=3, tooth=7 -> 37 (NOT 17)
    for m in _FDI_UNDERSCORE.finditer(text):
        quadrant, tooth = int(m.group(1)), int(m.group(2))
        if 1 <= quadrant <= 4 and 1 <= tooth <= 8:
            found.add(quadrant * 10 + tooth)

    # Bare "зуб 16", "зуба 37"
    for m in re.finditer(r"(?:зуб[аеуов]*|позици[ияей])\s+(\d{2})\b", text, re.IGNORECASE):
        num = int(m.group(1))
        if 11 <= num <= 48 and num % 10 <= 8 and num % 10 >= 1:
            found.add(num)

    return sorted(found)


# ---------------------------------------------------------------------------
# F3: Target vs context teeth
# ---------------------------------------------------------------------------

# Patterns for CONTEXTUAL (non-target) tooth mentions
_CONTEXT_PATTERNS = [
    re.compile(r"от\s*(\d\.\d)\s*до\s*(\d\.\d)"),          # "от 4.5 до 4.7" — incision range
    re.compile(r"в\s+проекции\s+от\s*(\d\.\d)\s*до\s*(\d\.\d)"),
    re.compile(r"в\s+области\s+(\d\.\d)[,\s]+(\d\.\d)\s+зубов\s+костным", re.IGNORECASE),
    re.compile(r"забор\s+.*?в\s+области\s+(\d\.\d)"),        # bone harvest zone
]

# Patterns for TARGET tooth actions in treatment_performed
_TARGET_ACTION = re.compile(
    r"(?:удал[еёи]\w*|имплант\w*|пломб\w*|пролеч\w*|леч\w*|установл\w*|"
    r"препарирован\w*|реставрац\w*|обтурац\w*|запломбир\w*|сепарац\w*|"
    r"экстракц\w*|люксат\w*|закрыт|коронк\w*|фиксац\w*)",
    re.IGNORECASE,
)


def _get_context_fdi(treatment_text: str) -> set[int]:
    """Return set of FDI ints that are only context (not target) in treatment."""
    context = set()
    for pat in _CONTEXT_PATTERNS:
        for m in pat.finditer(treatment_text):
            for g in m.groups():
                fdi_nums = extract_fdi_numbers(g)
                context.update(fdi_nums)
    return context


def _is_target_in_treatment(fdi: int, text: str) -> bool:
    """Check if a tooth is the TARGET of an action in treatment_performed."""
    if not text:
        return False
    fdi_str = f"{fdi // 10}.{fdi % 10}"
    fdi_str2 = str(fdi)

    # Find all occurrences of the tooth number and check nearby context
    for pattern in [re.escape(fdi_str), rf"(?:зуб[аеуов]*)\s+{fdi_str2}\b"]:
        for m in re.finditer(pattern, text, re.IGNORECASE):
            start = max(0, m.start() - 80)
            end = min(len(text), m.end() + 80)
            context_window = text[start:end].lower()
            if _TARGET_ACTION.search(context_window):
                return True
    return False


def get_target_fdi(sections: dict) -> set[int]:
    """F3: Return only target teeth (not context/orientation teeth)."""
    # Primary sources: diagnosis, treatment_plan, status_localis
    primary_keys = ["diagnosis", "treatment_plan_text", "status_localis",
                    "complaints", "disease_anamnesis"]
    target = set()
    for key in primary_keys:
        text = sections.get(key, "")
        if text:
            target.update(extract_fdi_numbers(text))

    # From treatment_performed: only teeth that are ACTION targets
    treatment = sections.get("treatment_performed_text", "")
    if treatment:
        all_in_treatment = extract_fdi_numbers(treatment)
        context_fdi = _get_context_fdi(treatment)
        for fdi in all_in_treatment:
            if fdi in context_fdi and fdi not in target:
                continue
            if _is_target_in_treatment(fdi, treatment):
                target.add(fdi)

    return target


# ---------------------------------------------------------------------------
# F4: Status before/after
# ---------------------------------------------------------------------------

def determine_status_before_after(
    fdi: int, sections: dict, treatment_text: str
) -> tuple[str, str | None]:
    """F4: Return (status_before, status_after)."""
    treatment_lower = (treatment_text or "").lower()
    status_localis_lower = (sections.get("status_localis", "") or "").lower()
    diagnosis_lower = (sections.get("diagnosis", "") or "").lower()
    fdi_dot = f"{fdi // 10}.{fdi % 10}"

    # --- Determine status_before (at time of diagnosis) ---
    status_before = "present"

    # Check if described as already missing
    absent_pats = [
        f"отсутств.*{re.escape(fdi_dot)}",
        f"{re.escape(fdi_dot)}.*отсутств",
    ]
    for p in absent_pats:
        if re.search(p, diagnosis_lower) or re.search(p, status_localis_lower):
            status_before = "missing"
            break

    # If tooth is NOT in diagnosis/status_localis but IS in treatment_plan
    # as implant position -> it was already missing (edentulous site)
    diag_fdi = set(extract_fdi_numbers(sections.get("diagnosis", "") or ""))
    sl_fdi = set(extract_fdi_numbers(sections.get("status_localis", "") or ""))
    plan_text = (sections.get("treatment_plan_text", "") or "").lower()
    if fdi not in diag_fdi and fdi not in sl_fdi:
        if re.search(rf"имплантац\w*.*позици\w*.*{re.escape(fdi_dot)}", plan_text):
            status_before = "missing"
        elif re.search(rf"позици\w*.*{re.escape(fdi_dot)}", treatment_lower):
            if fdi not in sl_fdi:
                status_before = "missing"

    # Check if described as root remnant or completely destroyed
    destroy_kw = r"(?:корн|корень|разрушен\w*\s+(?:по\s*)?лностью|разрушен\w*\s+полностью)"
    if re.search(rf"{destroy_kw}.*{re.escape(fdi_dot)}", status_localis_lower):
        status_before = "root_remnant"
    if re.search(rf"{re.escape(fdi_dot)}.*{destroy_kw}", status_localis_lower):
        status_before = "root_remnant"
    # Also check per-tooth condition from split_status_localis hint
    if re.search(r"разрушен.*полностью|разрушен.*по\s*лностью", (sections.get("_condition_hint", {}).get(str(fdi), "") or "").lower()):
        status_before = "root_remnant"

    # Check if the tooth was an existing implant with problems (periimplantitis)
    if re.search(rf"(?:периимплант|имплант\w*.*проблем).*{re.escape(fdi_dot)}", diagnosis_lower):
        status_before = "implant"
    if re.search(rf"имплант.*{re.escape(fdi_dot)}", status_localis_lower) and "удал" not in treatment_lower:
        status_before = "implant"

    # --- Determine status_after (result of this visit) ---
    status_after = None  # default: no procedure done

    # Check if implant was placed FOR THIS SPECIFIC TOOTH
    # Must find "имплантат в позиции X.Y" or "X.Y ... имплантат установлен" nearby
    implant_pats = [
        rf"имплантат\w*\s+(?:в\s+)?позици\w*[\s:]+(?:[\w\s]{{0,30}})?{re.escape(fdi_dot)}",
        rf"позици\w*[\s:]+(?:[\w\s]{{0,20}})?{re.escape(fdi_dot)}[\s\w]{{0,40}}(?:straumann|осстем|osstem|astra)",
        rf"{re.escape(fdi_dot)}\s+(?:установлен|straumann|осстем|osstem)",
        rf"установлен\w*\s+[\w\s]{{0,30}}имплантат\w*\s+[\w\s:]*{re.escape(fdi_dot)}",
        rf"{re.escape(fdi_dot)}\s+(?:зуб\w*\s+)?[«\"]?(?:straumann|осстем|osstem)",
    ]
    implanted = any(re.search(p, treatment_lower) for p in implant_pats)

    # Check if tooth was extracted
    extract_pats = [
        rf"зуб.*{re.escape(fdi_dot)}.*удал",
        rf"удал.*{re.escape(fdi_dot)}",
        rf"{re.escape(fdi_dot)}.*удал",
    ]
    extracted = any(re.search(p, treatment_lower) for p in extract_pats)

    if implanted:
        status_after = "implant"
    elif extracted:
        status_after = "missing"

    # Check if restored (filling, crown)
    restore_pats = [
        rf"пломб.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*пломб",
        rf"реставрац.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*реставрац",
        rf"восстановлен.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*восстановлен",
    ]
    if any(re.search(p, treatment_lower) for p in restore_pats):
        status_after = "restored"

    # Check if temporary restoration
    temp_pats = [
        rf"временн.*пломб.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*временн.*пломб",
        rf"кальсепт.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*кальсепт",
        rf"метапекс.*{re.escape(fdi_dot)}|{re.escape(fdi_dot)}.*метапекс",
    ]
    if any(re.search(p, treatment_lower) for p in temp_pats):
        status_after = "temporary_restoration"

    # General: if treatment was performed on this tooth and no specific outcome detected
    if status_after is None and _is_target_in_treatment(fdi, treatment_text):
        # Check for endo with temp filling at end of text
        if re.search(r"закрыт.*временн|временн.*пломб", treatment_lower):
            status_after = "temporary_restoration"

    return status_before, status_after


# ---------------------------------------------------------------------------
# F7: Status localis per-tooth splitting
# ---------------------------------------------------------------------------

def split_status_localis(text: str, fdi_list: list[int]) -> dict[int, str]:
    """F7: Split status localis text into per-tooth fragments."""
    if not text or not fdi_list:
        return {}

    result = {}

    # Build a list of (position, fdi) for each tooth mention
    mentions = []
    for fdi in fdi_list:
        fdi_dot = f"{fdi // 10}.{fdi % 10}"
        fdi_bare = str(fdi)
        # Find "X.Y" or "зуб XX"
        for m in re.finditer(re.escape(fdi_dot), text):
            mentions.append((m.start(), fdi))
        for m in re.finditer(rf"(?:зуб[аеуов]*)\s+{fdi_bare}\b", text, re.IGNORECASE):
            mentions.append((m.start(), fdi))

    if not mentions:
        # No per-tooth mentions; all teeth get the full text
        for fdi in fdi_list:
            result[fdi] = text
        return result

    # Sort by position
    mentions.sort(key=lambda x: x[0])

    # For each mention, take text from this mention to the next
    for i, (pos, fdi) in enumerate(mentions):
        if i + 1 < len(mentions):
            end = mentions[i + 1][0]
        else:
            end = len(text)
        fragment = text[pos:end].strip().rstrip(",").rstrip(".").strip()
        # Clean: remove leading "зуб X.Y" prefix
        fdi_dot = f"{fdi // 10}.{fdi % 10}"
        fragment = re.sub(rf"^(?:зуб[аеуов]*\s+)?\d\.\d\s*[-:—]?\s*", "", fragment, flags=re.IGNORECASE).strip()
        if fragment:
            result[fdi] = fragment

    return result


# ---------------------------------------------------------------------------
# F5: Per-tooth treatment extraction
# ---------------------------------------------------------------------------

def extract_per_tooth_treatment(treatment_text: str, fdi: int) -> str | None:
    """F5: Extract treatment fragment specific to one tooth."""
    if not treatment_text:
        return None

    fdi_dot = f"{fdi // 10}.{fdi % 10}"
    fdi_bare = str(fdi)

    # Find sentences/clauses that mention this tooth
    # Split on sentence boundaries
    sentences = re.split(r"(?<=[.!])\s+", treatment_text)
    relevant = []
    for s in sentences:
        if fdi_dot in s or re.search(rf"(?:зуб[аеуов]*)\s+{fdi_bare}\b", s, re.IGNORECASE):
            relevant.append(s.strip())

    if relevant:
        return " ".join(relevant)
    return None


# ---------------------------------------------------------------------------
# F6: Materials extraction — expanded
# ---------------------------------------------------------------------------

def extract_materials(treatment_text: str, anesthesia_text: str, fdi: int) -> list[str] | None:
    """F6: Extract all materials including implants, anesthetics, endo materials."""
    materials = []
    text = treatment_text or ""
    text_lower = text.lower()
    fdi_dot = f"{fdi // 10}.{fdi % 10}"

    # Implants — extract system, model, size (F6 priority)
    # Patterns: "Straumann BLT RC 4,1x8", "Осстем ТСIII 4,5x10 mm"
    implant_patterns = [
        # "Straumann BLT RC 4,1x8 мм" or "«Straumann BLT RC» 4,1x8"
        re.compile(r"[«\"]?(Straumann[\s\w»«]+?)[\s»\"]*?([\d][,.][\d]+\s*[×xх]\s*[\d,.]+\s*(?:мм|mm)?)", re.IGNORECASE),
        re.compile(r"[«\"]?(Osstem[\s\w»«]+?)[\s»\"]*?([\d][,.][\d]+\s*[×xх]\s*[\d,.]+\s*(?:мм|mm)?)", re.IGNORECASE),
        re.compile(r"[«\"]?(Осстем[\s\w»«]+?)[\s»\"]*?([\d][,.][\d]+\s*[×xх]\s*[\d,.]+\s*(?:мм|mm)?)", re.IGNORECASE),
        re.compile(r"[«\"]?(Astra\s+Tech[\s\w»«]+?)[\s»\"]*?([\d][,.][\d]+\s*[×xх]\s*[\d,.]+\s*(?:мм|mm)?)", re.IGNORECASE),
    ]
    for pat in implant_patterns:
        for m in pat.finditer(text):
            name = m.group(1).strip().rstrip("»\"« ")
            size = m.group(2).strip() if m.lastindex >= 2 else ""
            val = f"{name} {size}".strip()
            if val and val not in materials:
                materials.append(val)

    # Bone graft
    if "bio-oss" in text_lower or "bio oss" in text_lower:
        m = re.search(r"(Bio-?Oss\s*\w*\s*[\d,.]+\s*g?)", text, re.IGNORECASE)
        materials.append(m.group(1) if m else "Bio-Oss")

    # Membrane
    if "biogide" in text_lower or "bio-gide" in text_lower:
        m = re.search(r"(BioGide\s*[\d×xх]*\s*(?:mm|мм)?)", text, re.IGNORECASE)
        materials.append(m.group(1).strip() if m else "BioGide")

    # Suture
    suture_m = re.search(r"((?:Prolene|Monocryl|Vicryl)\s+\d+[/-]?\d*)", text, re.IGNORECASE)
    if suture_m:
        materials.append(suture_m.group(1))

    # Composite
    composite_m = re.search(r"(Estelite\s+\w+\s+\w+|Filtek\s+\w+)", text, re.IGNORECASE)
    if composite_m:
        materials.append(composite_m.group(1))

    # Glass-ionomer
    if "ионосит" in text_lower or "ionosit" in text_lower:
        materials.append("Ионосит")

    # F6: Anesthetic
    if anesthesia_text:
        anest_m = re.search(
            r"(Sol[.\s]*\w+\s+[\d,.%]+\s*(?:ml|мл)?|"
            r"Ультракаин[а-я]*\s+\w+\s*[\d:,.]+\s*[-–]\s*[\d,.]+\s*(?:мл)?|"
            r"Бензокаин\s+[\d,.]+\s*%\s*[-–]?\s*гель)",
            anesthesia_text, re.IGNORECASE,
        )
        if anest_m:
            materials.append(anest_m.group(1).strip())
        elif anesthesia_text.strip():
            materials.append(anesthesia_text.strip())

    # F6: Endo materials
    if "гипохлорит" in text_lower:
        m = re.search(r"([\d,.]+%\s*(?:раствором?\s*)?гипохлорит[а-я\s]*)", text_lower)
        if m:
            materials.append(m.group(1).strip())
        else:
            materials.append("гипохлорит натрия")

    if "кальсепт" in text_lower and "Кальсепт" not in materials:
        materials.append("Кальсепт")
    if "метапекс" in text_lower and "Метапекс" not in materials:
        materials.append("Метапекс")
    if "эдта" in text_lower.replace("э д т а", "эдта"):
        materials.append("ЭДТА")

    return materials if materials else None


# ---------------------------------------------------------------------------
# Endo details extraction
# ---------------------------------------------------------------------------

def extract_endo_details(text: str, fdi: int) -> dict | None:
    if not text:
        return None
    text_lower = text.lower()

    endo_markers = ["корнев", "канал", "эндодонтическ", "пульп", "гуттаперч",
                    "обтурац", "коффердам", "гипохлорит", "эдта", "метапекс", "кальсепт"]
    if not any(m in text_lower for m in endo_markers):
        return None

    fdi_dot = f"{fdi // 10}.{fdi % 10}"
    fdi_bare = str(fdi)
    # Check if tooth is mentioned (loosely)
    tooth_present = (
        fdi_dot in text
        or f"зуб {fdi_bare}" in text_lower
        or f"зуба {fdi_bare}" in text_lower
        or f"{fdi_bare} зуб" in text_lower
    )
    if not tooth_present:
        return None

    details = {}

    canal_m = re.search(r"(\d)\s*корнев[ыхой]*\s*канал", text_lower)
    if canal_m:
        details["canals_found"] = int(canal_m.group(1))

    if "гипохлорит" in text_lower:
        irr_m = re.search(r"([\d,.]+)%\s*(?:раствором?\s*)?гипохлорит", text_lower)
        details["irrigation_solution"] = f"гипохлорит натрия {irr_m.group(1)}%" if irr_m else "гипохлорит натрия"

    if "гуттаперч" in text_lower:
        details["obturation_method"] = "гуттаперчевые штифты"
    if "латеральн" in text_lower:
        details["obturation_method"] = "латеральная конденсация"

    for tmp in ["метапекс", "кальсепт", "временн"]:
        if tmp in text_lower:
            details["temporary_restoration"] = {"метапекс": "Метапекс", "кальсепт": "Кальсепт"}.get(tmp, "временная пломба")
            break

    return details if details else None


# ---------------------------------------------------------------------------
# Prescription parsing (unchanged)
# ---------------------------------------------------------------------------

def parse_prescriptions(text: str) -> list[dict]:
    if not text:
        return []

    prescriptions = []
    parts = re.split(r"(?=\b[А-ЯA-Z][\w\-]*\s*\()", text)

    for part in parts:
        part = part.strip()
        if not part:
            continue

        m = re.match(r"([\w\-]+)\s*\(([^)]+)\)\s*(.*)", part, re.DOTALL)
        if not m:
            continue

        drug = m.group(1).strip()
        dosage = m.group(2).strip()
        instructions = m.group(3).strip()

        if drug.lower() in ("раствор", "гель", "крем"):
            drug = f"{drug} {dosage}"
            dosage = None

        rx = {"drug": drug}
        if dosage:
            rx["dosage"] = dosage

        freq_m = re.search(r"(\d+\s*раз[аы]?\s*в\s*день)", instructions)
        if freq_m:
            rx["frequency"] = freq_m.group(1).strip()
        if "перед сном" in instructions:
            rx["frequency"] = "перед сном"

        dur_m = re.search(r"(\d+)\s*дн[еяй]+", instructions)
        if dur_m:
            rx["duration"] = f"{dur_m.group(1)} дней"

        bath_m = re.search(r"ротовые\s*ванночки\s*(\d+[-\u2013]\d+)\s*раз\s*в\s*день\s*(\d+)\s*дн", instructions)
        if bath_m:
            rx["frequency"] = f"ротовые ванночки {bath_m.group(1)} раз в день"
            rx["duration"] = f"{bath_m.group(2)} дней"

        prescriptions.append(rx)

    return prescriptions


# ---------------------------------------------------------------------------
# Diagnosis parsing
# ---------------------------------------------------------------------------

_ICD_PATTERN = re.compile(r"([A-ZА-Я]\d{2}(?:\.\d{1,2})?)")


def parse_diagnosis(text: str) -> tuple[str | None, list[dict]]:
    if not text:
        return None, []

    full_text = text.strip()
    consent_idx = full_text.find("С предварительным планом")
    if consent_idx > 0:
        full_text = full_text[:consent_idx].strip()

    tooth_diags = []
    fdi_numbers = extract_fdi_numbers(full_text)
    icd_codes = _ICD_PATTERN.findall(full_text)

    if fdi_numbers and icd_codes:
        diag_body = full_text.split("Основной:")[-1].strip() if "Основной:" in full_text else full_text
        for fdi in fdi_numbers:
            tooth_diags.append({
                "fdi": fdi,
                "icd": icd_codes[0],
                "text": diag_body,
            })

    return full_text, tooth_diags


# ---------------------------------------------------------------------------
# Treatment plan parsing
# ---------------------------------------------------------------------------

def parse_treatment_plan(text: str) -> list[dict]:
    if not text:
        return []

    text_lower = text.lower()
    category = "other"
    if "имплантац" in text_lower:
        category = "implantation"
    elif "удален" in text_lower:
        category = "surgery"
    elif "эндодонтическ" in text_lower or ("лечени" in text_lower and "канал" in text_lower):
        category = "endodontics"
    elif "протезирован" in text_lower or "коронк" in text_lower:
        category = "prosthetics"
    elif "гигиен" in text_lower:
        category = "hygiene"
    elif any(w in text_lower for w in ["лечен", "пломб", "реставрац", "санац", "кариес"]):
        category = "therapy"

    fdi_numbers = extract_fdi_numbers(text)

    return [{
        "step": 1,
        "description": text,
        "teeth_involved": fdi_numbers if fdi_numbers else None,
        "category": category,
        "timeframe": None,
    }]


# ---------------------------------------------------------------------------
# Build teeth array (integrates F1-F8)
# ---------------------------------------------------------------------------

def build_teeth(sections: dict) -> list[dict]:
    # F3: Get only target teeth
    target_fdi = get_target_fdi(sections)

    if not target_fdi:
        return []

    _, tooth_diags = parse_diagnosis(sections.get("diagnosis", ""))
    diag_by_fdi = {d["fdi"]: d for d in tooth_diags}

    treatment_text = sections.get("treatment_performed_text", "")
    anesthesia_text = sections.get("anesthesia", "")
    status_localis_text = sections.get("status_localis", "")

    # F7: Split status localis per tooth
    sl_per_tooth = split_status_localis(status_localis_text, sorted(target_fdi))

    teeth = []
    for fdi in sorted(target_fdi):
        # F4: status_before / status_after
        status_before, status_after = determine_status_before_after(fdi, sections, treatment_text)
        diag_info = diag_by_fdi.get(fdi)

        # F5: Per-tooth treatment
        per_tooth_treatment = extract_per_tooth_treatment(treatment_text, fdi)

        # F7: Per-tooth condition
        condition = sl_per_tooth.get(fdi)

        tooth = {
            "fdi_number": fdi,                        # int for pipeline compat
            "fdi_label": fdi_int_to_str(fdi),         # "4.6" for display
            "status_before": status_before,           # F4
            "status_after": status_after,             # F4
            "condition": condition,                    # F7
            "diagnosis": diag_info["text"] if diag_info else None,
            "treatment_performed": per_tooth_treatment,  # F5
            "anesthesia": anesthesia_text if anesthesia_text else None,
            "endo_details": extract_endo_details(treatment_text, fdi),
            "materials": extract_materials(treatment_text, anesthesia_text, fdi),  # F6
            "notes": None,
        }
        teeth.append(tooth)

    return teeth


# ---------------------------------------------------------------------------
# Anonymization
# ---------------------------------------------------------------------------

def anonymize_header(sections: dict) -> dict:
    header = sections.get("header", "")
    meta = {}
    doc_m = re.search(r"\(([А-ЯЁ][\w\s.]+)\)", header)
    if doc_m:
        meta["doctor"] = doc_m.group(1).strip()
    date_m = re.search(r"Дата\s+приема\s+(\d{2}\.\d{2}\.\d{4})", header)
    if date_m:
        meta["visit_date"] = date_m.group(1)
    visit_m = re.search(r"Прием\s+врача[^\n(]+", header)
    if visit_m:
        meta["visit_type"] = visit_m.group(0).strip()
    return meta


# ---------------------------------------------------------------------------
# Main protocol -> JSON conversion
# ---------------------------------------------------------------------------

def protocol_to_json(text: str, source_file: str) -> dict:
    sections = parse_sections(text)
    meta = anonymize_header(sections)
    patient_id = _next_patient_id()

    diag_text, _ = parse_diagnosis(sections.get("diagnosis", ""))

    result = {
        "complaints": sections.get("complaints") or None,
        "general_condition": sections.get("general_condition") or None,
        "life_anamnesis": sections.get("life_anamnesis") or None,
        "allergy_anamnesis": sections.get("allergy_anamnesis") or None,
        "disease_anamnesis": sections.get("disease_anamnesis") or None,
        "status_localis": {
            "mucosa": sections.get("oral_exam") or None,
            "periodontal_status": sections.get("status_localis") or None,
            "occlusion": sections.get("occlusion") or None,
            "other": None,
        },
        "teeth": build_teeth(sections),
        "diagnosis_summary": diag_text,
        "treatment_plan": parse_treatment_plan(sections.get("treatment_plan_text", "")),
        "treatment_performed_summary": sections.get("treatment_performed_text") or None,  # F10
        "recommendations": sections.get("recommendations") or None,
        "prescriptions": parse_prescriptions(sections.get("special_notes", "")),
        "next_visit": sections.get("next_visit") or None,
    }

    if result["next_visit"]:
        date_m = re.search(r"\d{2}\.\d{2}\.\d{4}", result["next_visit"])
        if date_m:
            result["next_visit"] = date_m.group(0)

    # F9: Raw sections for debugging
    result["_raw_sections"] = {
        "complaints": sections.get("complaints"),
        "status_localis": sections.get("status_localis"),
        "treatment_performed": sections.get("treatment_performed_text"),
        "diagnosis": sections.get("diagnosis"),
        "special_notes": sections.get("special_notes"),
        "anesthesia": sections.get("anesthesia"),
        "treatment_plan": sections.get("treatment_plan_text"),
    }

    result["_parser_meta"] = {
        "source_file_hash": f"proto_{abs(hash(source_file)) % 10**8:08d}",
        "patient_id": patient_id,
        "doctor": meta.get("doctor"),
        "visit_date": meta.get("visit_date"),
        "visit_type": meta.get("visit_type"),
        "category": _infer_category(source_file, sections),
    }

    return result


def _infer_category(source_file: str, sections: dict) -> str:
    path_lower = source_file.lower()
    if "хирург" in path_lower or "удален" in path_lower or "импланта" in path_lower:
        return "surgery"
    if "терапи" in path_lower or "кариес" in path_lower or "эндо" in path_lower or "гигиен" in path_lower or "перелечив" in path_lower:
        return "therapy"
    if "консульт" in path_lower:
        return "consultation"
    if "ортопед" in path_lower or "фиксац" in path_lower or "коронк" in path_lower:
        return "prosthetics"

    treatment = (sections.get("treatment_performed_text", "") or "").lower()
    if "имплант" in treatment or "удал" in treatment:
        return "surgery"
    if "пломб" in treatment or "канал" in treatment or "реставрац" in treatment:
        return "therapy"
    if "консультац" in treatment or treatment == "проведена консультация":
        return "consultation"
    if "коронк" in treatment or "слепк" in treatment:
        return "prosthetics"

    return "unknown"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def process_file(path: Path) -> dict | None:
    try:
        text = extract_text(path)
        if not text or len(text) < 50:
            logger.warning("Empty or too short: %s", path)
            return None
        try:
            rel = str(path.relative_to(PROJECT_ROOT))
        except ValueError:
            rel = path.name
        result = protocol_to_json(text, rel)
        return result
    except Exception as e:
        logger.error("Failed to parse %s: %s", path, e, exc_info=True)
        return None


def main():
    if len(sys.argv) < 2:
        print(f"Usage: {sys.argv[0]} <path_to_file_or_directory>")
        sys.exit(1)

    target = Path(sys.argv[1])
    if not target.exists():
        target = PROJECT_ROOT / sys.argv[1]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    files: list[Path] = []
    if target.is_file():
        files = [target]
    elif target.is_dir():
        files = sorted(
            p for p in target.rglob("*")
            if p.suffix.lower() in (".pdf", ".docx") and not p.name.startswith("~")
        )
    else:
        print(f"Not found: {target}")
        sys.exit(1)

    logger.info("Found %d files to process", len(files))

    results = []
    errors = []
    total_teeth = 0
    total_rx = 0

    for f in files:
        logger.info("Processing: %s", f.name)
        result = process_file(f)
        if result:
            cat = result['_parser_meta']['category']
            out_name = f"{result['_parser_meta']['patient_id']}_{cat}.json"
            out_path = OUTPUT_DIR / out_name
            with open(out_path, "w", encoding="utf-8") as fout:
                json.dump(result, fout, ensure_ascii=False, indent=2)

            n_teeth = len(result.get("teeth", []))
            n_rx = len(result.get("prescriptions", []))
            total_teeth += n_teeth
            total_rx += n_rx

            results.append({
                "file": f.name,
                "patient_id": result["_parser_meta"]["patient_id"],
                "category": result["_parser_meta"]["category"],
                "teeth": n_teeth,
                "prescriptions": n_rx,
                "diagnosis": result.get("diagnosis_summary", "")[:80] if result.get("diagnosis_summary") else None,
                "output": str(out_path.name),
                "status": "OK",
            })
            logger.info("  -> %d teeth, %d Rx, saved: %s", n_teeth, n_rx, out_path.name)
        else:
            errors.append(f.name)
            results.append({"file": f.name, "status": "ERROR"})

    print("\n" + "=" * 80)
    print("MIS PROTOCOL PARSER v1.1 — SUMMARY")
    print("=" * 80)
    print(f"Files processed: {len(files)}")
    print(f"  OK:    {len(files) - len(errors)}")
    print(f"  Error: {len(errors)}")
    print(f"Total teeth extracted: {total_teeth}")
    print(f"Total prescriptions:   {total_rx}")
    print("-" * 80)
    print(f"{'File':<45} {'Cat':>12} {'Teeth':>5} {'Rx':>3} {'Status':>6}")
    print("-" * 80)
    for r in results:
        if r["status"] == "OK":
            print(f"{r['file']:<45} {r['category']:>12} {r['teeth']:>5} {r['prescriptions']:>3} {'OK':>6}")
        else:
            print(f"{r['file']:<45} {'':>12} {'':>5} {'':>3} {'ERROR':>6}")
    print("=" * 80)
    print(f"Output saved to: {OUTPUT_DIR}/")

    if errors:
        print(f"\nErrors: {errors}")

    summary_path = OUTPUT_DIR / "_summary.json"
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
