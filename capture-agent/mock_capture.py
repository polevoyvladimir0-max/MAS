#!/usr/bin/env python3
"""Mock capture-agent — simulates mini-PC behavior for development/testing.

Usage:
    QR_TOKEN=xxx CAPTURE_API_KEY=dev-secret-key python mock_capture.py

Or with defaults:
    python mock_capture.py --qr-token xxx
"""

import argparse
import asyncio
import json
import logging
import os
import sys
from uuid import uuid4

import httpx
import websockets

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("mock_capture")

# ── Configuration ─────────────────────────────────────────────────────────────

BACKEND_HTTP = os.environ.get("BACKEND_URL", "http://localhost:8000")
BACKEND_WS = os.environ.get("BACKEND_WS_URL", "ws://localhost:8000")
QR_TOKEN = os.environ.get("QR_TOKEN", "")
CAPTURE_API_KEY = os.environ.get("CAPTURE_API_KEY", "dev-secret-key")
HEARTBEAT_INTERVAL = 10  # seconds
STATUS_INTERVAL = 2  # seconds while recording


# ── Mock capture logic ────────────────────────────────────────────────────────


def generate_dummy_opus(size_bytes: int = 1024) -> bytes:
    """Generate dummy bytes pretending to be an .opus file."""
    # OggS magic header + random data
    header = b"OggS\x00\x02"
    return header + os.urandom(size_bytes - len(header))


async def upload_audio(encounter_id: str, audio_data: bytes) -> dict:
    """Upload dummy audio via POST /api/v1/capture/upload."""
    url = f"{BACKEND_HTTP}/api/v1/capture/upload"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            url,
            files={"file": (f"{uuid4()}.opus", audio_data, "audio/opus")},
            data={"encounter_id": encounter_id},
            headers={"X-Capture-Key": CAPTURE_API_KEY},
        )
    if resp.status_code == 200:
        logger.info("Upload success: %s", resp.json())
    else:
        logger.error("Upload failed (%d): %s", resp.status_code, resp.text)
    return resp.json() if resp.status_code == 200 else {}


async def run_agent(qr_token: str) -> None:
    """Main agent loop — connect WS, heartbeat, handle commands."""
    ws_url = f"{BACKEND_WS}/api/v1/ws/capture/{qr_token}"

    while True:
        try:
            logger.info("Connecting to %s ...", ws_url)
            async with websockets.connect(ws_url) as ws:
                logger.info("Connected! Entering idle heartbeat loop.")

                recording = False
                encounter_id: str | None = None
                duration_sec = 0

                async def heartbeat_loop():
                    """Send periodic status updates."""
                    nonlocal duration_sec
                    while True:
                        if recording:
                            duration_sec += STATUS_INTERVAL
                            msg = {
                                "type": "status",
                                "recording": True,
                                "duration_sec": duration_sec,
                            }
                            await ws.send(json.dumps(msg))
                            logger.info("Status: recording, duration=%ds", duration_sec)
                            await asyncio.sleep(STATUS_INTERVAL)
                        else:
                            msg = {"type": "status", "recording": False}
                            await ws.send(json.dumps(msg))
                            logger.debug("Heartbeat: idle")
                            await asyncio.sleep(HEARTBEAT_INTERVAL)

                heartbeat_task = asyncio.create_task(heartbeat_loop())

                try:
                    async for raw_message in ws:
                        message = json.loads(raw_message)
                        command = message.get("command")
                        logger.info("Received command: %s", message)

                        if command == "start_recording":
                            recording = True
                            duration_sec = 0
                            encounter_id = message.get("encounter_id")
                            logger.info(
                                "Recording started for encounter %s", encounter_id
                            )

                        elif command == "stop_recording":
                            recording = False
                            logger.info("Recording stopped.")

                            if encounter_id:
                                # Generate dummy audio and upload
                                audio_data = generate_dummy_opus(1024)
                                logger.info(
                                    "Uploading dummy audio (%d bytes) for encounter %s",
                                    len(audio_data),
                                    encounter_id,
                                )
                                await upload_audio(encounter_id, audio_data)

                            encounter_id = None
                            duration_sec = 0
                finally:
                    heartbeat_task.cancel()
                    try:
                        await heartbeat_task
                    except asyncio.CancelledError:
                        pass

        except (
            websockets.ConnectionClosed,
            ConnectionRefusedError,
            OSError,
        ) as exc:
            logger.warning("Connection lost (%s), reconnecting in 5s...", exc)
            await asyncio.sleep(5)


# ── CLI entrypoint ────────────────────────────────────────────────────────────


def main() -> None:
    parser = argparse.ArgumentParser(description="Mock Capture Agent")
    parser.add_argument(
        "--qr-token",
        default=QR_TOKEN,
        help="QR token of the encounter (or set QR_TOKEN env var)",
    )
    args = parser.parse_args()

    qr_token = args.qr_token
    if not qr_token:
        logger.error("QR_TOKEN is required. Set env var or use --qr-token.")
        sys.exit(1)

    logger.info("Starting mock capture agent for qr_token=%s", qr_token)
    logger.info("Backend HTTP: %s", BACKEND_HTTP)
    logger.info("Capture API Key: %s***", CAPTURE_API_KEY[:4])

    try:
        asyncio.run(run_agent(qr_token))
    except KeyboardInterrupt:
        logger.info("Shutting down mock capture agent.")


if __name__ == "__main__":
    main()
