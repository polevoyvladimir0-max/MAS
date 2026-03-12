#!/bin/bash
export ASR_PROVIDER=faster_whisper
export WHISPER_MODEL_SIZE=small
export WHISPER_DEVICE=cpu
export WHISPER_COMPUTE_TYPE=int8
export WHISPER_MODELS_DIR=/mnt/data/models/whisper
export LLM_PROVIDER=gemma
export LLM_MODEL_PATH=/mnt/data/models/llm/gemma-3-4b-it-Q4_K_M.gguf
export LLM_N_GPU_LAYERS=999
export LLM_N_CTX=16384
export LLM_MAX_TOKENS=4096
export LLM_TEMPERATURE=0
export ENABLE_VALIDATOR=1
export DATABASE_URL=postgresql://dental:dental_secret@127.0.0.1:5433/dental_agent
export REDIS_URL=redis://127.0.0.1:6380/0
export MINIO_ENDPOINT=http://127.0.0.1:9001
export MINIO_ACCESS_KEY=minioadmin
export MINIO_SECRET_KEY=minioadmin123
export MINIO_BUCKET_AUDIO=audio
cd /mnt/data/MAS
exec .venv/bin/celery -A workers.celery_app worker --loglevel=info --concurrency=1
