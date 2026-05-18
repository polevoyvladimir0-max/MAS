"""Gemma 3 4B-IT LLM provider via llama-cpp-python.

Extends LlamaCppLLMProvider with a second stage:
  validate_clinical_json — takes draft_json + patient_profile → ValidationFlag list.

Environment variables (same as llama_llm.py, different defaults):
  LLM_MODEL_PATH   Path to Gemma GGUF file (required)
  LLM_N_GPU_LAYERS GPU offload layers (-1 = auto-detect, 0 = CPU)
  LLM_N_CTX        Context window size (default: 8192)
  LLM_SEED         RNG seed (default: 42)
  LLM_N_THREADS    CPU threads (default: 4)
  LLM_TEMPERATURE  Inference temperature (default: 0.1)
  LLM_MAX_TOKENS   Max output tokens (default: 4096)
"""

import json
import logging
import os
import time
from pathlib import Path

import workers.providers.llama_llm as _llama_mod
from workers.providers.base import LLMValidationResult
from workers.providers.llama_llm import LlamaCppLLMProvider, _load_model

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


def _load_prompt(filename: str) -> str:
    path = _PROMPTS_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


class GemmaLLMProvider(LlamaCppLLMProvider):
    """Gemma 3 4B-IT provider — extractor + validator in one model.

    Inherits extract_clinical_json from LlamaCppLLMProvider.
    Adds validate_clinical_json for the 2-stage pipeline.
    """

    async def validate_clinical_json(
        self,
        draft_json: dict,
        patient_profile: dict,
        transcript: str,
        system_prompt: str,
    ) -> LLMValidationResult:
        """LLM-based clinical validation.

        Args:
            draft_json: Extracted clinical note from stage 1.
            patient_profile: Dict with allergies, medications, conditions, etc.
            transcript: Original ASR transcript.
            system_prompt: Validator system prompt text.

        Returns:
            LLMValidationResult with a list of ValidationFlag dicts.
        """
        model = _load_model()

        max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
        temperature = float(os.environ.get("LLM_TEMPERATURE", "0.1"))

        draft_str = json.dumps(draft_json, ensure_ascii=False, indent=2)
        profile_str = json.dumps(patient_profile, ensure_ascii=False, indent=2)

        user_prompt = (
            f"Patient profile:\n{profile_str}\n\n"
            f"Clinical note (draft_json from extractor):\n{draft_str}\n\n"
            f"Original transcript:\n{transcript}\n\n"
            f"Analyze the clinical note against the patient profile and transcript. "
            f"Return ONLY a JSON array of validation flags. "
            f"If there are no issues, return an empty array: []"
        )

        start = time.monotonic()

        response = model.create_chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"},
            repeat_penalty=1.1,
            frequency_penalty=0.2,
        )

        elapsed = time.monotonic() - start

        raw_output = response["choices"][0]["message"]["content"]
        usage = response.get("usage", {})
        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)

        logger.info(
            "Gemma validator done: prompt_tokens=%d, completion_tokens=%d, elapsed=%.1fs",
            prompt_tokens, completion_tokens, elapsed,
        )

        flags = _parse_flags(raw_output)

        return LLMValidationResult(
            flags=flags,
            model_name=f"gemma:{os.path.basename(_llama_mod._llm_model_path)}",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def _parse_flags(raw: str) -> list[dict]:
    """Parse LLM output into a list of flag dicts.

    The LLM may return {"flags": [...]} or a bare [...] array.
    Falls back to extracting JSON array from text.
    """
    import re

    def _norm(obj) -> list[dict]:
        if isinstance(obj, list):
            return obj
        if isinstance(obj, dict):
            # {"flags": [...]} or {"validation_flags": [...]}
            for key in ("flags", "validation_flags", "issues", "warnings"):
                if isinstance(obj.get(key), list):
                    return obj[key]
        return []

    try:
        parsed = json.loads(raw)
        return _norm(parsed)
    except json.JSONDecodeError:
        pass

    # Try markdown fences
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", raw, re.DOTALL)
    if match:
        try:
            return _norm(json.loads(match.group(1)))
        except json.JSONDecodeError:
            pass

    # Try first [ ... ] block
    bracket_start = raw.find("[")
    if bracket_start >= 0:
        depth = 0
        for i in range(bracket_start, len(raw)):
            if raw[i] == "[":
                depth += 1
            elif raw[i] == "]":
                depth -= 1
                if depth == 0:
                    try:
                        return _norm(json.loads(raw[bracket_start: i + 1]))
                    except json.JSONDecodeError:
                        break

    logger.warning("Could not parse LLM validation output as JSON, returning empty flags")
    return []
