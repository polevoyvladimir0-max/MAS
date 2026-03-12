"""Task 4: Apply deterministic business rules to draft_json.

2-stage validation:
  Stage 1 (always): deterministic hard_rules + existing structural rules
  Stage 2 (when ENABLE_VALIDATOR=1): LLM-based clinical validator (GemmaLLMProvider)

Set ENABLE_VALIDATOR=1 and LLM_PROVIDER=gemma to activate LLM validation.
"""

import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from workers.celery_app import celery_app
from workers.tasks.helpers import get_sync_session, run_async, update_job_error, update_job_status

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load_validator_prompt() -> str:
    path = _PROMPTS_DIR / "validator_gemma3_4b_it.md"
    if not path.exists():
        logger.warning("Validator prompt not found at %s, using fallback", path)
        return (
            "You are a clinical validator. "
            "Return a JSON array of validation flags for the clinical note. "
            "Return [] if no issues."
        )
    return path.read_text(encoding="utf-8").strip()


# ── FDI extraction helpers ───────────────────────────────────────────────────


def _extract_fdi_from_transcript(transcript_text: str | None) -> set[int]:
    """Extract integer FDI numbers mentioned in post-processed transcript.

    Post-processor already converted "3,5" → "3.5", so we look for
    patterns like "3.5", "1.7" in dental context.

    Returns set of integer FDI numbers (e.g., {35, 37, 17}).
    """
    if not transcript_text:
        return set()

    # Match N.N where N is 1-4 and N is 1-8 (valid FDI quadrant.tooth)
    pattern = r"(?<!\d)([1-4])\.([1-8])(?!\d)"
    fdi_set = set()
    for match in re.finditer(pattern, transcript_text):
        quadrant = int(match.group(1))
        tooth = int(match.group(2))
        fdi_set.add(quadrant * 10 + tooth)

    return fdi_set


def _extract_fdi_from_draft(draft_json: dict | None) -> set[int]:
    """Extract FDI numbers from draft_json teeth array."""
    if not draft_json:
        return set()
    teeth = draft_json.get("teeth", [])
    return {t.get("fdi_number") for t in teeth if t.get("fdi_number")}


# ── Validation rules ────────────────────────────────────────────────────────


def _validate_tooth_status_consistency(draft_json: dict) -> list[str]:
    """Зуб missing + endo_details = конфликт. missing + treatment_performed допустимо (удаление)."""
    warnings = []
    for tooth in draft_json.get("teeth", []):
        fdi = tooth.get("fdi_number")
        status = tooth.get("status")
        endo = tooth.get("endo_details")
        if status == "missing" and isinstance(endo, dict) and endo:
            warnings.append(f"tooth_{fdi}_status_conflict: зуб {fdi} отсутствует, но указаны детали эндо")
    return warnings


def _validate_treatment_plan_refs(draft_json: dict) -> list[str]:
    """План ссылается на зуб, которого нет в teeth[]."""
    warnings = []
    known_fdi = {t.get("fdi_number") for t in draft_json.get("teeth", []) if t.get("fdi_number")}
    for step in (draft_json.get("treatment_plan") or []):
        for fdi in (step.get("teeth_involved") or []):
            if fdi not in known_fdi:
                warnings.append(f"plan_unknown_tooth_{fdi}: план ссылается на зуб {fdi}, которого нет в teeth[]")
    return warnings


def _validate_fdi_range(draft_json: dict) -> list[str]:
    """Все FDI числа валидны (квадрант 1-4, зуб 1-8)."""
    warnings = []
    for tooth in draft_json.get("teeth", []):
        fdi = tooth.get("fdi_number")
        if fdi is None:
            warnings.append("tooth_no_fdi: зуб без fdi_number")
            continue
        q, t = fdi // 10, fdi % 10
        if q < 1 or q > 4:
            warnings.append(f"tooth_{fdi}_invalid_quadrant: квадрант {q}")
        if t < 1 or t > 8:
            warnings.append(f"tooth_{fdi}_invalid_tooth: номер {t}")
    return warnings


def _validate_prescriptions(draft_json: dict) -> list[str]:
    """Назначения должны содержать название препарата."""
    warnings = []
    for rx in (draft_json.get("prescriptions") or []):
        if not rx.get("drug"):
            warnings.append("prescription_no_drug: назначение без названия препарата")
    return warnings


# ICD-10 стоматология: буква (латинская или кириллическая К) + 2 цифры + опционально .цифра(ы)
_ICD10_PATTERN = re.compile(r'[KК]\d{2}(?:\.\d{1,2})?', re.IGNORECASE)
# Строгий формат: только латинская K + 2 цифры + точка + 1-2 цифры
_ICD10_STRICT = re.compile(r'^K\d{2}\.\d{1,2}$')


def _validate_icd10_codes(draft_json: dict) -> list[str]:
    """Soft validation: если в тексте есть что-то похожее на ICD-10, проверить формат.

    Проверяет:
    - diagnosis_summary
    - teeth[].diagnosis

    НЕ блокирует: только warning. Врач мог не диктовать код, LLM мог выдумать.
    """
    warnings = []

    # Проверить diagnosis_summary
    summary = draft_json.get("diagnosis_summary") or ""
    for match in _ICD10_PATTERN.finditer(summary):
        code = match.group()
        # Нормализовать кириллическую К → латинскую K
        normalized = code.replace('К', 'K').replace('к', 'K')
        if not _ICD10_STRICT.match(normalized):
            warnings.append(
                f"icd10_format: '{code}' в diagnosis_summary — неполный формат МКБ-10 (ожидается K##.#)"
            )

    # Проверить teeth[].diagnosis
    for tooth in draft_json.get("teeth", []):
        fdi = tooth.get("fdi_number", "?")
        diag = tooth.get("diagnosis") or ""
        for match in _ICD10_PATTERN.finditer(diag):
            code = match.group()
            normalized = code.replace('К', 'K').replace('к', 'K')
            if not _ICD10_STRICT.match(normalized):
                warnings.append(
                    f"icd10_format_tooth_{fdi}: '{code}' — неполный формат МКБ-10 (ожидается K##.#)"
                )

    return warnings


def validate_clinical_rules(
    draft: dict,
    transcript_text: str | None = None,
    job_id: str | None = None,
) -> list[dict]:
    """Deterministic rules. Returns list of warnings."""
    warnings = []

    for tooth in draft.get("teeth", []):
        endo = tooth.get("endo_details")
        fdi = tooth.get("fdi_number", "?")

        # Guard: endo_details must be a dict (LLM may produce True, string, etc.)
        if endo and not isinstance(endo, dict):
            endo = None

        if endo and (endo.get("canals_found") or 0) > 0:
            diagnosis = (tooth.get("diagnosis") or "").lower()
            if "пульпит" not in diagnosis and "периодонтит" not in diagnosis:
                warnings.append({
                    "field": f"teeth[fdi={fdi}].diagnosis",
                    "rule": "endo_requires_diagnosis",
                    "message": (
                        f"Зуб {fdi}: найдены каналы ({endo['canals_found']}), "
                        f"но диагноз не содержит 'Пульпит' или 'Периодонтит'."
                    ),
                    "severity": "warning",
                })

        if endo and endo.get("irrigation_used") and not tooth.get("materials"):
            warnings.append({
                "field": f"teeth[fdi={fdi}].materials",
                "rule": "irrigation_needs_material",
                "message": f"Зуб {fdi}: указана ирригация, но не указан материал.",
                "severity": "info",
            })

    # FDI coverage check: all FDI from transcript must be in draft_json
    if transcript_text:
        transcript_fdi = _extract_fdi_from_transcript(transcript_text)
        draft_fdi = _extract_fdi_from_draft(draft)
        missing_from_draft = transcript_fdi - draft_fdi

        if missing_from_draft:
            missing_str = ", ".join(str(f) for f in sorted(missing_from_draft))
            warnings.append({
                "field": "teeth",
                "rule": "fdi_coverage",
                "message": f"Зубы из транскрипта отсутствуют в draft_json: {missing_str}",
                "severity": "warning",
            })
            logger.warning(
                "[job=%s] FDI coverage gap: transcript mentions %s but draft_json only has %s",
                job_id,
                sorted(transcript_fdi),
                sorted(draft_fdi),
            )

    # Extended validation rules (dental clinical card v2)
    for msg in _validate_tooth_status_consistency(draft):
        rule = msg.split(":")[0]
        warnings.append({"field": "teeth", "rule": rule, "message": msg.split(": ", 1)[1], "severity": "warning"})

    for msg in _validate_treatment_plan_refs(draft):
        rule = msg.split(":")[0]
        warnings.append({"field": "treatment_plan", "rule": rule, "message": msg.split(": ", 1)[1], "severity": "warning"})

    for msg in _validate_fdi_range(draft):
        rule = msg.split(":")[0]
        warnings.append({"field": "teeth", "rule": rule, "message": msg.split(": ", 1)[1], "severity": "error"})

    for msg in _validate_prescriptions(draft):
        rule = msg.split(":")[0]
        warnings.append({"field": "prescriptions", "rule": rule, "message": msg.split(": ", 1)[1], "severity": "warning"})

    for msg in _validate_icd10_codes(draft):
        rule = msg.split(":")[0]
        warnings.append({"field": "diagnosis", "rule": rule, "message": msg.split(": ", 1)[1], "severity": "warning"})

    return warnings


@celery_app.task(bind=True, name="tasks.validate_rules", max_retries=0)
def task_validate_rules(self, _prev_result: dict | None, job_id: str, note_id: str) -> dict:
    """Apply deterministic business rules + optional LLM validator to draft_json.

    Stage 1: Always runs — structural rules + patient-profile hard rules.
    Stage 2: Runs when ENABLE_VALIDATOR=1 — LLM clinical validator (GemmaLLMProvider).
    """
    session = get_sync_session()
    try:
        update_job_status(session, job_id, "validating", step="validate")

        from app.models.clinical_note import ClinicalNote
        from app.models.encounter import Encounter
        from app.models.pipeline_job import PipelineJob

        job = session.get(PipelineJob, job_id)
        encounter_id = str(job.encounter_id) if job else "?"

        note = session.get(ClinicalNote, note_id)
        if note is None:
            raise ValueError(f"ClinicalNote {note_id} not found")

        draft = note.draft_json or {}
        transcript_text = note.transcript_text or ""

        # ── Stage 1a: Legacy structural rules ────────────────────────────
        structural_warnings = validate_clinical_rules(
            draft,
            transcript_text=transcript_text,
            job_id=job_id,
        )

        # ── Stage 1b: Hard rules (patient-profile aware) ──────────────────
        hard_flags = _run_hard_rules(draft, job_id=job_id, transcript_text=transcript_text)

        # Merge: hard_flags first (they are richer), then structural (de-duplicated by rule code)
        # Legacy structural warnings are normalized to the new ValidationFlag format.
        all_warnings = list(hard_flags)
        existing_codes = {f.get("code") for f in all_warnings}
        _SEV_MAP = {"warning": "MEDIUM", "error": "HIGH", "info": "INFO"}
        for w in structural_warnings:
            rule_code = w.get("rule") or w.get("code")
            if rule_code in existing_codes:
                continue  # already covered by a hard rule
            # Normalize legacy format → new ValidationFlag-compatible format
            normalized = {
                "severity": _SEV_MAP.get(str(w.get("severity", "warning")).lower(), "MEDIUM"),
                "code": rule_code,
                "message": w.get("message", ""),
                "evidence": w.get("field"),
                "suggestion": None,
                "requires_confirmation": False,
                "source": "hard_rule",
            }
            all_warnings.append(normalized)

        # ── Stage 2: LLM validator (optional) ────────────────────────────
        enable_validator = os.environ.get("ENABLE_VALIDATOR", "0").strip() == "1"
        llm_flags: list[dict] = []

        if enable_validator:
            llm_flags = _run_llm_validator(draft, transcript_text, job_id=job_id)
            # Append LLM flags (don't deduplicate — they may add context)
            all_warnings.extend(llm_flags)

        # ── Persist ───────────────────────────────────────────────────────
        note.validation_warnings = all_warnings
        note.status = "draft_ready"

        encounter = session.get(Encounter, str(note.encounter_id))
        if encounter:
            encounter.status = "draft_ready"

        if job is None:
            job = session.get(PipelineJob, job_id)
        if job:
            job.status = "done"
            job.current_step = None
            job.completed_at = datetime.now(timezone.utc)

        session.commit()

        logger.info(
            "[job=%s enc=%s] Validation complete: structural=%d, hard=%d, llm=%d, total=%d",
            job_id, encounter_id,
            len(structural_warnings), len(hard_flags), len(llm_flags), len(all_warnings),
        )
        return {
            "job_id": job_id,
            "warnings_count": len(all_warnings),
            "hard_flags": len(hard_flags),
            "llm_flags": len(llm_flags),
        }

    except Exception as exc:
        update_job_error(session, job_id, "validate", str(exc))
        raise
    finally:
        session.close()


def _run_hard_rules(
    draft: dict,
    job_id: str | None = None,
    transcript_text: str | None = None,
) -> list[dict]:
    """Run patient-profile-aware hard rules against draft_json.

    transcript_text is passed as a fallback to PatientProfile so conditions
    mentioned in the transcript but missed by the LLM extractor are still caught.
    """
    try:
        from workers.schemas.patient_profile import PatientProfile
        from workers.validators.hard_rules import run_all_rules

        profile = PatientProfile.from_draft_json(draft, transcript_text=transcript_text)
        flags = run_all_rules(draft, profile)
        logger.info("[job=%s] Hard rules: %d flags", job_id, len(flags))
        return flags
    except Exception as exc:
        logger.error("[job=%s] Hard rules failed: %s", job_id, exc, exc_info=True)
        return []


def _run_llm_validator(draft: dict, transcript: str, job_id: str | None = None) -> list[dict]:
    """Run LLM-based clinical validator. Returns list of flag dicts."""
    try:
        from workers.providers import get_llm_provider
        from workers.schemas.patient_profile import PatientProfile

        profile = PatientProfile.from_draft_json(draft, transcript_text=transcript)
        system_prompt = _load_validator_prompt()
        llm_provider = get_llm_provider()

        result = run_async(
            llm_provider.validate_clinical_json(
                draft_json=draft,
                patient_profile=profile.to_dict(),
                transcript=transcript,
                system_prompt=system_prompt,
            )
        )
        logger.info("[job=%s] LLM validator: %d flags, model=%s", job_id, len(result.flags), result.model_name)
        return result.flags
    except Exception as exc:
        logger.error("[job=%s] LLM validator failed: %s", job_id, exc, exc_info=True)
        return [{
            "severity": "INFO",
            "code": "llm_validator_error",
            "message": f"LLM-валидатор недоступен: {exc}",
            "source": "llm_validator",
            "requires_confirmation": False,
        }]
