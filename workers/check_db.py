#!/usr/bin/env python3
"""Check DB state of encounters and pipeline jobs."""
import sys
import os

# Add MAS to path
sys.path.insert(0, '/mnt/data/MAS/workers')
sys.path.insert(0, '/mnt/data/MAS/backend')

import psycopg2
import json

conn = psycopg2.connect(host="127.0.0.1", port=5433, dbname="dental", user="postgres", password="postgres")
cur = conn.cursor()

print("=== Recent Encounters ===")
cur.execute("""
    SELECT id, status, created_at
    FROM encounters
    ORDER BY created_at DESC
    LIMIT 5
""")
rows = cur.fetchall()
for r in rows:
    print(f"  enc={r[0]}, status={r[1]}, created={r[2]}")

print()
print("=== Stuck encounter 1743d429 ===")
cur.execute("""
    SELECT id, status, created_at
    FROM encounters
    WHERE id='1743d429-654b-438d-856d-57d4df05a87d'
""")
row = cur.fetchone()
if row:
    print(f"  enc={row[0]}, status={row[1]}, created={row[2]}")
else:
    print("  NOT FOUND")

print()
print("=== Pipeline jobs for 1743d429 ===")
cur.execute("""
    SELECT id, status, current_step, error_message, audio_record_id, clinical_note_id
    FROM pipeline_jobs
    WHERE encounter_id='1743d429-654b-438d-856d-57d4df05a87d'
    ORDER BY created_at DESC
""")
rows = cur.fetchall()
for r in rows:
    print(f"  job={r[0]}, status={r[1]}, step={r[2]}, error={r[3]}")
    print(f"    audio_record_id={r[4]}, note_id={r[5]}")

print()
print("=== Clinics ===")
cur.execute("SELECT id, name FROM clinics LIMIT 3")
rows = cur.fetchall()
for r in rows:
    print(f"  clinic={r[0]}, name={r[1]}")

print()
print("=== Users ===")
cur.execute("SELECT id, email, role FROM users LIMIT 5")
rows = cur.fetchall()
for r in rows:
    print(f"  user={r[0]}, email={r[1]}, role={r[2]}")

print()
print("=== Patients ===")
cur.execute("SELECT id, full_name FROM patients LIMIT 3")
rows = cur.fetchall()
for r in rows:
    print(f"  patient={r[0]}, name={r[1]}")

conn.close()
print("Done.")
