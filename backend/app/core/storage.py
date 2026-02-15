"""Async S3-compatible storage client for MinIO."""

import logging

import aioboto3
from botocore.config import Config as BotoConfig

from app.core.config import settings

logger = logging.getLogger(__name__)


class MinIOStorage:
    """S3-compatible async storage client for MinIO."""

    def __init__(
        self,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
    ):
        self._endpoint_url = endpoint_url
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._session = aioboto3.Session()

    def _client_kwargs(self) -> dict:
        return {
            "service_name": "s3",
            "endpoint_url": self._endpoint_url,
            "aws_access_key_id": self._access_key,
            "aws_secret_access_key": self._secret_key,
            "config": BotoConfig(signature_version="s3v4"),
        }

    async def upload_file(
        self,
        file_data: bytes,
        key: str,
        content_type: str = "application/octet-stream",
    ) -> str:
        """Upload file, return full S3 URI (s3://bucket/key)."""
        async with self._session.client(**self._client_kwargs()) as s3:
            await s3.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=file_data,
                ContentType=content_type,
            )
        uri = f"s3://{self._bucket}/{key}"
        logger.info("Uploaded %s (%d bytes)", uri, len(file_data))
        return uri

    async def download_file(self, key: str) -> bytes:
        """Download file by key."""
        async with self._session.client(**self._client_kwargs()) as s3:
            response = await s3.get_object(Bucket=self._bucket, Key=key)
            data = await response["Body"].read()
        logger.info("Downloaded s3://%s/%s (%d bytes)", self._bucket, key, len(data))
        return data

    async def download_by_uri(self, uri: str) -> bytes:
        """Download file by full s3://bucket/key URI."""
        if not uri.startswith("s3://"):
            raise ValueError(f"Invalid S3 URI: {uri}")
        path = uri[5:]
        bucket, key = path.split("/", 1)
        async with self._session.client(**self._client_kwargs()) as s3:
            response = await s3.get_object(Bucket=bucket, Key=key)
            data = await response["Body"].read()
        logger.info("Downloaded %s (%d bytes)", uri, len(data))
        return data

    async def ensure_bucket(self) -> None:
        """Create bucket if not exists. Call on app startup."""
        async with self._session.client(**self._client_kwargs()) as s3:
            try:
                await s3.head_bucket(Bucket=self._bucket)
                logger.info("Bucket '%s' already exists", self._bucket)
            except Exception:
                await s3.create_bucket(Bucket=self._bucket)
                logger.info("Created bucket '%s'", self._bucket)


# ── Singleton & FastAPI dependency ────────────────────────────────────────────

_storage: MinIOStorage | None = None


def get_minio_storage() -> MinIOStorage:
    """Return singleton MinIOStorage instance."""
    global _storage
    if _storage is None:
        _storage = MinIOStorage(
            endpoint_url=settings.MINIO_ENDPOINT,
            access_key=settings.MINIO_ACCESS_KEY,
            secret_key=settings.MINIO_SECRET_KEY,
            bucket=settings.MINIO_BUCKET_AUDIO,
        )
    return _storage


async def get_storage() -> MinIOStorage:
    """FastAPI dependency — returns MinIOStorage instance."""
    return get_minio_storage()
