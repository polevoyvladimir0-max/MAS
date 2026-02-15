"""Tests for GigaChat LLM provider.

Tests run without external API calls — mocked HTTP.
"""

import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestGigaChatFallbackExtraction:
    """Test JSON fallback extraction from GigaChat output."""

    def test_plain_json(self):
        from workers.providers.gigachat_llm import _extract_json_fallback
        text = '{"chief_complaint": "test"}'
        result = _extract_json_fallback(text)
        assert result == {"chief_complaint": "test"}

    def test_markdown_fences(self):
        from workers.providers.gigachat_llm import _extract_json_fallback
        text = '```json\n{"chief_complaint": "test"}\n```'
        result = _extract_json_fallback(text)
        assert result == {"chief_complaint": "test"}

    def test_no_json_raises(self):
        from workers.providers.gigachat_llm import _extract_json_fallback
        with pytest.raises(ValueError, match="Could not extract valid JSON"):
            _extract_json_fallback("no json here")


class TestGigaChatTokenAuth:
    """Test OAuth token refresh logic."""

    def test_missing_credentials_raises(self):
        """Missing client credentials raises ValueError."""
        from workers.providers.gigachat_llm import _get_access_token
        import workers.providers.gigachat_llm as mod

        # Clear cached token
        mod._cached_token = None
        mod._token_expires_at = 0.0

        with patch.dict(os.environ, {"GIGACHAT_CLIENT_ID": "", "GIGACHAT_CLIENT_SECRET": ""}):
            mod.GIGACHAT_CLIENT_ID = ""
            mod.GIGACHAT_CLIENT_SECRET = ""
            with pytest.raises(ValueError, match="GIGACHAT_CLIENT_ID"):
                _get_access_token()

    def test_cached_token_reused(self):
        """Valid cached token is returned without HTTP call."""
        import time
        import workers.providers.gigachat_llm as mod

        mod._cached_token = "test-token-123"
        mod._token_expires_at = time.time() + 3600  # 1 hour from now

        token = mod._get_access_token()
        assert token == "test-token-123"

        # Cleanup
        mod._cached_token = None
        mod._token_expires_at = 0.0


class TestGigaChatProviderFactory:
    """Test that factory correctly instantiates GigaChat provider."""

    def test_gigachat_provider_created(self):
        """LLM_PROVIDER=gigachat creates GigaChatLLMProvider."""
        with patch.dict(os.environ, {"LLM_PROVIDER": "gigachat"}):
            from workers.providers import get_llm_provider
            from workers.providers.gigachat_llm import GigaChatLLMProvider
            provider = get_llm_provider()
            assert isinstance(provider, GigaChatLLMProvider)
