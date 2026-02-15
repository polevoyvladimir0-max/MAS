"""WebSocket client that listens for start/stop commands from the backend."""

import asyncio
import json
import logging
import uuid

import httpx
import websockets

from agent.config import settings
from agent.recorder import AudioRecorder
from agent.storage import upload_audio

logger = logging.getLogger(__name__)


async def notify_backend_upload(encounter_id: str, file_uri: str) -> None:
    """Notify backend that audio has been uploaded."""
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{settings.BACKEND_URL}/api/v1/capture/upload",
            json={"encounter_id": encounter_id, "file_uri": file_uri},
        )
        logger.info("Backend upload notification: %d", resp.status_code)


async def run_agent() -> None:
    """Main agent loop: connect to WS, listen for commands, record & upload."""
    recorder = AudioRecorder()

    while True:
        try:
            logger.info("Connecting to %s ...", settings.WS_URL)
            async with websockets.connect(settings.WS_URL) as ws:
                logger.info("Connected to backend WebSocket")

                async for raw_message in ws:
                    message = json.loads(raw_message)
                    command = message.get("command")
                    encounter_id = message.get("encounter_id")

                    logger.info("Received command=%s encounter=%s", command, encounter_id)

                    if command == "start" and encounter_id:
                        recorder.start()
                        await ws.send(json.dumps({
                            "status": "recording",
                            "encounter_id": encounter_id,
                        }))

                    elif command == "stop" and encounter_id:
                        wav_data = recorder.stop()
                        if wav_data:
                            object_key = f"{encounter_id}/{uuid.uuid4()}.wav"
                            file_uri = upload_audio(wav_data, object_key)
                            await notify_backend_upload(encounter_id, file_uri)
                            await ws.send(json.dumps({
                                "status": "uploaded",
                                "encounter_id": encounter_id,
                                "file_uri": file_uri,
                            }))
                        else:
                            await ws.send(json.dumps({
                                "status": "error",
                                "encounter_id": encounter_id,
                                "detail": "No audio data captured",
                            }))

        except (websockets.ConnectionClosed, ConnectionRefusedError, OSError) as e:
            logger.warning("Connection lost (%s), reconnecting in 5s...", e)
            await asyncio.sleep(5)
