"""Stub ASR provider — deterministic, no model required."""

import os

from workers.providers.base import ASRProvider, ASRResult

_DEFAULT_TEXT = (
    "Пациент обратился с жалобами на боль в зубе 36. "
    "Диагноз: острый пульпит. "
    "Проведено эндодонтическое лечение. Обнаружены 3 канала. "
    "Выполнена ирригация гипохлоритом натрия. "
    "Каналы запломбированы гуттаперчей. "
    "Поставлена временная пломба Coltosol."
)


class StubASRProvider(ASRProvider):
    """Deterministic stub — returns fixed transcript for testing.

    Set STUB_ASR_TRANSCRIPT env var to override the default transcript.
    """

    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        text = os.environ.get("STUB_ASR_TRANSCRIPT") or _DEFAULT_TEXT
        return ASRResult(
            text=text,
            segments=[{"start": 0.0, "end": 10.0, "text": text}],
            language="ru",
            duration_sec=10.0,
        )
