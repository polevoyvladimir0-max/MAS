"""
E2E NSAID pipeline test using STUB ASR.

Kills old workers, starts a new worker with ASR_PROVIDER=stub and injects
the NSAID transcript. Runs the full pipeline and checks for
nsaid_gastric_ulcer_conflict validation flag.

Run with (all tests):
  cd /mnt/data/MAS && PYTHONPATH=/mnt/data/MAS/backend:/mnt/data/MAS \\
      /mnt/data/MAS/.venv/bin/python -m pytest workers/tests/ -v --tb=short -q
"""
import os
import json
import signal
import subprocess
import struct
import time

import pytest

# ── Constants ─────────────────────────────────────────────────────────────────

NSAID_TRANSCRIPT = (
    "Пациент сообщает: в анамнезе язва желудка. "
    "Назначаю ибупрофен четыреста миллиграмм три раза в день после еды."
)

# DB credentials
_DB_OPTS = [
    dict(host="127.0.0.1", port=5433, dbname="dental",
         user="postgres", password="postgres"),
]

API_BASE = "http://127.0.0.1:8000/api/v1"
WORKER_LOG = "/tmp/mas_worker_nsaid2.log"
STATE_FILE = "/tmp/e2e_nsaid2_state.json"
RESULT_FILE = "/mnt/data/MAS/tmp/e2e_nsaid_result.json"

# PIDs of old workers to kill (cleared at runtime via pgrep)
OLD_WORKER_PIDS: list[int] = []


def get_db_conn():
    """Return a working psycopg2 connection (tries multiple credential sets)."""
    import psycopg2
    last_exc = None
    for params in _DB_OPTS:
        try:
            conn = psycopg2.connect(**params)
            return conn
        except Exception as e:
            last_exc = e
    raise RuntimeError(f"Could not connect to DB. Last error: {last_exc}")


# ── Module-level worker process ───────────────────────────────────────────────

_worker_proc = None


# ── Step 1: Kill old workers ──────────────────────────────────────────────────

def test_step1_kill_old_workers():
    """Kill old Celery workers (PIDs 1474128, 1474134) and any others found."""
    print("\n=== Step 1: Kill old Celery workers ===")

    # Find all running celery workers via pgrep
    try:
        result = subprocess.run(['pgrep', '-f', 'celery.*workers.celery_app'],
                                capture_output=True, text=True)
        found_pids = [int(p) for p in result.stdout.strip().split()
                      if p.strip().isdigit()]
    except Exception as e:
        print(f"pgrep failed: {e}")
        found_pids = []

    all_pids = list(set(found_pids + OLD_WORKER_PIDS))
    print(f"PIDs to kill: {all_pids}")

    for pid in all_pids:
        try:
            os.kill(pid, signal.SIGKILL)
            print(f"  SIGKILL -> PID {pid}: sent")
        except ProcessLookupError:
            print(f"  PID {pid}: not found (already dead)")
        except PermissionError:
            print(f"  PID {pid}: permission denied")
        except Exception as e:
            print(f"  PID {pid}: error: {e}")

    print("Waiting 3s for workers to die...")
    time.sleep(3)

    # Verify
    still_alive = []
    for pid in all_pids:
        try:
            os.kill(pid, 0)
            print(f"  PID {pid}: STILL ALIVE")
            still_alive.append(pid)
        except ProcessLookupError:
            print(f"  PID {pid}: confirmed dead")
        except PermissionError:
            pass

    if still_alive:
        print(f"WARNING: PIDs still alive: {still_alive}")
    print("Step 1 done.")


# ── Step 2: Start new worker with stub ASR ───────────────────────────────────

def test_step2_start_stub_worker():
    """Start a new Celery worker with STUB ASR and NSAID transcript."""
    global _worker_proc
    print("\n=== Step 2: Start new worker with STUB ASR ===")
    print(f"NSAID transcript: {NSAID_TRANSCRIPT}")

    # Use the same config as workers/start_worker.sh (canonical configuration)
    worker_env = {
        **os.environ,
        'ASR_PROVIDER': 'stub',
        'STUB_ASR_TRANSCRIPT': NSAID_TRANSCRIPT,
        'LLM_PROVIDER': 'gemma',
        'LLM_MODEL_PATH': '/mnt/data/models/llm/gemma-3-4b-it-Q4_K_M.gguf',
        'LLM_N_GPU_LAYERS': '999',
        'LLM_N_CTX': '8192',
        'LLM_MAX_TOKENS': '2048',
        'LLM_TEMPERATURE': '0',
        'ENABLE_VALIDATOR': '1',
        'DATABASE_URL': 'postgresql://postgres:postgres@127.0.0.1:5433/dental',
        'REDIS_URL': 'redis://127.0.0.1:6380/0',
        'MINIO_ENDPOINT': '127.0.0.1:9001',
        'MINIO_ACCESS_KEY': 'minioadmin',
        'MINIO_SECRET_KEY': 'minioadmin',
        'MINIO_BUCKET': 'encounters',
    }

    log_file = open(WORKER_LOG, 'w')
    proc = subprocess.Popen(
        ['/mnt/data/MAS/.venv/bin/celery', '-A', 'workers.celery_app', 'worker',
         '--loglevel=info', '--concurrency=1'],
        cwd='/mnt/data/MAS',
        env=worker_env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    _worker_proc = proc
    print(f"Worker PID: {proc.pid}")
    print("Waiting 20s for initialization...")
    time.sleep(20)

    if proc.poll() is not None:
        with open(WORKER_LOG) as f:
            log = f.read()
        pytest.fail(f"Worker exited early (code {proc.returncode}).\nLog:\n{log[-3000:]}")

    with open(WORKER_LOG) as f:
        log = f.read()

    if 'ready' not in log.lower():
        print("Worker not ready yet, waiting 10 more seconds...")
        time.sleep(10)
        with open(WORKER_LOG) as f:
            log = f.read()

    print("Worker log (last 500 chars):")
    print(log[-500:])

    assert 'ready' in log.lower() or 'celery@' in log, \
        f"Worker not ready. Log tail:\n{log[-1000:]}"
    print(f"Worker PID={proc.pid} is READY with STUB ASR")

    # Save PID for reference
    state = {'worker_pid': proc.pid}
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f)


# ── Step 3: Create encounter and upload audio ─────────────────────────────────

def test_step3_create_encounter_and_upload():
    """Create a new encounter (with correct doctor_id) and upload a dummy WAV."""
    import httpx

    print("\n=== Step 3: Create encounter and upload audio ===")

    # Load state
    state = {}
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            state = json.load(f)

    # Get doctor_id from an existing encounter in the DB
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT doctor_id FROM encounters
        WHERE doctor_id IS NOT NULL
        ORDER BY created_at DESC LIMIT 1
    """)
    row = cur.fetchone()
    assert row is not None, "No encounters with doctor_id found. Run seed first."
    doctor_id = str(row[0])
    print(f"Using doctor_id: {doctor_id}")
    conn.close()

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        # Create encounter with doctor_id
        r = client.post(
            f"{API_BASE}/encounters/",
            json={"doctor_id": doctor_id},
            headers={"Content-Type": "application/json"},
        )
        assert r.status_code in (200, 201), \
            f"Create encounter failed: {r.status_code} {r.text}"
        enc = r.json()
        enc_id = enc.get("id") or enc.get("encounter_id")
        assert enc_id, f"No encounter ID in response: {enc}"
        print(f"Encounter ID: {enc_id}")
        print(f"Status: {enc.get('status')}")

        # Set encounter status to 'processing' so capture/upload accepts it
        conn = get_db_conn()
        cur = conn.cursor()
        cur.execute("UPDATE encounters SET status='processing' WHERE id=%s",
                    (enc_id,))
        conn.commit()
        conn.close()
        print(f"Set encounter {enc_id} to status='processing'")

        # Find or create WAV file (content doesn't matter - stub ASR ignores it)
        wav_candidates = ['/tmp/nsaid.wav', '/tmp/test_audio.wav', '/tmp/test_tts.wav']
        wav_path = next(
            (p for p in wav_candidates
             if os.path.exists(p) and os.path.getsize(p) > 1000),
            None
        )
        if not wav_path:
            # Create minimal valid 1-second silence WAV (16kHz mono 16-bit)
            data_size = 16000 * 2
            wav_data = bytearray()
            wav_data += b'RIFF'
            wav_data += struct.pack('<I', 36 + data_size)
            wav_data += b'WAVE'
            wav_data += b'fmt '
            wav_data += struct.pack('<I', 16)
            wav_data += struct.pack('<H', 1)    # PCM
            wav_data += struct.pack('<H', 1)    # mono
            wav_data += struct.pack('<I', 16000)  # sample rate
            wav_data += struct.pack('<I', 32000)  # byte rate
            wav_data += struct.pack('<H', 2)    # block align
            wav_data += struct.pack('<H', 16)   # bits per sample
            wav_data += b'data'
            wav_data += struct.pack('<I', data_size)
            wav_data += b'\x00' * data_size
            wav_path = '/tmp/silence_nsaid.wav'
            with open(wav_path, 'wb') as wf:
                wf.write(wav_data)
            print(f"Created silence WAV: {wav_path} ({len(wav_data)} bytes)")
        else:
            print(f"Using WAV: {wav_path} ({os.path.getsize(wav_path)} bytes)")

        # Upload audio (capture/upload endpoint — auth via X-Capture-Key)
        with open(wav_path, 'rb') as audio_f:
            r2 = client.post(
                f"{API_BASE}/capture/upload",
                headers={"X-Capture-Key": "dev-secret-key"},
                data={"encounter_id": enc_id},
                files={"file": ("audio.wav", audio_f, "audio/wav")},
            )
        assert r2.status_code in (200, 201), \
            f"Upload failed: {r2.status_code} {r2.text}"
        upload_resp = r2.json()
        pipeline_job_id = upload_resp.get('pipeline_job_id')
        print(f"Upload OK. Pipeline job: {pipeline_job_id}")

    # Save state
    state.update({'enc_id': enc_id, 'job_id': pipeline_job_id})
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f)
    print(f"State saved: {state}")


# ── Step 4: Poll for completion ───────────────────────────────────────────────

def test_step4_poll_results():
    """Poll DB for pipeline completion and verify NSAID warning fires."""
    if not os.path.exists(STATE_FILE):
        pytest.skip("State file not found - run test_step3 first")

    with open(STATE_FILE) as f:
        state = json.load(f)
    enc_id = state.get('enc_id')
    assert enc_id, "No enc_id in state file"
    print(f"\n=== Step 4: Polling for encounter {enc_id} ===")
    print(f"(Worker PID: {state.get('worker_pid', 'unknown')})")
    print(f"(Transcript: {NSAID_TRANSCRIPT[:80]}...)")

    conn = get_db_conn()
    cur = conn.cursor()
    start = time.time()
    last_status = None

    while time.time() - start < 300:
        cur.execute("""
            SELECT pj.status, pj.error_message, cn.validation_warnings, pj.current_step
            FROM pipeline_jobs pj
            LEFT JOIN clinical_notes cn ON cn.encounter_id = pj.encounter_id
            WHERE pj.encounter_id=%s
            ORDER BY pj.created_at DESC LIMIT 1
        """, (enc_id,))
        row = cur.fetchone()
        if not row:
            elapsed = time.time() - start
            print(f"[{elapsed:.0f}s] No pipeline job found for encounter yet...")
            time.sleep(10)
            continue
        enc_status, error_msg, warnings, step = row
        elapsed = time.time() - start
        if enc_status != last_status:
            print(f"[{elapsed:.0f}s] status changed: {enc_status}  step={step}")
            last_status = enc_status
        if enc_status in ('done', 'error', 'failed'):
            print(f"\n=== FINAL STATUS: {enc_status} (elapsed: {elapsed:.1f}s) ===")

            # Parse warnings
            w = []
            if warnings:
                if isinstance(warnings, list):
                    w = warnings
                elif isinstance(warnings, str):
                    w = json.loads(warnings)
                else:
                    w = warnings

            print(f"validation_warnings: {len(w)} flag(s)")
            for flag in w:
                print(f"  code={flag.get('code')}  severity={flag.get('severity')}  "
                      f"source={flag.get('source')}")
                print(f"  message={flag.get('message','')[:120]}")

            # Look for NSAID / gastric ulcer flag
            nsaid_flag = [
                f for f in w
                if 'nsaid' in f.get('code', '').lower()
                or 'ulcer' in f.get('code', '').lower()
                or 'gastric' in f.get('code', '').lower()
                or 'nsaid' in f.get('message', '').lower()
            ]
            found_codes = sorted({f.get('code', '') for f in w})
            if nsaid_flag:
                print(f"\n*** NSAID_GASTRIC_ULCER FLAG FIRED ***")
                print(json.dumps(nsaid_flag[0], ensure_ascii=False, indent=2))
            else:
                print(f"\n--- nsaid_gastric_ulcer_conflict NOT found ---")
                print(f"All codes: {found_codes}")

            # Persist result
            result = {
                "encounter_id": enc_id,
                "worker_pid": state.get('worker_pid'),
                "status": enc_status,
                "validation_warnings": w,
                "elapsed_s": round(elapsed, 1),
                "transcript_injected": NSAID_TRANSCRIPT,
                "nsaid_flag_fired": bool(nsaid_flag),
            }
            os.makedirs('/mnt/data/MAS/tmp', exist_ok=True)
            with open(RESULT_FILE, 'w') as rf:
                json.dump(result, rf, ensure_ascii=False, indent=2)
            print(f"\nResult saved to {RESULT_FILE}")
            conn.close()

            # Assertions
            assert enc_status == 'done', \
                f"Pipeline status={enc_status}, expected 'done'"
            assert nsaid_flag, (
                f"Expected nsaid_gastric_ulcer_conflict flag but got codes: "
                f"{found_codes}\n"
                f"Full warnings:\n{json.dumps(w, ensure_ascii=False, indent=2)}"
            )
            print("\n*** E2E TEST PASSED: nsaid_gastric_ulcer_conflict fired! ***")
            return
        time.sleep(10)

    conn.close()
    pytest.fail(
        f"Pipeline did not complete within 300s. Last status: {last_status}"
    )


# ── Step 5: Worker log summary ────────────────────────────────────────────────

def test_step5_log_summary():
    """Print relevant lines from worker log."""
    print(f"\n=== Step 5: Worker log summary ({WORKER_LOG}) ===")
    if not os.path.exists(WORKER_LOG):
        print("Worker log not found.")
        return

    with open(WORKER_LOG) as f:
        lines = f.readlines()

    keywords = ['ready', 'error', 'traceback', 'asr', 'extract', 'validat',
                'nsaid', 'ulcer', 'gemma', 'stub', 'llm done', 'llm failed']
    filtered = [ln.rstrip() for ln in lines
                if any(k in ln.lower() for k in keywords)]
    print(f"Matching lines ({len(filtered)} total, showing last 30):")
    for line in filtered[-30:]:
        print(line)
