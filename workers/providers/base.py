"""Abstract base classes for ASR and LLM providers."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ASRResult:
    text: str                       # full transcript
    segments: list[dict]            # [{start: float, end: float, text: str}, ...]
    language: str                   # detected language code
    duration_sec: float             # audio duration


@dataclass
class LLMExtractionResult:
    raw_output: str                 # raw LLM response string
    parsed_json: dict               # parsed JSON (endo_therapy_schema)
    model_name: str                 # model identifier
    prompt_tokens: int = 0          # for monitoring
    completion_tokens: int = 0      # for monitoring


@dataclass
class LLMValidationResult:
    flags: list[dict]               # list of ValidationFlag-compatible dicts
    model_name: str                 # model identifier
    prompt_tokens: int = 0
    completion_tokens: int = 0


class ASRProvider(ABC):
    @abstractmethod
    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        """Transcribe audio bytes -> ASRResult."""
        ...


class LLMProvider(ABC):
    @abstractmethod
    async def extract_clinical_json(
        self,
        transcript: str,
        schema: dict,
        system_prompt: str,
    ) -> LLMExtractionResult:
        """Extract structured clinical JSON from transcript."""
        ...

    async def validate_clinical_json(
        self,
        draft_json: dict,
        patient_profile: dict,
        transcript: str,
        system_prompt: str,
    ) -> LLMValidationResult:
        """LLM-based clinical validation. Default: no-op (returns empty flags).

        Override in providers that support 2-stage pipeline (e.g. GemmaLLMProvider).
        """
        return LLMValidationResult(flags=[], model_name="noop")
