"""Celery application for the dental workers process."""

import logging

from celery import Celery

logger = logging.getLogger(__name__)

celery_app = Celery("dental_workers")
celery_app.config_from_object("workers.celery_config")

# Task modules are split into separate files (not a single tasks.py),
# so we must list them explicitly via 'include' for autodiscover to find them.
celery_app.conf.include = [
    "workers.tasks.process_audio",
    "workers.tasks.run_asr",
    "workers.tasks.extract_json",
    "workers.tasks.validate_rules",
]


@celery_app.on_after_configure.connect
def verify_pool(sender, **kwargs):
    """Log pool type at worker startup for verification."""
    import celery as celery_lib

    logger.info(
        "Celery worker configured: broker=%s, pool=%s, celery_version=%s",
        sender.conf.broker_url,
        sender.conf.worker_pool,
        celery_lib.__version__,
    )
