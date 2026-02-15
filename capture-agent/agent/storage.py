"""MinIO/S3 upload client — uses boto3 (native Python, no shell dependencies)."""

import io
import logging

import boto3
from botocore.client import Config as BotoConfig

from agent.config import settings

logger = logging.getLogger(__name__)


def get_s3_client():
    return boto3.client(
        "s3",
        endpoint_url=f"http{'s' if settings.MINIO_SECURE else ''}://{settings.MINIO_ENDPOINT}",
        aws_access_key_id=settings.MINIO_ACCESS_KEY,
        aws_secret_access_key=settings.MINIO_SECRET_KEY,
        config=BotoConfig(signature_version="s3v4"),
        region_name="us-east-1",
    )


def upload_audio(file_data: bytes, object_key: str) -> str:
    """Upload audio bytes to MinIO and return the object URI."""
    client = get_s3_client()
    client.put_object(
        Bucket=settings.MINIO_BUCKET_AUDIO,
        Key=object_key,
        Body=io.BytesIO(file_data),
        ContentLength=len(file_data),
        ContentType="audio/opus",
    )
    uri = f"s3://{settings.MINIO_BUCKET_AUDIO}/{object_key}"
    logger.info("Uploaded audio to %s", uri)
    return uri
