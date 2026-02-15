"""Llama.cpp LLM provider — Phase 4B placeholder."""

from workers.providers.base import LLMExtractionResult, LLMProvider


class LlamaCppLLMProvider(LLMProvider):
    """llama-cpp-python based LLM provider. Implemented in Phase 4B."""

    async def extract_clinical_json(
        self,
        transcript: str,
        schema: dict,
        system_prompt: str,
    ) -> LLMExtractionResult:
        raise NotImplementedError("Phase 4B")
