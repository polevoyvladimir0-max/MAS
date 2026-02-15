from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Dental Agent API"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True

    # Database
    DATABASE_URL: str = (
        "postgresql+asyncpg://dental:dental_secret@localhost:5432/dental_agent"
    )
    DATABASE_ECHO: bool = False

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Celery
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    # MinIO / S3
    MINIO_ENDPOINT: str = "http://localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin123"
    MINIO_BUCKET_AUDIO: str = "audio"
    MINIO_BUCKET_DOCUMENTS: str = "documents"
    MINIO_BUCKET_TRANSCRIPTS: str = "transcripts"

    # Capture agent
    CAPTURE_API_KEY: str = "dev-secret-key"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
