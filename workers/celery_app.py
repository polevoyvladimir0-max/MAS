"""Celery application for the dental workers process."""

import logging

from celery import Celery

logger = logging.getLogger(__name__)

celery_app = Celery("dental_workers")
celery_app.config_from_object("workers.celery_config")
celery_app.autodiscover_tasks(["workers.tasks"])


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
