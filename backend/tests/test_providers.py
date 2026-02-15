"""Tests for stub ASR and LLM providers."""

import asyncio
import json
import os
import sys

import pytest

# Add workers to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from workers.providers.base import ASRResult, LLMExtractionResult
from workers.providers.stub_asr import StubASRProvider
from workers.providers.stub_llm import StubLLMProvider
from workers.providers import get_asr_provider, get_llm_provider


class TestStubASRProvider:

    @pytest.mark.asyncio
    async def test_transcribe_returns_asr_result(self):
        provider = StubASRProvider()
        result = await provider.transcribe(b"fake audio data")
        assert isinstance(result, ASRResult)
        assert len(result.text) > 0
        assert result.language == "ru"
        assert result.duration_sec > 0

    @pytest.mark.asyncio
    async def test_transcribe_has_segments(self):
        provider = StubASRProvider()
        result = await provider.transcribe(b"fake audio data")
        assert len(result.segments) > 0
        for seg in result.segments:
            assert "start" in seg
            assert "end" in seg
            assert "text" in seg
            assert seg["start"] < seg["end"]

    @pytest.mark.asyncio
    async def test_transcribe_text_contains_dental_terms(self):
        """Stub transcript should contain relevant dental terms."""
        provider = StubASRProvider()
        result = await provider.transcribe(b"fake audio data")
        text_lower = result.text.lower()
        # Should contain dental-relevant Russian text
        assert "зуб" in text_lower or "пульпит" in text_lower or "канал" in text_lower


class TestStubLLMProvider:

    @pytest.mark.asyncio
    async def test_extract_returns_llm_result(self):
        provider = StubLLMProvider()
        result = await provider.extract_clinical_json(
            transcript="test transcript",
            schema={"type": "object"},
            system_prompt="test prompt",
        )
        assert isinstance(result, LLMExtractionResult)
        assert result.model_name == "stub"
        assert isinstance(result.parsed_json, dict)
        assert len(result.raw_output) > 0

    @pytest.mark.asyncio
    async def test_extract_has_valid_structure(self):
        """Stub output should match endo_therapy_schema structure."""
        provider = StubLLMProvider()
        result = await provider.extract_clinical_json(
            transcript="test",
            schema={},
            system_prompt="test",
        )
        data = result.parsed_json
        assert "chief_complaint" in data
        assert "teeth" in data
        assert isinstance(data["teeth"], list)
        assert len(data["teeth"]) > 0

        tooth = data["teeth"][0]
        assert "fdi_number" in tooth
        assert "diagnosis" in tooth

    @pytest.mark.asyncio
    async def test_extract_validates_with_draft_schema(self):
        """Stub output should pass DraftJsonSchema validation."""
        from app.schemas.clinical_note import DraftJsonSchema

        provider = StubLLMProvider()
        result = await provider.extract_clinical_json(
            transcript="test",
            schema={},
            system_prompt="test",
        )
        # Should not raise
        validated = DraftJsonSchema.model_validate(result.parsed_json)
        assert len(validated.teeth) > 0
        assert validated.teeth[0].fdi_number == 36

    @pytest.mark.asyncio
    async def test_extract_endo_details(self):
        """Stub output has endo_details for the tooth."""
        provider = StubLLMProvider()
        result = await provider.extract_clinical_json("", {}, "")
        tooth = result.parsed_json["teeth"][0]
        assert "endo_details" in tooth
        assert tooth["endo_details"]["canals_found"] == 3
        assert tooth["endo_details"]["irrigation_used"] is True


class TestProviderFactory:

    def test_get_asr_provider_default_is_stub(self):
        """Default ASR_PROVIDER should return StubASRProvider."""
        # Ensure env var is not set to something else
        original = os.environ.pop("ASR_PROVIDER", None)
        try:
            provider = get_asr_provider()
            assert isinstance(provider, StubASRProvider)
        finally:
            if original is not None:
                os.environ["ASR_PROVIDER"] = original

    def test_get_llm_provider_default_is_stub(self):
        """Default LLM_PROVIDER should return StubLLMProvider."""
        original = os.environ.pop("LLM_PROVIDER", None)
        try:
            provider = get_llm_provider()
            assert isinstance(provider, StubLLMProvider)
        finally:
            if original is not None:
                os.environ["LLM_PROVIDER"] = original

    def test_get_asr_provider_explicit_stub(self):
        os.environ["ASR_PROVIDER"] = "stub"
        try:
            provider = get_asr_provider()
            assert isinstance(provider, StubASRProvider)
        finally:
            del os.environ["ASR_PROVIDER"]

    def test_get_llm_provider_explicit_stub(self):
        os.environ["LLM_PROVIDER"] = "stub"
        try:
            provider = get_llm_provider()
            assert isinstance(provider, StubLLMProvider)
        finally:
            del os.environ["LLM_PROVIDER"]

    def test_get_asr_provider_unknown_raises(self):
        os.environ["ASR_PROVIDER"] = "nonexistent_provider"
        try:
            with pytest.raises(ValueError, match="Unknown ASR provider"):
                get_asr_provider()
        finally:
            del os.environ["ASR_PROVIDER"]

    def test_get_llm_provider_unknown_raises(self):
        os.environ["LLM_PROVIDER"] = "nonexistent_provider"
        try:
            with pytest.raises(ValueError, match="Unknown LLM provider"):
                get_llm_provider()
        finally:
            del os.environ["LLM_PROVIDER"]
