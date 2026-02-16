"""Stub ASR provider — deterministic, no model required."""

from workers.providers.base import ASRProvider, ASRResult


class StubASRProvider(ASRProvider):
    """Deterministic stub — returns fixed transcript for testing."""

    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        # Transcript mimics real Whisper output with FDI comma errors
        # and dental term misrecognitions that the postprocessor should fix:
        #   "зубы 3,5,3,7" → "зубы 3.5, 3.7"  (FDI fix)
        #   "зубах 1,6,2,5" → "зубах 1.6, 2.5" (FDI fix)
        #   "кореозный" → "кариозный"           (ASR term fix)
        return ASRResult(
            text=(
                "Пациент обратился с жалобами на частичное отсутствие зубов. "
                "Объективно зубы 3,5,3,7 отсутствуют. "
                "На зубах 1,6,2,5 определяются композитные реставрации. "
                "Зуб 4,6 — кореозный процесс, кореоз дентина. "
                "Проведено эндодонтическое лечение. Обнаружены 3 канала. "
                "Выполнена ирригация гипохлоритом натрия. "
                "Каналы запломбированы гуттаперчей. "
                "Поставлена временная пломба Coltosol."
            ),
            segments=[
                {"start": 0.0, "end": 4.0, "text": "Пациент обратился с жалобами на частичное отсутствие зубов."},
                {"start": 4.0, "end": 7.0, "text": "Объективно зубы 3,5,3,7 отсутствуют."},
                {"start": 7.0, "end": 11.0, "text": "На зубах 1,6,2,5 определяются композитные реставрации."},
                {"start": 11.0, "end": 15.0, "text": "Зуб 4,6 — кореозный процесс, кореоз дентина."},
                {"start": 15.0, "end": 19.0, "text": "Проведено эндодонтическое лечение. Обнаружены 3 канала."},
                {"start": 19.0, "end": 22.0, "text": "Выполнена ирригация гипохлоритом натрия."},
                {"start": 22.0, "end": 25.0, "text": "Каналы запломбированы гуттаперчей."},
                {"start": 25.0, "end": 28.0, "text": "Поставлена временная пломба Coltosol."},
            ],
            language="ru",
            duration_sec=28.0,
        )
