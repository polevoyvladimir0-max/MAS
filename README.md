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

## Development Phases

- [x] **Phase 1** — Infrastructure & Scaffolding
- [ ] **Phase 2** — Minimal Clinical Core (CRUD)
- [ ] **Phase 3** — Capture & Remote Control
- [ ] **Phase 4** — AI Pipeline
- [ ] **Phase 5** — Doctor UI & PDF
