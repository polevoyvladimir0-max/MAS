"""Stub LLM provider — deterministic, no model required."""

import json

from workers.providers.base import LLMExtractionResult, LLMProvider


class StubLLMProvider(LLMProvider):
    """Deterministic stub — returns valid JSON matching endo_therapy_schema."""

    async def extract_clinical_json(
        self,
        transcript: str,
        schema: dict,
        system_prompt: str,
    ) -> LLMExtractionResult:
        extracted = {
            "chief_complaint": "Боль в зубе 36",
            "teeth": [
                {
                    "fdi_number": 36,
                    "surfaces_involved": ["O"],
                    "diagnosis": "Острый пульпит",
                    "endo_details": {
                        "canals_found": 3,
                        "irrigation_used": True,
                    },
                    "materials": ["Гипохлорит натрия", "Гуттаперча", "Coltosol"],
                }
            ],
        }
        return LLMExtractionResult(
            raw_output=json.dumps(extracted, ensure_ascii=False),
            parsed_json=extracted,
            model_name="stub",
            prompt_tokens=0,
            completion_tokens=0,
        )
