# Voice-First Dental Agent MVP

Agent-first mini-MIS for dental clinics. Doctor records voice notes via PWA, the system automatically generates structured clinical documentation.

## Architecture (5 layers)

| Directory | Description | Stack |
|---|---|---|
| `/capture-agent` | Lightweight service on mini-PC — captures USB audio, uploads to S3 | Python 3.11, sounddevice, WebSockets |
| `/backend` | API monolith — REST, DB, WebSocket orchestration | FastAPI, SQLAlchemy 2.0, Pydantic v2, Celery |
| `/workers` | AI pipeline workers (VAD, ASR, LLM, Rules) | Celery, silero-vad, faster-whisper, llama-cpp |
| `/frontend` | Doctor dashboard + PWA remote control | Next.js 14, TailwindCSS, shadcn/ui |
| `/infrastructure` | Docker Compose, DB init scripts | PostgreSQL 15 + pgvector, Redis, MinIO |

## Quick Start

### Prerequisites

- [Docker](https://docs.docker.com/get-docker/) and Docker Compose v2+
- [Node.js](https://nodejs.org/) 18+ (for frontend development)
- [Python](https://www.python.org/) 3.11+ (for backend/workers local development)

### 1. Start infrastructure (one command)

```bash
docker compose -f infrastructure/docker-compose.yml up -d
```

This starts:
- **PostgreSQL 15** (with pgvector) on port `5432`
- **Redis 7** on port `6379`
- **MinIO** (S3-compatible storage) on port `9000` (API) and `9001` (Console)
- Automatically creates S3 buckets: `audio`, `documents`, `transcripts`

### 2. Verify services

```bash
# PostgreSQL
psql -h localhost -U dental -d dental_agent -c "SELECT 1;"
# Password: dental_secret

# Redis
redis-cli ping
# Expected: PONG

# MinIO Console
# Open http://localhost:9001 in browser
# Login: minioadmin / minioadmin123
```

### 3. Start backend (local dev)

```bash
cd backend
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

API docs available at: `http://localhost:8000/docs`

### 4. Start frontend (local dev)

```bash
cd frontend
npm install
npm run dev
```

Dashboard available at: `http://localhost:3000`

### 5. Start Celery workers (local dev)

```bash
cd workers
pip install -e ".[dev]"
celery -A celery_app worker --loglevel=info
```

## Default Credentials (Local Dev Only)

| Service | User | Password |
|---|---|---|
| PostgreSQL | `dental` | `dental_secret` |
| MinIO | `minioadmin` | `minioadmin123` |

## Тестирование

### Быстрый запуск (Windows/macOS/Linux)

```bash
./scripts/test.sh
```

Автоматически: проверяет порты → убивает конфликтующие контейнеры → поднимает Postgres/Redis/MinIO → запускает тесты.

> **Примечание:** На Windows 2 PDF-теста будут пропущены (WeasyPrint требует Linux).
> Для полного прогона используйте Docker:

### Полный прогон с PDF (Linux/Docker)

```bash
docker build -f backend/Dockerfile.test -t mas-test .
docker run --rm --network mas_default \
  -e DATABASE_URL=postgresql+asyncpg://dental:dental_secret@postgres:5432/dental_agent \
  mas-test
```

### CI

GitHub Actions запускает все тесты (включая PDF) при push в `main`/`develop` и на каждый PR.

## Development Phases

- [x] **Phase 1** — Infrastructure & Scaffolding
- [x] **Phase 2** — Minimal Clinical Core (CRUD)
- [x] **Phase 3** — Capture & Remote Control
- [x] **Phase 4** — AI Pipeline
- [x] **Phase 5** — Doctor UI & PDF
