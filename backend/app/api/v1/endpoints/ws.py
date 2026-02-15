"""WebSocket signaling — capture-agent connects here, backend pushes commands."""

import logging

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import async_session_factory
from app.models.encounter import Encounter

logger = logging.getLogger(__name__)


# ── Connection Manager ────────────────────────────────────────────────────────


class CaptureConnectionManager:
    """Manages WebSocket connections from capture-agents, keyed by qr_token."""

    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}

    async def connect(self, qr_token: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections[qr_token] = websocket
        logger.info("Capture agent connected: qr_token=%s", qr_token)

    async def disconnect(self, qr_token: str) -> None:
        self._connections.pop(qr_token, None)
        logger.info("Capture agent disconnected: qr_token=%s", qr_token)

    async def send_command(self, qr_token: str, command: dict) -> bool:
        """Send command to capture-agent. Returns False if not connected."""
        ws = self._connections.get(qr_token)
        if ws is None:
            return False
        try:
            await ws.send_json(command)
            logger.info("Sent command to qr_token=%s: %s", qr_token, command)
            return True
        except Exception:
            logger.warning(
                "Failed to send command to qr_token=%s, removing connection", qr_token
            )
            self._connections.pop(qr_token, None)
            return False

    def is_connected(self, qr_token: str) -> bool:
        return qr_token in self._connections


# Singleton
capture_manager = CaptureConnectionManager()


# ── WebSocket endpoint ────────────────────────────────────────────────────────


async def _validate_qr_token(qr_token: str, db: AsyncSession) -> Encounter | None:
    """Validate that qr_token points to existing, non-deleted encounter."""
    result = await db.execute(
        select(Encounter).where(
            Encounter.qr_token == qr_token,
            Encounter.is_deleted == False,  # noqa: E712
        )
    )
    return result.scalar_one_or_none()


async def websocket_capture_endpoint(websocket: WebSocket, qr_token: str) -> None:
    """WS /api/v1/ws/capture/{qr_token} — capture-agent connection."""
    # Validate qr_token
    async with async_session_factory() as db:
        encounter = await _validate_qr_token(qr_token, db)

    # NOTE: encounter is detached — session is closed.
    # Do NOT access lazy-loaded relationships (e.g. encounter.patient).
    # Only use for None-check. If more data needed, open new session.
    if encounter is None:
        await websocket.close(code=4004, reason="Encounter not found")
        logger.warning("WS rejected: qr_token=%s not found", qr_token)
        return

    await capture_manager.connect(qr_token, websocket)
    try:
        # TODO: implement heartbeat timeout (Phase 3.1).
        # If no message received within 30s, consider agent dead and disconnect.
        # Options: asyncio.wait_for() wrapper, or periodic ping/pong via Starlette.
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")
            if msg_type == "status":
                logger.debug(
                    "Agent status qr_token=%s: recording=%s duration=%s",
                    qr_token,
                    data.get("recording"),
                    data.get("duration_sec"),
                )
            else:
                logger.debug("Agent message qr_token=%s: %s", qr_token, data)
    except WebSocketDisconnect:
        logger.info("Agent disconnected normally: qr_token=%s", qr_token)
    except Exception:
        logger.exception("Unexpected WS error for qr_token=%s", qr_token)
    finally:
        await capture_manager.disconnect(qr_token)
