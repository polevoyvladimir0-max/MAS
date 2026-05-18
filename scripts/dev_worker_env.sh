#!/usr/bin/env bash
# Dev worker environment — source this before starting celery.
#
# Usage:
#   source /mnt/data/MAS/.venv/bin/activate
#   source scripts/dev_worker_env.sh
#   nohup python -m celery -A workers.celery_app worker --loglevel=info --pool=solo > /tmp/mas_worker.log 2>&1 &

# ── Infra ──────────────────────────────────────────────────────────────────
export DATABASE_URL="postgresql+asyncpg://dental:dental_secret@localhost:5434/dental_agent"
export CELERY_BROKER_URL="redis://localhost:6380/0"
export CELERY_RESULT_BACKEND="redis://localhost:6380/1"
export MINIO_ENDPOINT="http://localhost:9001"
export MINIO_ACCESS_KEY="minioadmin"
export MINIO_SECRET_KEY="minioadmin123"
export MINIO_BUCKET_AUDIO="audio"
export MINIO_USE_SSL="false"

# ── ASR (faster-whisper on GPU) ────────────────────────────────────────────
export ASR_PROVIDER="faster_whisper"
export WHISPER_MODEL_SIZE="medium"
export WHISPER_MODELS_DIR="/mnt/data/models/whisper"
export WHISPER_DEVICE="cpu"
export WHISPER_COMPUTE_TYPE="int8"

# ── LLM (Gemma 4 26B-A4B MoE via llama-cpp) ──────────────────────────────
export LLM_PROVIDER="gemma"
export LLM_MODEL_PATH="/mnt/data/models/llm/gemma-4-26B-A4B-it-merged-v2-Q4_K_M.gguf"
export LLM_N_GPU_LAYERS="20"
export LLM_N_CTX="10240"
export LLM_MAX_TOKENS="4096"  # 2048 truncates JSON on long transcripts (>5000 chars)
export LLM_TEMPERATURE="0"  # 0 = deterministic; 0.1 breaks JSON on long transcripts (dialog_v2)

# ── Validation ─────────────────────────────────────────────────────────────
export ENABLE_VALIDATOR="1"

# ── Python path ────────────────────────────────────────────────────────────
export PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS"
