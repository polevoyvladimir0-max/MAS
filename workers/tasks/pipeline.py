"""AI Pipeline — builds and sends the 4-task Celery chain."""

import logging

from celery import chain

from workers.tasks.process_audio import task_process_audio
from workers.tasks.run_asr import task_run_asr
from workers.tasks.extract_json import task_extract_clinical_json
from workers.tasks.validate_rules import task_validate_rules

logger = logging.getLogger(__name__)


def trigger_pipeline(job_id: str, audio_record_id: str, note_id: str) -> None:
    """Build and send the 4-task Celery chain.

    Idempotency is enforced by the caller (backend API), not here.
    This function assumes the job is in valid state for execution.
    """
    # TODO: add link_error callback to catch final task failures
    # and mark PipelineJob as 'error' if the chain breaks unexpectedly.
    # Example: workflow = chain(...).on_error(on_pipeline_error.s(job_id))
    workflow = chain(
        task_process_audio.s(job_id, audio_record_id),
        task_run_asr.s(job_id, audio_record_id),
        task_extract_clinical_json.s(job_id, note_id),
        task_validate_rules.s(job_id, note_id),
    )
    workflow.apply_async()
    logger.info(
        "Pipeline triggered: job_id=%s audio_record_id=%s note_id=%s",
        job_id,
        audio_record_id,
        note_id,
    )
