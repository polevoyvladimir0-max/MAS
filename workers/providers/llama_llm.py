"""llama-cpp-python LLM provider — local GGUF model with GPU offload.

Model loaded lazily on first call (singleton).
Extracts structured clinical JSON from dental transcripts.

Requirements:
  pip install llama-cpp-python
  Download model: scripts/download_models.sh
"""

import json
import logging
import os
import time

from workers.providers.base import LLMExtractionResult, LLMProvider

logger = logging.getLogger(__name__)

# ── Singleton model holder ──────────────────────────────────────────────────

_llm_model = None
_llm_model_path = ""  # Track which path was loaded (for model_name in results)


def _detect_gpu_layers(n_gpu_layers_env: int) -> int:
    """Auto-detect how many layers to offload to GPU."""
    if n_gpu_layers_env != -1:
        return n_gpu_layers_env

    try:
        import torch
        if torch.cuda.is_available():
            # Offload all layers to GPU
            return 999
    except ImportError:
        pass

    return 0  # CPU only


def _load_model():
    """Load llama-cpp-python model lazily (once per process).

    All env vars read here (not at module level) so tests can monkeypatch them.
    """
    global _llm_model, _llm_model_path
    if _llm_model is not None:
        return _llm_model

    from llama_cpp import Llama

    model_path = os.environ.get("LLM_MODEL_PATH", "/app/models/llm/qwen2.5-7b-instruct-q4_k_m.gguf")
    n_gpu_layers_env = int(os.environ.get("LLM_N_GPU_LAYERS", "-1"))
    n_ctx = int(os.environ.get("LLM_N_CTX", "4096"))
    seed = int(os.environ.get("LLM_SEED", "42"))
    n_threads = int(os.environ.get("LLM_N_THREADS", "4"))

    n_gpu_layers = _detect_gpu_layers(n_gpu_layers_env)

    if not os.path.exists(model_path):
        raise FileNotFoundError(
            f"LLM model not found at {model_path}. "
            f"Download it with: scripts/download_models.sh"
        )

    logger.info(
        "Loading llama-cpp model: path=%s, n_gpu_layers=%d, n_ctx=%d, n_threads=%d",
        model_path, n_gpu_layers, n_ctx, n_threads,
    )

    start = time.monotonic()
    _llm_model = Llama(
        model_path=model_path,
        n_gpu_layers=n_gpu_layers,
        n_ctx=n_ctx,
        n_threads=n_threads,
        seed=seed,
        verbose=False,
    )
    _llm_model_path = model_path
    elapsed = time.monotonic() - start
    logger.info("llama-cpp model loaded in %.1f sec", elapsed)

    return _llm_model


# ── Provider ────────────────────────────────────────────────────────────────

class LlamaCppLLMProvider(LLMProvider):
    """Local GGUF LLM via llama-cpp-python with optional GPU offload."""

    # Safety cap for extractor completion tokens.
    # Was 2500 for Gemma 3 4B (verbose, repetitive on long transcripts).
    # Gemma 4 26B MoE is disciplined — 2500 truncates teeth[] on long surgical protocols.
    SAFE_EXTRACT_MAX_TOKENS = 4096

    async def extract_clinical_json(
        self,
        transcript: str,
        schema: dict,
        system_prompt: str,
    ) -> LLMExtractionResult:
        """Extract structured JSON from dental transcript.

        Note: llama-cpp-python is synchronous — runs in the calling thread.
        Celery workers use prefork pool, so this is safe.
        """
        model = _load_model()

        # Read inference params from env at call time
        configured_max_tokens = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
        max_tokens = min(configured_max_tokens, self.SAFE_EXTRACT_MAX_TOKENS)
        temperature = float(os.environ.get("LLM_TEMPERATURE", "0.1"))

        if max_tokens < configured_max_tokens:
            logger.info(
                "LLM extract: configured_max_tokens=%d, effective_max_tokens=%d (safe_cap)",
                configured_max_tokens, max_tokens,
            )

        # Build prompt with schema context
        schema_str = json.dumps(schema, ensure_ascii=False, indent=2)
        user_prompt = (
            f"Transcript:\n{transcript}\n\n"
            f"JSON schema for output:\n{schema_str}\n\n"
            f"Extract the clinical data and output ONLY valid JSON matching the schema above."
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
            "LLM done: prompt_tokens=%d, completion_tokens=%d, elapsed=%.1fs",
            prompt_tokens, completion_tokens, elapsed,
        )

        # Parse JSON output — distinguish truncation from garbage
        try:
            parsed = json.loads(raw_output)
        except json.JSONDecodeError as e:
            is_truncated = completion_tokens >= max_tokens
            if is_truncated:
                logger.error(
                    "LLM output TRUNCATED: completion_tokens=%d >= LLM_MAX_TOKENS=%d, "
                    "transcript_len=%d, parse_error=%s. Increase LLM_MAX_TOKENS.\nRaw tail: ...%s",
                    completion_tokens, max_tokens, len(transcript), e, raw_output[-300:],
                )
                raise ValueError(
                    f"LLM output truncated (completion_tokens={completion_tokens} >= "
                    f"LLM_MAX_TOKENS={max_tokens}). Increase LLM_MAX_TOKENS. "
                    f"transcript_len={len(transcript)}, parse_error={e}"
                )
            logger.error(
                "LLM output parse error (not truncation): %s, "
                "prompt_tokens=%d, completion_tokens=%d, transcript_len=%d\nRaw: %s",
                e, prompt_tokens, completion_tokens, len(transcript), raw_output[:500],
            )
            # Attempt to extract JSON from raw output (garbage around valid JSON)
            parsed = _extract_json_fallback(raw_output)

        return LLMExtractionResult(
            raw_output=raw_output,
            parsed_json=parsed,
            model_name=f"llama-cpp:{os.path.basename(_llm_model_path)}",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def _extract_json_fallback(text: str) -> dict:
    """Attempt to extract JSON from text that may contain markdown fences or extra text."""
    import re

    # Try to find JSON block in markdown fences
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # Try to find first { ... } block
    brace_start = text.find("{")
    if brace_start >= 0:
        depth = 0
        for i in range(brace_start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[brace_start : i + 1])
                    except json.JSONDecodeError:
                        break

    raise ValueError(f"Could not extract valid JSON from LLM output: {text[:200]}")
