"""GigaChat API LLM provider — Sber cloud model.

OAuth token-based auth. No PHI allowed — transcripts must be anonymized
or this provider should only be used for non-sensitive extraction tasks.

Requirements:
  pip install httpx
  Set env: GIGACHAT_CLIENT_ID, GIGACHAT_CLIENT_SECRET
"""

import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone

import httpx

from workers.providers.base import LLMExtractionResult, LLMProvider

logger = logging.getLogger(__name__)

# ── Configuration via env vars ──────────────────────────────────────────────

GIGACHAT_CLIENT_ID = os.environ.get("GIGACHAT_CLIENT_ID", "")
GIGACHAT_CLIENT_SECRET = os.environ.get("GIGACHAT_CLIENT_SECRET", "")
GIGACHAT_AUTH_URL = os.environ.get(
    "GIGACHAT_AUTH_URL",
    "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
)
GIGACHAT_API_URL = os.environ.get(
    "GIGACHAT_API_URL",
    "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
)
GIGACHAT_MODEL = os.environ.get("GIGACHAT_MODEL", "GigaChat")
GIGACHAT_MAX_TOKENS = int(os.environ.get("GIGACHAT_MAX_TOKENS", "2048"))
GIGACHAT_TEMPERATURE = float(os.environ.get("GIGACHAT_TEMPERATURE", "0.1"))
GIGACHAT_SCOPE = os.environ.get("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")

# ── OAuth token cache ───────────────────────────────────────────────────────

_cached_token: str | None = None
_token_expires_at: float = 0.0


def _get_access_token() -> str:
    """Get or refresh GigaChat OAuth access token."""
    global _cached_token, _token_expires_at

    now = time.time()
    # Token still valid (with 60s margin)
    if _cached_token and now < _token_expires_at - 60:
        return _cached_token

    if not GIGACHAT_CLIENT_ID or not GIGACHAT_CLIENT_SECRET:
        raise ValueError(
            "GIGACHAT_CLIENT_ID and GIGACHAT_CLIENT_SECRET must be set. "
            "Get credentials at https://developers.sber.ru/"
        )

    logger.info("Refreshing GigaChat OAuth token...")

    # Build basic auth from client credentials
    import base64
    credentials = f"{GIGACHAT_CLIENT_ID}:{GIGACHAT_CLIENT_SECRET}"
    basic_auth = base64.b64encode(credentials.encode()).decode()

    response = httpx.post(
        GIGACHAT_AUTH_URL,
        headers={
            "Authorization": f"Basic {basic_auth}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"scope": GIGACHAT_SCOPE},
        verify=False,  # GigaChat uses self-signed certs
        timeout=30,
    )
    response.raise_for_status()

    data = response.json()
    _cached_token = data["access_token"]
    # Token expires_at is in milliseconds
    _token_expires_at = data.get("expires_at", 0) / 1000.0
    if _token_expires_at == 0:
        # Default: 30 min from now
        _token_expires_at = now + 1800

    logger.info(
        "GigaChat token refreshed, expires in %.0f sec",
        _token_expires_at - now,
    )
    return _cached_token


# ── Provider ────────────────────────────────────────────────────────────────

class GigaChatLLMProvider(LLMProvider):
    """GigaChat API provider via Sber cloud.

    WARNING: Do NOT send PHI (Protected Health Information) to external APIs.
    This provider should only be used for de-identified or non-sensitive data.
    """

    async def extract_clinical_json(
        self,
        transcript: str,
        schema: dict,
        system_prompt: str,
    ) -> LLMExtractionResult:
        """Extract structured JSON from dental transcript via GigaChat API."""
        token = _get_access_token()

        schema_str = json.dumps(schema, ensure_ascii=False, indent=2)
        user_prompt = (
            f"Transcript:\n{transcript}\n\n"
            f"JSON schema for output:\n{schema_str}\n\n"
            f"Extract the clinical data and output ONLY valid JSON matching the schema above. "
            f"Do not add any text before or after the JSON."
        )

        start = time.monotonic()

        async with httpx.AsyncClient(verify=False, timeout=120) as client:
            response = await client.post(
                GIGACHAT_API_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": GIGACHAT_MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "max_tokens": GIGACHAT_MAX_TOKENS,
                    "temperature": GIGACHAT_TEMPERATURE,
                },
            )
            response.raise_for_status()
            data = response.json()

        elapsed = time.monotonic() - start

        raw_output = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)

        logger.info(
            "GigaChat done: model=%s, prompt_tokens=%d, completion_tokens=%d, elapsed=%.1fs",
            GIGACHAT_MODEL, prompt_tokens, completion_tokens, elapsed,
        )

        # Parse JSON output
        try:
            parsed = json.loads(raw_output)
        except json.JSONDecodeError as e:
            logger.error("GigaChat output is not valid JSON: %s\nRaw: %s", e, raw_output[:500])
            parsed = _extract_json_fallback(raw_output)

        return LLMExtractionResult(
            raw_output=raw_output,
            parsed_json=parsed,
            model_name=f"gigachat:{GIGACHAT_MODEL}",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def _extract_json_fallback(text: str) -> dict:
    """Attempt to extract JSON from text that may contain extra text."""
    import re

    # Try markdown fences
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError:
            pass

    # Try first { ... } block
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

    raise ValueError(f"Could not extract valid JSON from GigaChat output: {text[:200]}")
