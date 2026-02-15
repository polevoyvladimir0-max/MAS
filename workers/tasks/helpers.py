"""Shared helpers for Celery tasks — sync DB session, sync S3, job updates."""

import asyncio
import concurrent.futures
import json
import logging
import os
from datetime import datetime, timezone
from uuid import UUID

import boto3
from botocore.config import Config as BotoConfig
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

# ── Sync DB Session ───────────────────────────────────────────────────────────

_sync_engine = None
_SyncSessionLocal = None


def _get_sync_engine():
    global _sync_engine
    if _sync_engine is None:
        # Convert async URL to sync
        async_url = os.environ.get(
            "DATABASE_URL",
            "postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent",
        )
        sync_url = async_url.replace("+asyncpg", "")
        _sync_engine = create_engine(sync_url, echo=False, pool_size=5, max_overflow=10)
    return _sync_engine


def get_sync_session() -> Session:
    """Return a sync SQLAlchemy session for Celery tasks."""
    global _SyncSessionLocal
    if _SyncSessionLocal is None:
        _SyncSessionLocal = sessionmaker(bind=_get_sync_engine(), expire_on_commit=False)
    return _SyncSessionLocal()


# ── Sync S3/MinIO ─────────────────────────────────────────────────────────────


_sync_s3_client = None


def get_sync_s3_client():
    """Return a cached sync boto3 S3 client for MinIO."""
    global _sync_s3_client
    if _sync_s3_client is None:
        endpoint_url = os.environ.get("MINIO_ENDPOINT", "http://localhost:9001")
        access_key = os.environ.get("MINIO_ACCESS_KEY", "minioadmin")
        secret_key = os.environ.get("MINIO_SECRET_KEY", "minioadmin123")
        _sync_s3_client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=BotoConfig(signature_version="s3v4"),
        )
    return _sync_s3_client


def get_bucket() -> str:
    return os.environ.get("MINIO_BUCKET_AUDIO", "audio")


def sync_upload(data: bytes, key: str, content_type: str = "application/octet-stream") -> str:
    """Upload bytes to MinIO, return s3://bucket/key URI."""
    s3 = get_sync_s3_client()
    bucket = get_bucket()
    s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=content_type)
    uri = f"s3://{bucket}/{key}"
    logger.info("Uploaded %s (%d bytes)", uri, len(data))
    return uri


def sync_download(key: str) -> bytes:
    """Download bytes from MinIO by key."""
    s3 = get_sync_s3_client()
    bucket = get_bucket()
    response = s3.get_object(Bucket=bucket, Key=key)
    data = response["Body"].read()
    logger.info("Downloaded s3://%s/%s (%d bytes)", bucket, key, len(data))
    return data


def sync_download_uri(uri: str) -> bytes:
    """Download by full s3://bucket/key URI."""
    # Parse s3://bucket/key
    if uri.startswith("s3://"):
        path = uri[5:]
        bucket, key = path.split("/", 1)
        s3 = get_sync_s3_client()
        response = s3.get_object(Bucket=bucket, Key=key)
        return response["Body"].read()
    raise ValueError(f"Invalid S3 URI: {uri}")


# ── Async→Sync Bridge ────────────────────────────────────────────────────────

ASYNC_TASK_TIMEOUT_SEC = 300  # 5 min — max wall time for async provider call


def run_async(coro):
    """Safe async→sync bridge for Celery tasks.

    Uses asyncio.run() which works with prefork pool (default).
    If event loop is already running (gevent/eventlet), falls back to thread pool.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # No running loop — safe to use asyncio.run()
        return asyncio.run(coro)

    # Loop already running — run in thread to avoid conflict
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(asyncio.run, coro)
        try:
            return future.result(timeout=ASYNC_TASK_TIMEOUT_SEC)
        except concurrent.futures.TimeoutError:
            logger.error("run_async timed out after %d seconds", ASYNC_TASK_TIMEOUT_SEC)
            raise TimeoutError(f"Async task timed out after {ASYNC_TASK_TIMEOUT_SEC}s")


# ── Job Status Updates ────────────────────────────────────────────────────────

# Import model at module level — workers have access to backend models via PYTHONPATH
# We use raw SQL-like updates to avoid importing all of backend into workers
# Instead, we import the model class for ORM usage

def _import_pipeline_job():
    """Lazy import PipelineJob to avoid circular deps at module load time."""
    from app.models.pipeline_job import PipelineJob
    return PipelineJob


def update_job_status(
    session: Session,
    job_id: str,
    status: str,
    step: str | None = None,
    **kwargs,
) -> None:
    """Update PipelineJob status atomically."""
    PipelineJob = _import_pipeline_job()
    job = session.get(PipelineJob, job_id)
    if job is None:
        logger.error("PipelineJob %s not found", job_id)
        return
    job.status = status
    if step is not None:
        job.current_step = step
    if status == "vad_processing" and job.started_at is None:
        job.started_at = datetime.now(timezone.utc)
    for k, v in kwargs.items():
        if hasattr(job, k):
            setattr(job, k, v)
    session.commit()
    logger.info("Job %s → status=%s step=%s", job_id, status, step)


def update_job_error(
    session: Session,
    job_id: str,
    step: str,
    error_message: str,
) -> None:
    """Mark job as error with details."""
    PipelineJob = _import_pipeline_job()
    job = session.get(PipelineJob, job_id)
    if job is None:
        logger.error("PipelineJob %s not found", job_id)
        return
    job.status = "error"
    job.error_step = step
    job.error_message = error_message
    job.retry_count = (job.retry_count or 0) + 1
    session.commit()
    logger.error("Job %s ERROR at step=%s: %s", job_id, step, error_message)
