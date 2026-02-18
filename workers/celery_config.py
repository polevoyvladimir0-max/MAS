"""Celery configuration — all settings via environment variables."""

import os

broker_url = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6380/0")
result_backend = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6380/1")
task_default_queue = "celery"
task_serializer = "json"
result_serializer = "json"
accept_content = ["json"]
task_track_started = True
task_acks_late = True
worker_prefetch_multiplier = 1
worker_pool = "prefork"  # CRITICAL: asyncio.run() in tasks requires prefork pool
timezone = "UTC"
enable_utc = True
