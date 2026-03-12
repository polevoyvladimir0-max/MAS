#!/usr/bin/env python3
"""E2E pipeline run: encounter → upload WAV → poll → fetch results.

Uses only stdlib + subprocess (curl / docker exec psql). No requests/urllib.

Usage:
    python scripts/e2e_run_real_audio.py \
        --wav "/path/to/audio.wav" \
        --tag protocol \
        --doctor-id <UUID> \
        --patient-id <UUID> \
        --outdir /mnt/data/MAS/tmp/e2e_real
"""

import argparse
import json
import subprocess
import sys
import time


API = "http://localhost:8000/api/v1"


def _curl_json(args: list[str]) -> dict:
    """Run curl and parse JSON response."""
    result = subprocess.run(
        ["curl", "-s", *args],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        print(f"  curl failed (rc={result.returncode}): {result.stderr[:300]}", file=sys.stderr)
        return {}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        print(f"  curl response not JSON: {result.stdout[:300]}", file=sys.stderr)
        return {"_raw": result.stdout[:500]}


def _sql(query: str) -> str:
    """Run SQL via docker exec psql, return stripped stdout."""
    result = subprocess.run(
        ["sudo", "docker", "exec", "-i", "dental_postgres",
         "psql", "-U", "dental", "-d", "dental_agent", "-tAc", query],
        capture_output=True, text=True, timeout=10,
    )
    return result.stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="E2E real audio pipeline run")
    parser.add_argument("--wav", required=True, help="Path to WAV file")
    parser.add_argument("--tag", required=True, help="Run tag (e.g. protocol, dialog)")
    parser.add_argument("--doctor-id", required=True, help="Doctor UUID")
    parser.add_argument("--patient-id", required=True, help="Patient UUID")
    parser.add_argument("--outdir", default="/mnt/data/MAS/tmp/e2e_real", help="Output directory")
    args = parser.parse_args()

    print(f"\n{'='*60}")
    print(f"E2E RUN: tag={args.tag}  wav={args.wav}")
    print(f"{'='*60}")

    # ── 1. Create encounter ──────────────────────────────────────
    print("\n[1] Creating encounter...")
    enc = _curl_json([
        "-X", "POST", f"{API}/encounters/",
        "-H", "Content-Type: application/json",
        "-d", json.dumps({"doctor_id": args.doctor_id}),
    ])
    encounter_id = enc.get("id")
    if not encounter_id:
        print(f"  FAIL: no encounter_id in response: {enc}", file=sys.stderr)
        sys.exit(1)
    print(f"  encounter_id={encounter_id}")

    # ── 2. Set processing + patient_id ───────────────────────────
    print("[2] Setting status=processing + patient_id...")
    _sql(f"UPDATE encounters SET status='processing', patient_id='{args.patient_id}' WHERE id='{encounter_id}';")
    status_check = _sql(f"SELECT status FROM encounters WHERE id='{encounter_id}';")
    print(f"  status={status_check}")

    # ── 3. Upload audio ──────────────────────────────────────────
    print("[3] Uploading audio...")
    t_upload = time.monotonic()
    upload = _curl_json([
        "-X", "POST", f"{API}/capture/upload",
        "-H", "x-capture-key: dev-secret-key",
        "-F", f"encounter_id={encounter_id}",
        "-F", f"file=@{args.wav};type=application/octet-stream",
        "-F", f"device_info=e2e-real-{args.tag}",
    ])
    job_id = upload.get("pipeline_job_id")
    if not job_id:
        print(f"  FAIL: no pipeline_job_id in response: {upload}", file=sys.stderr)
        sys.exit(1)
    print(f"  pipeline_job_id={job_id}")

    # ── 4. Poll pipeline ─────────────────────────────────────────
    print("[4] Polling pipeline (max 600s)...")
    max_wait = 600
    interval = 5
    elapsed = 0
    final_status = "unknown"

    while elapsed < max_wait:
        time.sleep(interval)
        elapsed += interval
        job = _curl_json([f"{API}/pipeline/{job_id}"])
        st = job.get("status", "unknown")
        step = job.get("current_step", "")
        print(f"  {elapsed:>4}s  status={st}  step={step}")

        if st == "done":
            final_status = "done"
            break
        elif st == "error":
            final_status = "error"
            break

    total_wall_s = time.monotonic() - t_upload

    if final_status not in ("done", "error"):
        final_status = "timeout"
        print(f"  TIMEOUT after {max_wait}s")

    print(f"\n  Pipeline: {final_status} in {total_wall_s:.1f}s")

    # ── 5. Fetch results ─────────────────────────────────────────
    print("[5] Fetching results...")
    job_json = _curl_json([f"{API}/pipeline/{job_id}"])
    note_json = _curl_json([f"{API}/notes/{encounter_id}"])

    # Save artifacts
    with open(f"{args.outdir}/{args.tag}_job.json", "w") as f:
        json.dump(job_json, f, ensure_ascii=False, indent=2)
    with open(f"{args.outdir}/{args.tag}_note.json", "w") as f:
        json.dump(note_json, f, ensure_ascii=False, indent=2)
    print(f"  Saved {args.tag}_job.json, {args.tag}_note.json")

    # ── 6. Worker log excerpt ────────────────────────────────────
    print("[6] Extracting worker log excerpt...")
    excerpt_path = f"{args.outdir}/worker_excerpt_{args.tag}.log"
    subprocess.run(
        f"grep '{job_id}' /tmp/mas_worker.log > '{excerpt_path}' 2>/dev/null || true",
        shell=True,
    )
    excerpt_lines = 0
    try:
        with open(excerpt_path) as f:
            excerpt_lines = sum(1 for _ in f)
    except Exception:
        pass
    print(f"  Worker excerpt: {excerpt_lines} lines")

    if final_status == "error":
        err_log = f"{args.outdir}/worker_tail_{args.tag}.log"
        subprocess.run(f"tail -200 /tmp/mas_worker.log > '{err_log}'", shell=True)
        print(f"  Error: saved worker tail to {err_log}")

    # ── 7. Summary ───────────────────────────────────────────────
    print(f"\n{'─'*60}")
    print(f"TAG:            {args.tag}")
    print(f"STATUS:         {final_status}")
    print(f"TOTAL WALL:     {total_wall_s:.1f}s")
    print(f"ENCOUNTER:      {encounter_id}")
    print(f"JOB:            {job_id}")

    draft = note_json.get("draft_json") or {}
    warnings = note_json.get("validation_warnings") or []
    transcript = note_json.get("transcript_text") or ""
    teeth = draft.get("teeth") or []
    prescriptions = draft.get("prescriptions") or []

    print(f"TRANSCRIPT LEN: {len(transcript)}")
    print(f"TEETH COUNT:    {len(teeth)}")
    print(f"PRESCRIPTIONS:  {len(prescriptions)}")
    print(f"WARNINGS:       {len(warnings)}")
    if warnings:
        codes = [w.get("code", "?") for w in warnings[:10]]
        print(f"TOP CODES:      {codes}")
    print(f"{'─'*60}\n")

    # Write machine-readable summary line
    summary = {
        "tag": args.tag,
        "wav": args.wav,
        "encounter_id": encounter_id,
        "job_id": job_id,
        "pipeline_status": final_status,
        "total_wall_s": round(total_wall_s, 1),
        "transcript_len": len(transcript),
        "teeth_count": len(teeth),
        "prescriptions_count": len(prescriptions),
        "warnings_count": len(warnings),
        "top_codes": [w.get("code", "?") for w in warnings[:10]],
        "note_status": note_json.get("status"),
    }
    with open(f"{args.outdir}/{args.tag}_summary.json", "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    sys.exit(0 if final_status == "done" else 2)


if __name__ == "__main__":
    main()
