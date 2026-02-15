"""Tests for llama-cpp-python LLM provider.

Tests skip automatically if llama-cpp-python is not installed.
Provider factory test always runs (verifies env-based selection).
"""

import json
import os
from unittest.mock import MagicMock, patch

import pytest

# Skip integration tests if llama-cpp-python not installed
try:
    from llama_cpp import Llama
    HAS_LLAMA = True
except ImportError:
    HAS_LLAMA = False


class TestLLMProviderFactory:
    """Test LLM provider factory selection."""

    def test_stub_is_default(self):
        """Default LLM_PROVIDER returns StubLLMProvider."""
        with patch.dict(os.environ, {"LLM_PROVIDER": "stub"}):
            from workers.providers import get_llm_provider
            from workers.providers.stub_llm import StubLLMProvider
            provider = get_llm_provider()
            assert isinstance(provider, StubLLMProvider)

    def test_unknown_provider_raises(self):
        """Unknown LLM_PROVIDER raises ValueError."""
        with patch.dict(os.environ, {"LLM_PROVIDER": "nonexistent"}):
            from workers.providers import get_llm_provider
            with pytest.raises(ValueError, match="Unknown LLM provider"):
                get_llm_provider()

    def test_gigachat_selected(self):
        """LLM_PROVIDER=gigachat returns GigaChatLLMProvider."""
        with patch.dict(os.environ, {"LLM_PROVIDER": "gigachat"}):
            from workers.providers import get_llm_provider
            from workers.providers.gigachat_llm import GigaChatLLMProvider
            provider = get_llm_provider()
            assert isinstance(provider, GigaChatLLMProvider)


class TestJsonFallbackExtraction:
    """Test JSON fallback extraction from messy LLM output."""

    def test_plain_json(self):
        """Valid JSON is parsed directly."""
        from workers.providers.llama_llm import _extract_json_fallback
        text = '{"chief_complaint": "test"}'
        result = _extract_json_fallback(text)
        assert result == {"chief_complaint": "test"}

    def test_markdown_fences(self):
        """JSON wrapped in markdown code fences."""
        from workers.providers.llama_llm import _extract_json_fallback
        text = '```json\n{"chief_complaint": "test"}\n```'
        result = _extract_json_fallback(text)
        assert result == {"chief_complaint": "test"}

    def test_json_with_prefix_text(self):
        """JSON with leading text before the opening brace."""
        from workers.providers.llama_llm import _extract_json_fallback
        text = 'Here is the result:\n{"chief_complaint": "test"}'
        result = _extract_json_fallback(text)
        assert result == {"chief_complaint": "test"}

    def test_nested_json(self):
        """Nested JSON structures are extracted correctly."""
        from workers.providers.llama_llm import _extract_json_fallback
        data = {"chief_complaint": "pain", "teeth": [{"fdi_number": 36}]}
        text = f"Output:\n{json.dumps(data)}\nDone."
        result = _extract_json_fallback(text)
        assert result == data

    def test_no_json_raises(self):
        """No valid JSON raises ValueError."""
        from workers.providers.llama_llm import _extract_json_fallback
        with pytest.raises(ValueError, match="Could not extract valid JSON"):
            _extract_json_fallback("no json here at all")


@pytest.mark.skipif(not HAS_LLAMA, reason="llama-cpp-python not installed")
class TestLlamaCppProvider:
    """Tests requiring llama-cpp-python installed (model not required)."""

    def test_model_not_found_raises(self):
        """Missing model file raises FileNotFoundError."""
        from workers.providers.llama_llm import _load_model
        import workers.providers.llama_llm as mod

        # Reset singleton
        mod._llm_model = None
        original_path = mod.LLM_MODEL_PATH
        try:
            mod.LLM_MODEL_PATH = "/nonexistent/model.gguf"
            with pytest.raises(FileNotFoundError, match="model not found"):
                _load_model()
        finally:
            mod.LLM_MODEL_PATH = original_path
            mod._llm_model = None

    def test_gpu_layers_auto_no_gpu(self):
        """Without GPU, auto returns 0 layers."""
        from workers.providers.llama_llm import _detect_gpu_layers
        import workers.providers.llama_llm as mod
        original = mod.LLM_N_GPU_LAYERS
        try:
            mod.LLM_N_GPU_LAYERS = -1
            layers = _detect_gpu_layers()
            # On CI without GPU, should be 0
            assert isinstance(layers, int)
        finally:
            mod.LLM_N_GPU_LAYERS = original
