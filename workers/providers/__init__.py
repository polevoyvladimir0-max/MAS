"""Provider factory — selects ASR/LLM provider by environment variable."""

import os

from workers.providers.base import ASRProvider, LLMProvider


def get_asr_provider() -> ASRProvider:
    """Factory — selects provider by ASR_PROVIDER env var.

    Values: stub (default), faster_whisper
    """
    provider_name = os.environ.get("ASR_PROVIDER", "stub")
    if provider_name == "stub":
        from workers.providers.stub_asr import StubASRProvider
        return StubASRProvider()
    elif provider_name == "faster_whisper":
        from workers.providers.whisper_asr import WhisperASRProvider
        return WhisperASRProvider()
    else:
        raise ValueError(f"Unknown ASR provider: {provider_name}")


def get_llm_provider() -> LLMProvider:
    """Factory — selects provider by LLM_PROVIDER env var.

    Values: stub (default), llama_cpp, gigachat
    """
    provider_name = os.environ.get("LLM_PROVIDER", "stub")
    if provider_name == "stub":
        from workers.providers.stub_llm import StubLLMProvider
        return StubLLMProvider()
    elif provider_name == "llama_cpp":
        from workers.providers.llama_llm import LlamaCppLLMProvider
        return LlamaCppLLMProvider()
    elif provider_name == "gigachat":
        from workers.providers.gigachat_llm import GigaChatLLMProvider
        return GigaChatLLMProvider()
    elif provider_name == "gemma":
        from workers.providers.gemma_llm import GemmaLLMProvider
        return GemmaLLMProvider()
    else:
        raise ValueError(f"Unknown LLM provider: {provider_name}")
