"""Task 4: Apply deterministic business rules to draft_json."""

import logging
import re
from datetime import datetime, timezone

from workers.celery_app import celery_app
from workers.tasks.helpers import get_sync_session, update_job_error, update_job_status

logger = logging.getLogger(__name__)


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

        if endo and endo.get("canals_found", 0) > 0:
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

    return warnings


@celery_app.task(bind=True, name="tasks.validate_rules", max_retries=0)
def task_validate_rules(self, _prev_result: dict | None, job_id: str, note_id: str) -> dict:
    """Apply deterministic business rules to draft_json."""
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
        warnings = validate_clinical_rules(
            draft,
            transcript_text=note.transcript_text,
            job_id=job_id,
        )

        # Update clinical_note
        note.validation_warnings = warnings
        note.status = "draft_ready"

        # Update encounter status
        encounter = session.get(Encounter, str(note.encounter_id))
        if encounter:
            encounter.status = "draft_ready"

        # Update job — reuse job loaded above
        if job is None:
            job = session.get(PipelineJob, job_id)
        if job:
            job.status = "done"
            job.current_step = None
            job.completed_at = datetime.now(timezone.utc)

        session.commit()

        logger.info(
            "[job=%s enc=%s] Validation complete, %d warnings, note_status=draft_ready",
            job_id,
            encounter_id,
            len(warnings),
        )
        return {"job_id": job_id, "warnings_count": len(warnings)}

    except Exception as exc:
        update_job_error(session, job_id, "validate", str(exc))
        raise
    finally:
        session.close()
