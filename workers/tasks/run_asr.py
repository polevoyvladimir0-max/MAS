"""Task 2: Run ASR on VAD-processed audio -> Save transcript."""

import json
import logging
from uuid import uuid4

from workers.celery_app import celery_app
from workers.providers import get_asr_provider
from workers.providers.base import ASRResult
from workers.providers.transcript_postprocessor import postprocess_dental_transcript
from workers.tasks.helpers import (
    get_sync_session,
    run_async,
    sync_download_uri,
    sync_upload,
    update_job_error,
    update_job_status,
)

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="tasks.run_asr", max_retries=2, default_retry_delay=10)
def task_run_asr(self, _prev_result: dict | None, job_id: str, audio_record_id: str) -> dict:
    """Run ASR on VAD-processed audio -> Save transcript to MinIO."""
    session = get_sync_session()
    try:
        update_job_status(session, job_id, "asr_running", step="asr")

        # Load job to get vad_audio_uri (or fall back to original)
        from app.models.pipeline_job import PipelineJob
        from app.models.audio_record import AudioRecord

        job = session.get(PipelineJob, job_id)
        if job is None:
            raise ValueError(f"PipelineJob {job_id} not found")

        # Prefer VAD-processed audio, fall back to original
        if job.vad_audio_uri:
            audio_data = sync_download_uri(job.vad_audio_uri)
        else:
            audio_record = session.get(AudioRecord, audio_record_id)
            if audio_record is None:
                raise ValueError(f"AudioRecord {audio_record_id} not found")
            audio_data = sync_download_uri(audio_record.file_uri)

        encounter_id = str(job.encounter_id)
        logger.info("[job=%s enc=%s] Running ASR on %d bytes", job_id, encounter_id, len(audio_data))

        # Call ASR provider (async → sync bridge via run_async)
        asr_provider = get_asr_provider()
        result = run_async(asr_provider.transcribe(audio_data))

        # Post-process transcript: fix FDI notation, dental terms
        original_text = result.text
        processed_text = postprocess_dental_transcript(original_text)
        if processed_text != original_text:
            logger.info(
                "[job=%s enc=%s] Transcript post-processed: FDI numbers fixed",
                job_id, encounter_id,
            )
            # Post-process segments too so text and segments stay in sync
            processed_segments = []
            for seg in result.segments:
                processed_segments.append({
                    **seg,
                    "text": postprocess_dental_transcript(seg["text"]),
                })
            result = ASRResult(
                text=processed_text,
                segments=processed_segments,
                language=result.language,
                duration_sec=result.duration_sec,
            )

        # Save transcript to MinIO
        transcript_data = {
            "text": result.text,
            "segments": result.segments,
            "language": result.language,
            "duration_sec": result.duration_sec,
        }
        transcript_key = f"transcripts/{encounter_id}/{uuid4()}.json"
        transcript_uri = sync_upload(
            json.dumps(transcript_data, ensure_ascii=False).encode("utf-8"),
            transcript_key,
            content_type="application/json",
        )

        # Update job and clinical note
        update_job_status(session, job_id, "asr_running", step="asr", transcript_uri=transcript_uri)

        # Update clinical_note.transcript_text
        from app.models.clinical_note import ClinicalNote
        if job.clinical_note_id:
            note = session.get(ClinicalNote, str(job.clinical_note_id))
            if note:
                note.transcript_text = result.text
                session.commit()

        # NOTE: Status remains 'asr_running' after this task completes.
        # Next task (extract_clinical_json) will set 'llm_extracting' at its start.
        # This is by design — each task owns its own status transition.
        logger.info("[job=%s enc=%s] ASR complete, %d chars", job_id, encounter_id, len(result.text))
        return {"job_id": job_id, "transcript_uri": transcript_uri}

    except Exception as exc:
        update_job_error(session, job_id, "asr", str(exc))
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        raise
    finally:
        session.close()
