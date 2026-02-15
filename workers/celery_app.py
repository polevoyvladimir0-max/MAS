"""Celery application for the dental workers process."""

from celery import Celery

celery_app = Celery("dental_workers")
celery_app.config_from_object("workers.celery_config")
celery_app.autodiscover_tasks(["workers.tasks"])
