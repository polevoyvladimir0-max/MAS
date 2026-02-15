"""Whisper ASR provider — Phase 4B placeholder."""

from workers.providers.base import ASRProvider, ASRResult


class WhisperASRProvider(ASRProvider):
    """faster-whisper based ASR provider. Implemented in Phase 4B."""

    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        raise NotImplementedError("Phase 4B")
