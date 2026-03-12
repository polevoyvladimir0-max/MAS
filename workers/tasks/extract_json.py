"""Task 3: Call LLM to extract structured clinical JSON from transcript."""

import json
import logging
import os
from pathlib import Path
from uuid import uuid4

from workers.celery_app import celery_app
from workers.providers import get_llm_provider
from workers.tasks.helpers import (
    get_sync_session,
    run_async,
    sync_download_uri,
    sync_upload,
    update_job_error,
    update_job_status,
)

logger = logging.getLogger(__name__)

MIN_TRANSCRIPT_LENGTH = 30  # chars — shorter = no point calling LLM

# Load schema and prompt — cached at module level after first call
_SCHEMAS_DIR = Path(__file__).resolve().parent.parent / "schemas"
_CACHED_SCHEMA: dict | None = None
_CACHED_PROMPT: str | None = None


def _load_schema() -> dict:
    """Load dental exam schema, fallback to legacy endo schema."""
    global _CACHED_SCHEMA
    if _CACHED_SCHEMA is None:
        schema_path = _SCHEMAS_DIR / "dental_exam_schema.json"
        if not schema_path.exists():
            schema_path = _SCHEMAS_DIR / "endo_therapy_schema.json"
            logger.warning("dental_exam_schema.json not found, using legacy endo_therapy_schema")
        with open(schema_path, "r", encoding="utf-8") as f:
            _CACHED_SCHEMA = json.load(f)
    return _CACHED_SCHEMA


def _load_system_prompt() -> str:
    global _CACHED_PROMPT
    if _CACHED_PROMPT is None:
        prompt_path = _SCHEMAS_DIR / "system_prompt.txt"
        with open(prompt_path, "r", encoding="utf-8") as f:
            _CACHED_PROMPT = f.read().strip()
    return _CACHED_PROMPT


def _postprocess_endo_status(parsed: dict, job_id: str | None = None, encounter_id: str | None = None) -> None:
    """Fix LLM error: tooth with endo_details but status='missing'/null → set status='present'.

    Modifies parsed dict in-place. Appends note to tooth['notes'] for traceability.
    """
    for tooth in parsed.get("teeth", []):
        endo = tooth.get("endo_details")
        if not isinstance(endo, dict) or not endo:
            continue
        status = tooth.get("status")
        if status in (None, "", "missing"):
            old_status = status
            tooth["status"] = "present"
            # Append traceability note (notes field is Optional[str] in schema)
            note = f"[auto: status corrected from '{old_status}' to 'present' — endo_details present]"
            existing = tooth.get("notes") or ""
            tooth["notes"] = (existing + " " + note).strip() if existing else note
            logger.info(
                "[job=%s enc=%s] Postprocess: tooth %s status '%s' → 'present' (has endo_details)",
                job_id, encounter_id, tooth.get("fdi_number", "?"), old_status,
            )


_VALID_FDI_RANGE = range(11, 49)  # FDI: 11-18, 21-28, 31-38, 41-48


def _postprocess_invalid_fdi(
    parsed: dict, job_id: str | None = None, encounter_id: str | None = None,
) -> None:
    """Remove teeth with invalid FDI numbers (e.g. 1-8 instead of 11-48).

    Guards against LLM outputting sequential numbers instead of FDI notation.
    Modifies parsed dict in-place.
    """
    teeth = parsed.get("teeth")
    if not isinstance(teeth, list) or not teeth:
        return
    valid = []
    dropped = []
    for tooth in teeth:
        fdi = tooth.get("fdi_number")
        if isinstance(fdi, int) and fdi in _VALID_FDI_RANGE and fdi % 10 <= 8:
            valid.append(tooth)
        else:
            dropped.append(fdi)
    if dropped:
        parsed["teeth"] = valid
        logger.warning(
            "[job=%s enc=%s] Postprocess: dropped %d teeth with invalid fdi_numbers: %s",
            job_id, encounter_id, len(dropped), dropped,
        )


_SURGERY_MARKERS = ("сепарац", "кюрет", "элеватор", "щипц", "разрез", "лоскут", "ретракц", "шов")
_REAL_SURGERY_MARKERS = ("удал", "экстракц")


def _postprocess_surgery_hallucination(
    parsed: dict, job_id: str | None = None, encounter_id: str | None = None,
) -> None:
    """Clear treatment_performed_summary if it contains surgery markers but no tooth has real surgery.

    Guards against LLM hallucinating surgical procedures in consultation notes.
    Modifies parsed dict in-place.
    """
    summary = parsed.get("treatment_performed_summary") or ""
    if not summary:
        return

    summary_lower = summary.lower()
    has_surgery_marker = any(m in summary_lower for m in _SURGERY_MARKERS)
    if not has_surgery_marker:
        return

    # Check if any tooth actually has surgery/extraction evidence
    for tooth in parsed.get("teeth", []):
        tp = (tooth.get("treatment_performed") or "").lower()
        if any(m in tp for m in _REAL_SURGERY_MARKERS):
            return  # real surgery found — keep summary

    # No per-tooth surgery evidence → clear hallucinated summary
    parsed["treatment_performed_summary"] = None

    # Add machine-readable flag in meta (survives MinIO save, dropped by Pydantic for DB)
    meta = parsed.setdefault("meta", {})
    flags = meta.setdefault("flags", [])
    flags.append("possible_surgery_hallucination")
    meta["notes"] = (
        "auto: cleared treatment_performed_summary — "
        "surgery markers without per-tooth procedures"
    )

    logger.info(
        "[job=%s enc=%s] Postprocess: cleared hallucinated treatment_performed_summary "
        "(markers: %s, no per-tooth surgery)",
        job_id, encounter_id,
        [m for m in _SURGERY_MARKERS if m in summary_lower],
    )


_TEMPORAL_MARKERS = (
    "в сентябре", "в январе", "в феврале", "в марте", "в апреле", "в мае",
    "в июне", "в июле", "в августе", "в октябре", "в ноябре", "в декабре",
    "раньше", "ранее", "тогда", "уже делали", "уже ставили",
    "надели коронки", "после этого",
)


def _postprocess_temporal_hallucination(
    parsed: dict, job_id: str | None = None, encounter_id: str | None = None,
) -> None:
    """Clear treatment_performed_summary if it describes past events, not today's visit.

    Fires when summary contains temporal/anamnesis markers AND no tooth has
    a non-empty treatment_performed field (evidence of current-visit work).
    """
    summary = parsed.get("treatment_performed_summary") or ""
    if not summary:
        return

    summary_lower = summary.lower()
    matched = [m for m in _TEMPORAL_MARKERS if m in summary_lower]
    if not matched:
        return

    # Check per-tooth evidence of current-visit procedures
    for tooth in parsed.get("teeth", []):
        tp = (tooth.get("treatment_performed") or "").strip()
        if tp:
            return  # real current-visit work found — keep summary

    # No per-tooth treatment evidence → clear hallucinated summary
    parsed["treatment_performed_summary"] = None

    meta = parsed.setdefault("meta", {})
    flags = meta.setdefault("flags", [])
    flags.append("possible_temporal_hallucination")
    meta["notes"] = (
        "auto: cleared treatment_performed_summary — "
        "past/anamnesis markers without per-tooth current procedures"
    )

    logger.info(
        "[job=%s enc=%s] Postprocess: cleared temporal hallucination in "
        "treatment_performed_summary (markers: %s, no per-tooth treatment)",
        job_id, encounter_id, matched,
    )


@celery_app.task(bind=True, name="tasks.extract_clinical_json", max_retries=2, default_retry_delay=15)
def task_extract_clinical_json(self, _prev_result: dict | None, job_id: str, note_id: str) -> dict:
    """Call LLM to extract structured JSON from transcript."""
    session = get_sync_session()
    try:
        update_job_status(session, job_id, "llm_extracting", step="llm_extract")

        from app.models.pipeline_job import PipelineJob
        from app.models.clinical_note import ClinicalNote

        job = session.get(PipelineJob, job_id)
        if job is None:
            raise ValueError(f"PipelineJob {job_id} not found")

        # Load transcript from MinIO
        if job.transcript_uri:
            transcript_bytes = sync_download_uri(job.transcript_uri)
            transcript_data = json.loads(transcript_bytes.decode("utf-8"))
            transcript_text = transcript_data["text"]
        else:
            # Fallback to clinical_note.transcript_text
            note = session.get(ClinicalNote, note_id)
            if note is None or not note.transcript_text:
                raise ValueError(f"No transcript available for note {note_id}")
            transcript_text = note.transcript_text

        encounter_id = str(job.encounter_id)
        logger.info("[job=%s enc=%s] Extracting clinical JSON, %d chars", job_id, encounter_id, len(transcript_text))

        # ── Guard: skip LLM for empty/too-short transcripts ─────────────
        stripped_len = len(transcript_text.strip()) if transcript_text else 0
        if stripped_len < MIN_TRANSCRIPT_LENGTH:
            logger.warning(
                "[job=%s enc=%s] Transcript too short (%d chars), skipping LLM — returning empty draft",
                job_id, encounter_id, stripped_len,
            )
            empty_draft = {"chief_complaint": None, "teeth": []}

            # Save empty draft to MinIO
            extract_key = f"extracts/{encounter_id}/{uuid4()}.json"
            extract_uri = sync_upload(
                json.dumps(empty_draft, ensure_ascii=False).encode("utf-8"),
                extract_key,
                content_type="application/json",
            )
            update_job_status(session, job_id, "llm_extracting", step="llm_extract", extract_uri=extract_uri)

            # Update clinical_note with empty draft + warning
            note = session.get(ClinicalNote, note_id)
            if note:
                note.draft_json = empty_draft
                note.validation_warnings = [
                    {
                        "field": "transcript",
                        "rule": "empty_transcript",
                        "message": "Транскрипт пустой или слишком короткий, LLM не вызывалась.",
                        "severity": "warning",
                    }
                ]
                session.commit()

            logger.info("[job=%s enc=%s] Empty draft saved, LLM skipped", job_id, encounter_id)
            return {"job_id": job_id, "extract_uri": extract_uri, "skipped_llm": True}

        # ── Normal path: call LLM ───────────────────────────────────────

        # Load schema and prompt
        schema = _load_schema()
        system_prompt = _load_system_prompt()

        # Call LLM provider (async → sync bridge via run_async)
        llm_provider = get_llm_provider()
        result = run_async(
            llm_provider.extract_clinical_json(transcript_text, schema, system_prompt)
        )

        # ── Postprocess ──────────────────────────────────────────────
        _postprocess_invalid_fdi(result.parsed_json, job_id, encounter_id)
        _postprocess_endo_status(result.parsed_json, job_id, encounter_id)
        _postprocess_surgery_hallucination(result.parsed_json, job_id, encounter_id)
        _postprocess_temporal_hallucination(result.parsed_json, job_id, encounter_id)

        # Validate output through DentalClinicalNote (falls back to legacy DraftJsonSchema)
        from app.schemas.clinical_note import DentalClinicalNote
        validated = DentalClinicalNote.model_validate(result.parsed_json)

        # Save extract to MinIO
        extract_key = f"extracts/{encounter_id}/{uuid4()}.json"
        extract_uri = sync_upload(
            json.dumps(result.parsed_json, ensure_ascii=False).encode("utf-8"),
            extract_key,
            content_type="application/json",
        )

        # Update job
        update_job_status(session, job_id, "llm_extracting", step="llm_extract", extract_uri=extract_uri)

        # Update clinical_note.draft_json
        note = session.get(ClinicalNote, note_id)
        if note:
            note.draft_json = validated.model_dump(mode="json")
            session.commit()

        # NOTE: Status remains 'llm_extracting' after this task completes.
        # Next task (validate_rules) will set 'validating' at its start.
        # This is by design — each task owns its own status transition.
        logger.info("[job=%s enc=%s] LLM extraction complete, extract_uri=%s", job_id, encounter_id, extract_uri)
        return {"job_id": job_id, "extract_uri": extract_uri}

    except Exception as exc:
        update_job_error(session, job_id, "llm_extract", str(exc))
        # Truncation errors: retry won't help (same limit → same truncation)
        if "truncated" in str(exc).lower():
            logger.error(
                "[job=%s] LLM output truncation — retry skipped (increase LLM_MAX_TOKENS).",
                job_id,
            )
            raise
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        raise
    finally:
        session.close()
