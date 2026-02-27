# Ubuntu Deployment Runbook — RTX 5060 16 GB

Transfer the MAS (Voice-First Dental Agent) project from Windows dev to a dedicated
Ubuntu GPU server with NVIDIA RTX 5060 (16 GB VRAM).

**Target**: fully autonomous pipeline — ASR (faster-whisper) + LLM (Qwen2.5-7B Q4_K_M)
running entirely on the local GPU with no cloud dependencies.

---

## D1. System packages

```bash
# 1. Update system
sudo apt update && sudo apt upgrade -y

# 2. Core build tools
sudo apt install -y build-essential git curl wget \
    python3.11 python3.11-venv python3.11-dev \
    ffmpeg libpq-dev pkg-config \
    docker.io docker-compose-plugin

# 3. NVIDIA driver (550+ recommended for RTX 5060)
#    Check if already installed:
nvidia-smi
#    If not:
sudo apt install -y nvidia-driver-550
sudo reboot

# 4. NVIDIA Container Toolkit (for GPU-in-Docker, optional)
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
  | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt update && sudo apt install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

# 5. Docker user permissions
sudo usermod -aG docker $USER
newgrp docker

# 6. Verify
nvidia-smi          # GPU visible, driver loaded
docker info          # Docker running
python3.11 --version # 3.11.x
ffmpeg -version      # ffmpeg available
```

---

## D2. Clone & install

```bash
# 1. Clone repository
cd ~
git clone <REPO_URL> MAS
cd MAS

# 2. Create virtualenv
python3.11 -m venv .venv
source .venv/bin/activate

# 3. Install backend
pip install -e "backend/"
pip install -e "backend/[dev]"

# 4. Install workers with AI deps
#    IMPORTANT: install llama-cpp-python with CUDA support FIRST
CMAKE_ARGS="-DGGML_CUDA=on" pip install llama-cpp-python --no-cache-dir --force-reinstall
pip install -e "workers/[ai]"
pip install -e "workers/[dev]"

# 5. Verify CUDA in llama-cpp-python
python3 -c "
from llama_cpp import Llama
print('llama-cpp-python imported OK')
"

# 6. Install capture-agent (optional on server)
# pip install -e "capture-agent/"
```

### Troubleshooting: llama-cpp-python CUDA build

If `CMAKE_ARGS="-DGGML_CUDA=on"` fails:

```bash
# Ensure CUDA toolkit is installed
sudo apt install -y nvidia-cuda-toolkit
# or install CUDA from NVIDIA repo (12.x):
# https://developer.nvidia.com/cuda-downloads

# Verify nvcc
nvcc --version

# Retry
CMAKE_ARGS="-DGGML_CUDA=on" \
CUDACXX=/usr/local/cuda/bin/nvcc \
pip install llama-cpp-python --no-cache-dir --force-reinstall
```

---

## D3. Download models

```bash
cd ~/MAS
source .venv/bin/activate

# Install huggingface-cli
pip install huggingface-hub

# Download all models (Whisper + LLM + VAD)
bash scripts/download_models.sh all

# Verify
ls -lh models/llm/qwen2.5-7b-instruct-q4_k_m.gguf   # ~4.68 GB
ls    models/whisper/medium/                           # model.bin + config + etc.
```

### Manual download (if script fails)

```bash
mkdir -p models/llm models/whisper

# LLM — Qwen2.5-7B-Instruct Q4_K_M
huggingface-cli download Qwen/Qwen2.5-7B-Instruct-GGUF \
    qwen2.5-7b-instruct-q4_k_m.gguf \
    --local-dir models/llm \
    --local-dir-use-symlinks False

# Whisper — faster-whisper medium
huggingface-cli download Systran/faster-whisper-medium \
    --local-dir models/whisper/medium \
    --local-dir-use-symlinks False
```

---

## D4. Docker infra (Postgres + Redis + MinIO)

```bash
cd ~/MAS

# Start infrastructure containers
docker compose -f infrastructure/docker-compose.yml up -d

# Wait for health
docker compose -f infrastructure/docker-compose.yml ps

# Expected:
#   dental_postgres   healthy   0.0.0.0:5433->5432
#   dental_redis      healthy   0.0.0.0:6380->6379
#   dental_minio      healthy   0.0.0.0:9001->9000
#   dental_minio_init exited(0)

# Verify connectivity
docker exec dental_postgres pg_isready -U dental -d dental_agent
docker exec dental_redis redis-cli ping
curl -s http://localhost:9001/minio/health/live && echo OK
```

---

## D5. Backend + Celery services

### 5a. Environment file

```bash
cd ~/MAS/backend
cp .env.example .env

# Edit .env for real GPU providers:
cat > .env << 'EOF'
DATABASE_URL=postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent
REDIS_URL=redis://localhost:6380/0
CELERY_BROKER_URL=redis://localhost:6380/0
CELERY_RESULT_BACKEND=redis://localhost:6380/1
MINIO_ENDPOINT=http://localhost:9001
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin123
CAPTURE_API_KEY=dev-secret-key

# ── Real AI Providers ──
ASR_PROVIDER=faster_whisper
LLM_PROVIDER=llama_cpp
VAD_ENABLED=false

# ── Whisper ASR ──
WHISPER_MODEL_SIZE=medium
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16
WHISPER_BEAM_SIZE=5
WHISPER_LANGUAGE=ru
WHISPER_MODELS_DIR=/home/$USER/MAS/models/whisper

# ── LLM llama-cpp (GPU) ──
LLM_MODEL_PATH=/home/$USER/MAS/models/llm/qwen2.5-7b-instruct-q4_k_m.gguf
LLM_N_GPU_LAYERS=40
LLM_N_CTX=8192
LLM_MAX_TOKENS=4096
LLM_TEMPERATURE=0.1
LLM_N_THREADS=4
LLM_SEED=42
EOF
```

> **NOTE**: Replace `$USER` with your actual username or use `envsubst`.
> `LLM_N_GPU_LAYERS=40` offloads 40 transformer layers to VRAM. Qwen2.5-7B Q4_K_M
> has 32 layers — `40` ensures full offload including embeddings. See D6 for tuning.

### 5b. Database migrations

```bash
cd ~/MAS/backend
source ../.venv/bin/activate

# Run alembic migrations
alembic upgrade head

# Verify tables
docker exec dental_postgres psql -U dental -d dental_agent \
    -c "\dt" | grep -c "public\."
# Expected: 8 tables
```

### 5c. Seed admin user (first time only)

```bash
docker exec dental_postgres psql -U dental -d dental_agent -c "
INSERT INTO users (id, full_name, role, is_active, created_at)
VALUES (
    gen_random_uuid(),
    'Dr. Admin',
    'doctor',
    true,
    NOW()
)
ON CONFLICT DO NOTHING;
"
```

### 5d. Start backend (FastAPI)

```bash
cd ~/MAS
source .venv/bin/activate

# Source environment
set -a && source backend/.env && set +a

# Start uvicorn
PYTHONPATH=backend:workers uvicorn app.main:app \
    --host 0.0.0.0 --port 8000 --reload &

# Health check
sleep 3
curl -s http://localhost:8000/health | python3 -m json.tool
# Expected: {"status": "ok", ...}
```

### 5e. Start Celery worker

```bash
cd ~/MAS
source .venv/bin/activate
set -a && source backend/.env && set +a

# Start celery with real providers
PYTHONPATH=backend:workers celery -A workers.celery_app worker \
    --loglevel=info \
    --concurrency=1 \
    --pool=prefork \
    --queues=celery &

# NOTE: concurrency=1 for GPU workloads (ASR + LLM share VRAM)
```

---

## D6. GPU config & tuning

### VRAM budget (RTX 5060 — 16 GB)

| Component               | VRAM (approx)  |
|--------------------------|----------------|
| Qwen2.5-7B Q4_K_M       | ~5.0 GB        |
| faster-whisper medium    | ~1.5 GB        |
| KV cache (n_ctx=8192)    | ~1.0 GB        |
| CUDA overhead            | ~0.5 GB        |
| **Total**                | **~8.0 GB**    |
| **Free headroom**        | **~8.0 GB**    |

### Recommended env vars

```bash
# ── LLM — GPU Offload ──
LLM_N_GPU_LAYERS=40    # All layers to GPU (Qwen2.5-7B has 32 layers)
LLM_N_CTX=8192         # Context window: prompt (~2000-3000 tokens) + output (~4000)
LLM_MAX_TOKENS=4096    # Max completion tokens — sufficient for 12-block clinical JSON
LLM_TEMPERATURE=0.1    # Low temp for deterministic medical output
LLM_N_THREADS=4        # CPU threads for non-GPU ops
LLM_SEED=42            # Reproducibility

# ── Whisper — GPU ──
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16   # float16 fastest on RTX 5060
```

### Why these values solve the CPU truncation issue

On Windows CPU (Phase C results):
- `n_ctx=4096`, `max_tokens=3072` → prompt ~2000 tokens → only ~1000 for output → **JSON truncated**
- Inference speed: ~5-7 tokens/sec on CPU → 300 sec per case

On Ubuntu GPU:
- `n_ctx=8192`, `max_tokens=4096` → prompt ~3000 tokens → 4096 for output → **full JSON**
- Inference speed: ~50-100 tokens/sec on RTX 5060 → ~30 sec per case

### GPU memory monitoring

```bash
# Watch VRAM during inference
watch -n 1 nvidia-smi

# One-shot check
nvidia-smi --query-gpu=memory.used,memory.free,memory.total \
    --format=csv,noheader,nounits
```

### Tuning tips

```bash
# If VRAM is insufficient (OOM):
#   1. Reduce n_ctx:
LLM_N_CTX=4096

#   2. Reduce GPU layers (partial offload):
LLM_N_GPU_LAYERS=28    # Keep some layers on CPU

#   3. Use Whisper small instead of medium:
WHISPER_MODEL_SIZE=small

# If output still truncated:
#   Increase max_tokens (requires enough n_ctx headroom):
LLM_MAX_TOKENS=6144
LLM_N_CTX=10240
```

---

## D7. Acceptance checklist

Run these commands sequentially after setup. All must pass.

### 7a. Unit tests (stub mode)

```bash
cd ~/MAS
source .venv/bin/activate

PYTHONPATH=backend:workers python -m pytest workers/tests/ -v --tb=short
PYTHONPATH=backend python -m pytest backend/tests/ -v --tb=short
# Expected: all pass (0 failures)
```

### 7b. GPU smoke test

```bash
cd ~/MAS
source .venv/bin/activate
set -a && source backend/.env && set +a

# Test LLM loads with GPU layers
python3 -c "
import os
os.environ['LLM_PROVIDER'] = 'llama_cpp'
from workers.providers.llama_llm import _load_model
m = _load_model()
print('Model loaded OK, GPU layers active')
"

# Test Whisper loads with CUDA
python3 -c "
from faster_whisper import WhisperModel
m = WhisperModel('medium', device='cuda', compute_type='float16')
print('Whisper loaded OK on CUDA')
"
```

### 7c. Golden dataset — real LLM

```bash
cd ~/MAS
source .venv/bin/activate
set -a && source backend/.env && set +a

GOLDEN_REAL_LLM=1 \
PYTHONPATH=backend:workers \
python -m pytest workers/tests/test_golden_dataset.py::TestGoldenRealLLM -v --tb=short

# Expected: 3/3 PASS (consult, extraction, endo)
# Time: ~2-3 min total on GPU (vs 15+ min on CPU, all FAIL)
```

### 7d. Golden runner (standalone)

```bash
cd ~/MAS
source .venv/bin/activate
set -a && source backend/.env && set +a

PYTHONPATH=backend:workers python scripts/golden_run.py

# Expected:
#   ============================================================
#   GOLDEN DATASET SUMMARY
#   ============================================================
#     ✓ consult_real_transcript: PASS
#     ✓ extraction_26_example: PASS
#     ✓ endo_36_example: PASS
#   ============================================================
#   Total: 3  Passed: 3  Failed: 0  Skipped: 0  Errors: 0
```

### 7e. End-to-end pipeline (optional)

```bash
# Upload a real .m4a file through the API and verify the full chain:
#   upload → process_audio → run_asr → extract_clinical_json → validate_rules

# 1. Get user ID
USER_ID=$(docker exec dental_postgres psql -U dental -d dental_agent -t -A \
    -c "SELECT id FROM users WHERE role='doctor' LIMIT 1")

# 2. Upload audio
curl -s -X POST "http://localhost:8000/api/encounters/upload" \
    -H "X-User-Id: $USER_ID" \
    -F "audio_file=@test_audio.m4a;type=application/octet-stream" \
    -F "patient_name=Test Patient" \
    -F "encounter_type=consultation" | python3 -m json.tool

# 3. Check job status (poll until completed)
JOB_ID=<from response above>
curl -s "http://localhost:8000/api/encounters/$JOB_ID" \
    -H "X-User-Id: $USER_ID" | python3 -m json.tool

# Expected: status = "completed", draft_json populated with 12-block clinical data
```

### Summary checklist

| #  | Check                          | Command / Expected             | Status |
|----|--------------------------------|--------------------------------|--------|
| 1  | nvidia-smi shows RTX 5060      | `nvidia-smi`                   | [ ]    |
| 2  | Docker containers healthy      | `docker compose ps`            | [ ]    |
| 3  | Backend health OK              | `curl localhost:8000/health`   | [ ]    |
| 4  | Unit tests pass (workers)      | `pytest workers/tests/`        | [ ]    |
| 5  | Unit tests pass (backend)      | `pytest backend/tests/`        | [ ]    |
| 6  | LLM loads with GPU layers      | smoke test script              | [ ]    |
| 7  | Whisper loads on CUDA           | smoke test script              | [ ]    |
| 8  | Golden RealLLM: 3/3 PASS       | `test_golden_dataset.py`       | [ ]    |
| 9  | Golden runner: 3 PASS           | `scripts/golden_run.py`        | [ ]    |
| 10 | E2E pipeline completes          | upload → completed             | [ ]    |

---

## Quick reference: environment variables

| Variable               | Default                  | GPU value                                    |
|-------------------------|--------------------------|----------------------------------------------|
| `ASR_PROVIDER`          | `stub`                   | `faster_whisper`                             |
| `LLM_PROVIDER`          | `stub`                   | `llama_cpp`                                  |
| `WHISPER_DEVICE`        | `auto`                   | `cuda`                                       |
| `WHISPER_COMPUTE_TYPE`  | `auto`                   | `float16`                                    |
| `LLM_MODEL_PATH`       | `/app/models/llm/...`   | `/home/<user>/MAS/models/llm/...gguf`        |
| `LLM_N_GPU_LAYERS`     | `-1` (auto)              | `40`                                         |
| `LLM_N_CTX`            | `4096`                   | `8192`                                       |
| `LLM_MAX_TOKENS`       | `2048`                   | `4096`                                       |
| `LLM_TEMPERATURE`      | `0.1`                    | `0.1`                                        |
| `LLM_N_THREADS`        | `4`                      | `4`                                          |
