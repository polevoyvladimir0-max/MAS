from pydantic_settings import BaseSettings


class AgentSettings(BaseSettings):
    # WebSocket connection to backend
    WS_URL: str = "ws://localhost:8000/ws/capture"

    # MinIO / S3
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin123"
    MINIO_SECURE: bool = False
    MINIO_BUCKET_AUDIO: str = "audio"

    # Backend API
    BACKEND_URL: str = "http://localhost:8000"

    # Audio capture settings
    AUDIO_SAMPLE_RATE: int = 16000
    AUDIO_CHANNELS: int = 1
    AUDIO_DEVICE_INDEX: int | None = None

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = AgentSettings()
