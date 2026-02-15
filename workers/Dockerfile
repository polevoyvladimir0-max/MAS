# CPU Worker — stub providers (default) or CPU-only AI models
# Build from repo root:
#   docker build -f workers/Dockerfile -t mas-worker .

FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg libpq-dev gcc && \
    rm -rf /var/lib/apt/lists/*

COPY backend/ /app/backend/
COPY workers/ /app/workers/

# Install base deps (stub mode — no AI models needed)
RUN pip install --no-cache-dir -e "/app/workers"

# Optional: install AI deps for CPU-only mode
# Uncomment to enable real ASR/LLM on CPU:
# RUN pip install --no-cache-dir -e "/app/workers[ai]" httpx

ENV PYTHONPATH=/app/backend:/app

# Default: stub providers (safe for dev/CI)
ENV ASR_PROVIDER=stub
ENV LLM_PROVIDER=stub
ENV VAD_ENABLED=false

CMD ["celery", "-A", "workers.celery_app", "worker", "--loglevel=info", "--concurrency=2"]
