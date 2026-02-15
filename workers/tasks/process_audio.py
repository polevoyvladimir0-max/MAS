"""Task 1: Download audio from MinIO -> VAD -> Re-upload processed audio."""

import logging
import os
from uuid import uuid4

from workers.celery_app import celery_app
from workers.tasks.helpers import (
    get_sync_session,
    sync_download_uri,
    sync_upload,
    update_job_error,
    update_job_status,
)

logger = logging.getLogger(__name__)


@celery_app.task(bind=True, name="tasks.process_audio", max_retries=2, default_retry_delay=10)
def task_process_audio(self, job_id: str, audio_record_id: str) -> dict:
    """Download audio from MinIO -> Run VAD -> Strip silence -> Re-upload."""
    # NOTE: External VAD is disabled by default.
    # faster-whisper has built-in vad_filter=True which handles silence removal.
    # Enable external VAD (VAD_ENABLED=true) only for very long recordings (>30 min)
    # or when you need the processed audio artifact for debugging.
    vad_enabled = os.environ.get("VAD_ENABLED", "false").lower() in ("true", "1", "yes")

    session = get_sync_session()
    try:
        update_job_status(session, job_id, "vad_processing", step="vad")

        # Load audio_record to get file_uri
        from app.models.audio_record import AudioRecord

        audio_record = session.get(AudioRecord, audio_record_id)
        if audio_record is None:
            raise ValueError(f"AudioRecord {audio_record_id} not found")

        encounter_id = str(audio_record.encounter_id)

        # Download original audio
        audio_data = sync_download_uri(audio_record.file_uri)
        logger.info(
            "[job=%s enc=%s] Downloaded audio: %d bytes from %s",
            job_id, encounter_id, len(audio_data), audio_record.file_uri,
        )

        # VAD: strip silence (if enabled)
        if vad_enabled:
            try:
                from workers.providers.vad import strip_silence
                original_size = len(audio_data)
                vad_audio_data = strip_silence(audio_data)
                logger.info(
                    "[job=%s enc=%s] VAD: %d bytes -> %d bytes (%.0f%% kept)",
                    job_id, encounter_id, original_size, len(vad_audio_data),
                    100 * len(vad_audio_data) / max(original_size, 1),
                )
            except ImportError:
                logger.warning("[job=%s] VAD enabled but silero-vad not installed, skipping", job_id)
                vad_audio_data = audio_data
            except Exception as e:
                logger.warning("[job=%s] VAD failed, using original audio: %s", job_id, e)
                vad_audio_data = audio_data
        else:
            vad_audio_data = audio_data

        # Re-upload processed audio (WAV when VAD processed, original format otherwise)
        vad_key = f"audio/vad/{encounter_id}/{uuid4()}.wav"
        vad_uri = sync_upload(vad_audio_data, vad_key, content_type="audio/wav")

        update_job_status(session, job_id, "vad_processing", step="vad", vad_audio_uri=vad_uri)

        # NOTE: Status remains 'vad_processing' after this task completes.
        # Next task (run_asr) will set 'asr_running' at its start.
        # This is by design — each task owns its own status transition.
        logger.info("[job=%s enc=%s] VAD complete, vad_uri=%s", job_id, encounter_id, vad_uri)

        return {"job_id": job_id, "vad_audio_uri": vad_uri}

    except Exception as exc:
        update_job_error(session, job_id, "vad", str(exc))
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)
        raise
    finally:
        session.close()
