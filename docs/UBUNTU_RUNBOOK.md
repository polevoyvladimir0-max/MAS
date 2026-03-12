# MAS Ubuntu Runbook — RTX 5060 Ti + NVMe

**Дата**: 2026-03-03  
**Статус**: E2E smoke ✅ (stub providers), GPU inference — следующий шаг

---

## Инфраструктура

### Диск
- NVMe (931 GB): `/dev/nvme0n1p1` UUID=`b1685350-6de4-4b19-bdd3-48d02b68cd9c`
- Монтируется как `/mnt/data` через `/etc/fstab` (nofail)
- Все данные (repo, docker volumes, модели, HF cache) — на NVMe

Проверка: `df -h /mnt/data`

### Docker
- Установлен через apt (docker-ce 29.2.1, compose v5.1.0)
- data-root: `/mnt/data/docker` (`/etc/docker/daemon.json`)
- Пользователь `vladimir` в группе `docker`

### Структура директорий на NVMe
```
/mnt/data/
├── MAS/          # репозиторий
│   ├── .venv/    # Python 3.12 virtualenv
│   └── tmp/      # E2E артефакты (в .gitignore)
├── docker/       # Docker data-root (volumes, images)
├── models/       # GGUF и другие модельные файлы
└── hf/           # HuggingFace cache (HF_HOME)
```

---

## Запуск инфраструктуры

```bash
cd /mnt/data/MAS/infrastructure
sudo docker compose up -d postgres redis minio
sudo docker compose up minio-init   # создать бакеты (однократно)
```

Проверка:
```bash
sudo docker ps
curl -s http://localhost:9001/minio/health/live
sudo docker exec dental_redis redis-cli ping
```

Порты: postgres→5433, redis→6380, minio API→9001, minio console→9002

---

## Запуск backend

```bash
source /mnt/data/MAS/.venv/bin/activate
export DATABASE_URL="postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent"
export CELERY_BROKER_URL="redis://localhost:6380/0"
export CELERY_RESULT_BACKEND="redis://localhost:6380/1"
export MINIO_ENDPOINT="http://localhost:9001"
export MINIO_ACCESS_KEY="minioadmin"
export MINIO_SECRET_KEY="minioadmin123"

PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS" \
  python -m uvicorn app.main:app \
    --host 127.0.0.1 --port 8000 \
    --app-dir /mnt/data/MAS/backend
```

Health check: `curl http://localhost:8000/api/v1/health`

---

## Запуск Celery worker

### Stub (без GPU, для тестов)
```bash
source /mnt/data/MAS/.venv/bin/activate
export DATABASE_URL="postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent"
export CELERY_BROKER_URL="redis://localhost:6380/0"
export CELERY_RESULT_BACKEND="redis://localhost:6380/1"
export MINIO_ENDPOINT="http://localhost:9001"
export MINIO_ACCESS_KEY="minioadmin"
export MINIO_SECRET_KEY="minioadmin123"
export MINIO_BUCKET_AUDIO="audio"
export MINIO_USE_SSL="false"
export ASR_PROVIDER="stub"
export LLM_PROVIDER="stub"
export VAD_ENABLED="false"

PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS" \
  python -m celery -A workers.celery_app worker \
    --loglevel=info --pool=solo
```

### GPU (faster-whisper + llama-cpp CUDA)
```bash
# Дополнительно к env выше:
export ASR_PROVIDER="faster_whisper"
export WHISPER_MODEL_SIZE="small"
export WHISPER_DEVICE="cuda"
export WHISPER_COMPUTE_TYPE="float16"
export WHISPER_LANGUAGE="ru"
export HF_HOME="/mnt/data/hf"

export LLM_PROVIDER="llama_cpp"
export LLM_MODEL_PATH="/mnt/data/models/llm/qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
export LLM_N_GPU_LAYERS=999
export LLM_N_CTX=8192
export LLM_MAX_TOKENS=4096
export LLM_TEMPERATURE=0.0
export LLM_N_THREADS=8
```

**ВАЖНО**: Для llama-cpp-python с CUDA нужен rebuild с `-DGGML_CUDA=on`:
```bash
CMAKE_ARGS="-DGGML_CUDA=on" pip install --force-reinstall --no-cache-dir llama-cpp-python
```
После установки CUDA toolkit (nvcc) или через prebuilt wheel.

---

## Первоначальная настройка (однократно)

```bash
# Миграции
source /mnt/data/MAS/.venv/bin/activate
cd /mnt/data/MAS/backend
export DATABASE_URL="postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent"
PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS" python -m alembic upgrade head

# Seed демо-данных
PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS" python -m app.db.seed
```

---

## E2E Smoke test (stub)

```bash
# 1. Получить doctor_id
python3 -c "
import psycopg2
conn = psycopg2.connect('postgresql://dental:dental_secret@localhost:5433/dental_agent')
cur = conn.cursor()
cur.execute(\"SELECT id FROM users WHERE role='doctor' LIMIT 1\")
print(cur.fetchone()[0])
conn.close()
"

# 2. Создать encounter
curl -s -X POST http://localhost:8000/api/v1/encounters/ \
  -H "Content-Type: application/json" \
  -d '{"doctor_id": "<DOCTOR_ID>"}'

# 3. Установить статус processing
python3 -c "
import psycopg2
conn = psycopg2.connect('postgresql://dental:dental_secret@localhost:5433/dental_agent')
cur = conn.cursor()
cur.execute(\"UPDATE encounters SET status='processing' WHERE id='<ENCOUNTER_ID>'\")
conn.commit()
conn.close()
"

# 4. Создать тестовое аудио
ffmpeg -f lavfi -i 'sine=frequency=440:duration=3' -ar 16000 -ac 1 /tmp/test_audio.wav -y

# 5. Загрузить через capture API
curl -s -X POST http://localhost:8000/api/v1/capture/upload \
  -H "x-capture-key: dev-secret-key" \
  -F "encounter_id=<ENCOUNTER_ID>" \
  -F "file=@/tmp/test_audio.wav;type=application/octet-stream"

# 6. Дождаться pipeline done (статус job)
curl -s http://localhost:8000/api/v1/pipeline/<JOB_ID>

# 7. Получить результат
curl -s http://localhost:8000/api/v1/notes/<ENCOUNTER_ID>
```

---

## 2-Stage LLM Pipeline (Extractor + Validator)

### Архитектура

```
ASR → [Stage 1] Extractor (transcript → draft_json)
    → [Stage 2] Validator (draft_json + patient_profile → validation_flags)
```

**Stage 1** (Extractor) — всегда активен. Использует `LLM_PROVIDER` для извлечения структурированного JSON из транскрипта.

**Stage 2** (Validator) — активируется через `ENABLE_VALIDATOR=1`. Состоит из двух подэтапов:
1. **Hard rules** (`workers/validators/hard_rules.py`) — 19 детерминированных правил, работают всегда при `ENABLE_VALIDATOR=1`
2. **LLM Validator** (`GemmaLLMProvider.validate_clinical_json`) — LLM-проверка, если `LLM_PROVIDER=gemma`

### Запуск в Gemma-режиме (2-stage pipeline)

```bash
# 1. Скачать Gemma 3 4B-IT GGUF
python3 -c "
from huggingface_hub import hf_hub_download
hf_hub_download(
    'bartowski/gemma-3-4b-it-GGUF',
    'gemma-3-4b-it-Q4_K_M.gguf',
    local_dir='/mnt/data/models/llm'
)
"

# 2. Запустить Celery worker с Gemma + 2-stage validation
source /mnt/data/MAS/.venv/bin/activate
export DATABASE_URL="postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent"
export CELERY_BROKER_URL="redis://localhost:6380/0"
export CELERY_RESULT_BACKEND="redis://localhost:6380/1"
export MINIO_ENDPOINT="http://localhost:9001"
export MINIO_ACCESS_KEY="minioadmin"
export MINIO_SECRET_KEY="minioadmin123"
export MINIO_BUCKET_AUDIO="audio"
export MINIO_USE_SSL="false"
export VAD_ENABLED="false"

export ASR_PROVIDER="stub"                             # или faster_whisper для реального ASR
export LLM_PROVIDER="gemma"
export LLM_MODEL_PATH="/mnt/data/models/llm/gemma-3-4b-it-Q4_K_M.gguf"
export LLM_N_GPU_LAYERS=999                            # все слои на GPU (RTX 5060 Ti 16GB)
export LLM_N_CTX=8192
export LLM_MAX_TOKENS=4096
export LLM_TEMPERATURE=0.1
export LLM_N_THREADS=8
export ENABLE_VALIDATOR=1                              # включить 2-stage validation

PYTHONPATH="/mnt/data/MAS/backend:/mnt/data/MAS" \
  python -m celery -A workers.celery_app worker \
    --loglevel=info --pool=solo
```

### Проверка результата

```bash
# После pipeline done — в validation_warnings будут структурированные флаги
curl -s http://localhost:8000/api/v1/notes/<ENCOUNTER_ID> | python3 -m json.tool | grep -A5 "validation_warnings"
```

Пример флага из hard rules:
```json
{
  "severity": "CRITICAL",
  "code": "allergy_anesthesia_conflict",
  "message": "У пациента аллергия на 'лидокаин', но для зуб 36 назначена анестезия 'Лидокаин 2%'.",
  "evidence": "allergy_anamnesis: лидокаин; anesthesia: Лидокаин 2%",
  "suggestion": "Выберите анестетик из другой группы.",
  "requires_confirmation": true,
  "source": "hard_rule"
}
```

### Hard Rules (19 правил)

| Правило | Severity | Описание |
|---|---|---|
| `allergy_anesthesia_conflict` | CRITICAL | Анестетик при аллергии на него |
| `allergy_antibiotic_conflict` | CRITICAL | Антибиотик при аллергии (по группам) |
| `allergy_nsaid_conflict` | HIGH | НПВП при аллергии |
| `allergy_latex_conflict` | HIGH | Коффердам при аллергии на латекс |
| `anticoagulant_invasive_no_coag_check` | HIGH | Антикоагулянты + инвазия без МНО |
| `nsaid_gastric_ulcer_conflict` | HIGH | НПВП при язве/гастрите |
| `pregnancy_contraindicated_drug` | CRITICAL | Препараты при беременности |
| `lactation_contraindicated_drug` | HIGH | Препараты при лактации |
| `hypertension_vasoconstrictor` | MEDIUM | Адреналин при гипертонии |
| `bisphosphonate_extraction_risk` | HIGH | Удаление при приёме бисфосфонатов |
| `eugenol_in_pulpitis` | HIGH | Эвгенол при необратимом пульпите |
| `anesthesia_missing_dose` | INFO | Анестезия без концентрации/объёма |
| `prescription_missing_dosage` | MEDIUM | Препарат без дозировки |
| `endo_missing_sealer` | INFO | Обтурация без силера |
| `endo_missing_xray` | MEDIUM | Эндо без упоминания рентгена |
| `temp_permanent_filling_conflict` | MEDIUM | Временная и постоянная пломба в один визит |
| `treatment_on_missing_tooth` | HIGH | Лечение на отсутствующем зубе |
| `duplicate_fdi` | MEDIUM | Дубликаты FDI в teeth[] |
| `antibiotic_without_clear_indication` | MEDIUM | Антибиотик без показания |

---

## ASR GPU Profiles & Benchmark

### Env-переменные для ASR

| Переменная | Значения | Default |
|---|---|---|
| `WHISPER_MODEL_SIZE` | small \| medium \| large-v3 | medium |
| `WHISPER_MODELS_DIR` | путь к директории с моделями | /mnt/data/models/whisper |
| `WHISPER_DEVICE` | cuda \| cpu | auto (torch → cuda, fallback cpu) |
| `WHISPER_COMPUTE_TYPE` | float16 \| int8 | auto (float16 for cuda, int8 for cpu) |

### a) Prefetch medium на GPU

```bash
source /mnt/data/MAS/.venv/bin/activate
python scripts/asr_prefetch.py --size medium --device cuda --compute float16 --download-root /mnt/data/models/whisper
```

### b) Prefetch large-v3 на GPU

```bash
python scripts/asr_prefetch.py --size large-v3 --device cuda --compute float16 --download-root /mnt/data/models/whisper
```

### c) Benchmark на одном WAV

```bash
python scripts/asr_benchmark.py \
  --input /path/to/test.wav \
  --models small,medium,large-v3 \
  --device cuda --compute float16 \
  --download-root /mnt/data/models/whisper
```

Выход — таблица: `model_size | device | compute | audio_sec | wall_sec | RTF | txt_len | kw_hits`

### d) Инженерная лестница моделей ASR

Порядок внедрения: **сначала стабильность пайплайна, потом качество**.

| Модель | VRAM (float16) | Русский язык | Когда использовать |
|---|---|---|---|
| **small** | ~1 GB | Быстрее, но хуже на медицинской терминологии | Отладка пайплайна, CPU fallback, ограниченная VRAM |
| **medium** | ~3 GB | Рабочая лошадка для русского — хороший баланс скорости и качества | **Рекомендуемый дефолт** для production |
| **large-v3** | ~6 GB | Максимум качества, лучшая терминология | Финальный бенчмарк, если VRAM позволяет |

Рекомендуемый профиль по умолчанию:
```
WHISPER_MODEL_SIZE=medium
WHISPER_DEVICE=cuda
WHISPER_COMPUTE_TYPE=float16
```

### e) Конкуренция за VRAM: Whisper + Gemma LLM

На RTX 5060 Ti (16 GB) Whisper и Gemma делят одну GPU. Ориентировочно:
- Gemma 3 4B-IT Q4_K_M (LLM_N_GPU_LAYERS=999): ~3-4 GB VRAM
- Whisper medium float16: ~3 GB VRAM
- Итого: ~6-7 GB — помещается, но запас невелик

При OOM или нестабильности — действовать по приоритету:

1. **Снизить `LLM_N_GPU_LAYERS`** (напр. 20-25) — частично перенести LLM на CPU, отдать VRAM Whisper
2. **`WHISPER_COMPUTE_TYPE=int8`** — вдвое меньше VRAM для ASR
3. **`WHISPER_MODEL_SIZE=small`** — ещё меньше VRAM (~1 GB)
4. **`WHISPER_DEVICE=cpu`** — полный CPU fallback (медленнее, но гарантированно стабильно)

> **Бенчмарк**: если large-v3 вызывает OOM при запуске `asr_benchmark.py` с несколькими моделями,
> запускайте его отдельно: `--models large-v3` (после выгрузки предыдущей модели).

### Удобный запуск worker

```bash
source /mnt/data/MAS/.venv/bin/activate
source scripts/dev_worker_env.sh
nohup python -m celery -A workers.celery_app worker --loglevel=info --pool=solo > /tmp/mas_worker.log 2>&1 &
```

---

## GPU следующие шаги

1. **Скачать Whisper small** (автоматически при первом запуске с `HF_HOME=/mnt/data/hf`):
   ```bash
   python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cuda', compute_type='float16', download_root='/mnt/data/hf')"
   ```

2. **Скачать Gemma 3 4B-IT GGUF** (основная модель для 2-stage pipeline):
   ```bash
   python3 -c "
   from huggingface_hub import hf_hub_download
   hf_hub_download('bartowski/gemma-3-4b-it-GGUF', 'gemma-3-4b-it-Q4_K_M.gguf', local_dir='/mnt/data/models/llm')
   "
   ```

3. **Скачать Qwen2.5-7B GGUF** (альтернативный экстрактор):
   ```bash
   python -c "
   from huggingface_hub import hf_hub_download
   for part in ['00001-of-00002', '00002-of-00002']:
       hf_hub_download('Qwen/Qwen2.5-7B-Instruct-GGUF', f'qwen2.5-7b-instruct-q4_k_m-{part}.gguf', local_dir='/mnt/data/models/llm')
   "
   ```

4. **Собрать llama-cpp-python с CUDA**:
   ```bash
   CMAKE_ARGS="-DGGML_CUDA=on" pip install --force-reinstall --no-cache-dir llama-cpp-python
   ```

---

## Критичные env-переменные

| Переменная | Значение | Примечание |
|---|---|---|
| DATABASE_URL | postgresql+asyncpg://dental:dental_secret@localhost:5433/dental_agent | asyncpg для backend, psycopg2 для sync |
| CELERY_BROKER_URL | redis://localhost:6380/0 | |
| CELERY_RESULT_BACKEND | redis://localhost:6380/1 | |
| MINIO_ENDPOINT | http://localhost:9001 | S3 API (не console) |
| LLM_PROVIDER | stub / llama_cpp / gemma | `gemma` — Gemma 3 4B-IT, 2-stage support |
| LLM_MODEL_PATH | /mnt/data/models/llm/gemma-3-4b-it-Q4_K_M.gguf | путь к GGUF |
| LLM_N_CTX | 8192 | критично — без этого JSON обрывается |
| LLM_MAX_TOKENS | 4096 | **обязательно ≥4096** для диалогов >5 мин (см. ниже) |
| LLM_N_GPU_LAYERS | 999 | полная выгрузка на GPU |
| LLM_TEMPERATURE | 0.1 | для детерминированной экстракции |
| ENABLE_VALIDATOR | 0 / 1 | 1 = включить hard rules + LLM validator |
| HF_HOME | /mnt/data/hf | все HF модели на NVMe |

---

## Известные проблемы и защиты (2026-03-05)

### 1. validate_rules: NoneType crash (исправлено)

**Симптом**: `TypeError: '>' not supported between instances of 'NoneType' and 'int'`
в `validate_rules.py` при обработке `endo_details.canals_found`.

**Причина**: LLM возвращает `"canals_found": null` — ключ есть, но значение None.
`.get("canals_found", 0)` возвращает None (default срабатывает только при отсутствии ключа).

**Защита**: все числовые сравнения через `(value or 0)`, все dict-поля через `isinstance(x, dict)`.
Добавлены unit-тесты `test_endo_canals_found_none_no_crash` и `test_endo_details_non_dict_no_crash`.

### 2. LLM JSON truncation (LLM_MAX_TOKENS)

**Симптом**: `Unterminated string starting at...` на длинных транскриптах (>5000 символов).
completion_tokens == LLM_MAX_TOKENS — модель не успела закрыть JSON.

**Причина**: дефолт LLM_MAX_TOKENS=2048 недостаточен для диалогов 10+ мин.

**Решение**: дефолт изменён на 4096 (в коде и env). Если повторяется — увеличить LLM_MAX_TOKENS.
При truncation retry не запускается (бессмысленно с тем же лимитом), логируется явное сообщение.

### 3. Postprocess: endo → tooth status correction

**Симптом**: LLM ставит `status: "missing"` зубу с `endo_details` → ложный HIGH warning
`endo_on_missing_tooth`.

**Решение**: в `extract_json.py` добавлен postprocess `_postprocess_endo_status`:
если у зуба есть `endo_details` (dict), а `status` = `missing`/`null`/`""` → status
автоматически меняется на `"present"`, в `notes` добавляется метка `[auto: status corrected...]`.
Это снижает ложные HIGH warnings.
