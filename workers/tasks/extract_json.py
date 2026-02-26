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
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        raise
    finally:
        session.close()
