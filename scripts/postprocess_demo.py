#!/usr/bin/env python3
"""Demo: показать работу FDI-постпроцессора на реальном транскрипте."""

from workers.providers.transcript_postprocessor import postprocess_dental_transcript

SAMPLE = (
    "Пациент обратился с жалобами на частичное отсутствие зубов. "
    "Объективно зубы 3,5,3,7 отсутствуют. "
    "На зубах 1,6,2,5 определяются композитные реставрации. "
    "Зуб 4,6 — кореозный процесс, кореоз дентина. "
    "Проведено эндодонтическое лечение. Обнаружены 3 канала."
)

print("ДО:")
print(SAMPLE)
print()
print("ПОСЛЕ:")
print(postprocess_dental_transcript(SAMPLE))
