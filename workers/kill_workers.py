#!/usr/bin/env python3
"""Kill old celery workers and check status."""
import os
import signal
import time

pids = [1117257, 1336905, 1336916]

print("Sending SIGTERM to old workers...")
for pid in pids:
    try:
        os.kill(pid, signal.SIGTERM)
        print(f"  SIGTERM -> PID {pid}")
    except ProcessLookupError:
        print(f"  PID {pid}: not found (already dead)")
    except PermissionError:
        print(f"  PID {pid}: permission denied")
    except Exception as e:
        print(f"  PID {pid}: error: {e}")

print("Waiting 3 seconds...")
time.sleep(3)

print("Checking which are still alive...")
still_alive = []
for pid in pids:
    try:
        os.kill(pid, 0)
        print(f"  PID {pid}: still alive")
        still_alive.append(pid)
    except ProcessLookupError:
        print(f"  PID {pid}: dead")

if still_alive:
    print(f"Sending SIGKILL to {still_alive}...")
    for pid in still_alive:
        try:
            os.kill(pid, signal.SIGKILL)
            print(f"  SIGKILL -> PID {pid}")
        except Exception as e:
            print(f"  PID {pid}: SIGKILL error: {e}")

print("Done killing workers.")
