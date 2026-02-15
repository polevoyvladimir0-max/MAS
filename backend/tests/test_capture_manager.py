"""Unit tests for CaptureConnectionManager."""

import asyncio

import pytest
from unittest.mock import AsyncMock, MagicMock

from app.api.v1.endpoints.ws import CaptureConnectionManager


@pytest.mark.asyncio
class TestCaptureConnectionManager:

    async def test_connect_and_is_connected(self):
        manager = CaptureConnectionManager()
        ws = AsyncMock()
        await manager.connect("token_abc", ws)

        assert manager.is_connected("token_abc") is True
        assert manager.is_connected("token_xyz") is False

    async def test_disconnect(self):
        manager = CaptureConnectionManager()
        ws = AsyncMock()
        await manager.connect("token_abc", ws)
        assert manager.is_connected("token_abc") is True

        await manager.disconnect("token_abc")
        assert manager.is_connected("token_abc") is False

    async def test_disconnect_unknown_token_no_error(self):
        manager = CaptureConnectionManager()
        await manager.disconnect("nonexistent")  # should not raise

    async def test_send_command_success(self):
        manager = CaptureConnectionManager()
        ws = AsyncMock()
        await manager.connect("token_abc", ws)

        result = await manager.send_command(
            "token_abc", {"command": "start_recording"}
        )
        assert result is True
        ws.send_json.assert_awaited_once_with({"command": "start_recording"})

    async def test_send_command_not_connected(self):
        manager = CaptureConnectionManager()
        result = await manager.send_command(
            "token_abc", {"command": "start_recording"}
        )
        assert result is False

    async def test_send_command_ws_error_removes_connection(self):
        manager = CaptureConnectionManager()
        ws = AsyncMock()
        ws.send_json.side_effect = RuntimeError("connection lost")
        await manager.connect("token_abc", ws)

        result = await manager.send_command(
            "token_abc", {"command": "start_recording"}
        )
        assert result is False
        # Connection should be removed after failure
        assert manager.is_connected("token_abc") is False

    async def test_multiple_connections(self):
        manager = CaptureConnectionManager()
        ws1 = AsyncMock()
        ws2 = AsyncMock()
        await manager.connect("token_1", ws1)
        await manager.connect("token_2", ws2)

        assert manager.is_connected("token_1") is True
        assert manager.is_connected("token_2") is True

        await manager.disconnect("token_1")
        assert manager.is_connected("token_1") is False
        assert manager.is_connected("token_2") is True

    async def test_reconnect_replaces_old_ws(self):
        manager = CaptureConnectionManager()
        ws_old = AsyncMock()
        ws_new = AsyncMock()

        await manager.connect("token_abc", ws_old)
        await manager.connect("token_abc", ws_new)

        # Should use new WebSocket
        await manager.send_command("token_abc", {"command": "test"})
        ws_new.send_json.assert_awaited_once()
        ws_old.send_json.assert_not_awaited()
