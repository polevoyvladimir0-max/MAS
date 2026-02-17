"""Stub ASR provider — deterministic, no model required."""

from workers.providers.base import ASRProvider, ASRResult


class StubASRProvider(ASRProvider):
    """Deterministic stub — returns fixed transcript for testing."""

    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        return ASRResult(
            text=(
                "Пациент обратился с жалобами на боль в зубе 36. "
                "Диагноз: острый пульпит. "
                "Проведено эндодонтическое лечение. Обнаружены 3 канала. "
                "Выполнена ирригация гипохлоритом натрия. "
                "Каналы запломбированы гуттаперчей. "
                "Поставлена временная пломба Coltosol."
            ),
            segments=[
                {"start": 0.0, "end": 5.0, "text": "Пациент обратился с жалобами на боль в зубе 36."},
                {"start": 5.0, "end": 8.0, "text": "Диагноз: острый пульпит."},
                {"start": 8.0, "end": 12.0, "text": "Проведено эндодонтическое лечение. Обнаружены 3 канала."},
                {"start": 12.0, "end": 16.0, "text": "Выполнена ирригация гипохлоритом натрия."},
                {"start": 16.0, "end": 20.0, "text": "Каналы запломбированы гуттаперчей."},
                {"start": 20.0, "end": 23.0, "text": "Поставлена временная пломба Coltosol."},
            ],
            language="ru",
            duration_sec=23.0,
        )
