FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc && \
    rm -rf /var/lib/apt/lists/*

COPY backend/ /app/backend/
COPY workers/ /app/workers/

RUN pip install --no-cache-dir \
    celery[redis] \
    sqlalchemy \
    psycopg2-binary \
    boto3 \
    pydantic \
    pydantic-settings

ENV PYTHONPATH=/app/backend:/app

CMD ["celery", "-A", "workers.celery_app", "worker", "--loglevel=info", "--concurrency=2"]
