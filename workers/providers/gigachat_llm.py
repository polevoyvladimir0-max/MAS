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

import httpx

from workers.providers.base import LLMExtractionResult, LLMProvider

logger = logging.getLogger(__name__)

# ── OAuth token cache ───────────────────────────────────────────────────────

_cached_token: str | None = None
_token_expires_at: float = 0.0


def _get_ssl_verify():
    """Get SSL verification setting from env.

    TODO: In production, use a proper CA certificate:
      GIGACHAT_CA_CERT=/path/to/russian_trusted_root_ca.pem
    """
    ca_cert = os.environ.get("GIGACHAT_CA_CERT", "")
    if ca_cert and os.path.exists(ca_cert):
        return ca_cert
    verify_ssl = os.environ.get("GIGACHAT_VERIFY_SSL", "false").lower() in ("true", "1", "yes")
    return verify_ssl


def _get_access_token() -> str:
    """Get or refresh GigaChat OAuth access token.

    All env vars read at call time (not import time).
    """
    global _cached_token, _token_expires_at

    now = time.time()
    # Token still valid (with 60s margin)
    if _cached_token and now < _token_expires_at - 60:
        return _cached_token

    client_id = os.environ.get("GIGACHAT_CLIENT_ID", "")
    client_secret = os.environ.get("GIGACHAT_CLIENT_SECRET", "")
    auth_url = os.environ.get(
        "GIGACHAT_AUTH_URL",
        "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
    )
    scope = os.environ.get("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")

    if not client_id or not client_secret:
        raise ValueError(
            "GIGACHAT_CLIENT_ID and GIGACHAT_CLIENT_SECRET must be set. "
            "Get credentials at https://developers.sber.ru/"
        )

    logger.info("Refreshing GigaChat OAuth token...")

    # Build basic auth from client credentials
    import base64
    credentials = f"{client_id}:{client_secret}"
    basic_auth = base64.b64encode(credentials.encode()).decode()

    verify = _get_ssl_verify()

    response = httpx.post(
        auth_url,
        headers={
            "Authorization": f"Basic {basic_auth}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={"scope": scope},
        verify=verify,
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
        """Extract structured JSON from dental transcript via GigaChat API.

        All env vars read at call time (not import time).
        """
        token = _get_access_token()

        # Read config from env at call time
        api_url = os.environ.get(
            "GIGACHAT_API_URL",
            "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
        )
        model_name = os.environ.get("GIGACHAT_MODEL", "GigaChat")
        max_tokens = int(os.environ.get("GIGACHAT_MAX_TOKENS", "2048"))
        temperature = float(os.environ.get("GIGACHAT_TEMPERATURE", "0.1"))
        verify = _get_ssl_verify()

        schema_str = json.dumps(schema, ensure_ascii=False, indent=2)
        user_prompt = (
            f"Transcript:\n{transcript}\n\n"
            f"JSON schema for output:\n{schema_str}\n\n"
            f"Extract the clinical data and output ONLY valid JSON matching the schema above. "
            f"Do not add any text before or after the JSON."
        )

        start = time.monotonic()

        async with httpx.AsyncClient(verify=verify, timeout=120) as client:
            response = await client.post(
                api_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "max_tokens": max_tokens,
                    "temperature": temperature,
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
            model_name, prompt_tokens, completion_tokens, elapsed,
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
            model_name=f"gigachat:{model_name}",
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
