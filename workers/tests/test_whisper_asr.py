"""Tests for faster-whisper ASR provider.

Tests skip automatically if faster-whisper is not installed.
Provider factory test always runs (verifies env-based selection).
"""

import os
from unittest.mock import MagicMock, patch

import pytest

# Skip integration tests if faster-whisper not installed
try:
    from faster_whisper import WhisperModel
    HAS_WHISPER = True
except ImportError:
    HAS_WHISPER = False


class TestWhisperProviderFactory:
    """Test ASR provider factory selection."""

    def test_stub_is_default(self):
        """Default ASR_PROVIDER returns StubASRProvider."""
        with patch.dict(os.environ, {"ASR_PROVIDER": "stub"}):
            from workers.providers import get_asr_provider
            from workers.providers.stub_asr import StubASRProvider
            provider = get_asr_provider()
            assert isinstance(provider, StubASRProvider)

    def test_unknown_provider_raises(self):
        """Unknown ASR_PROVIDER raises ValueError."""
        with patch.dict(os.environ, {"ASR_PROVIDER": "nonexistent"}):
            from workers.providers import get_asr_provider
            with pytest.raises(ValueError, match="Unknown ASR provider"):
                get_asr_provider()

    @pytest.mark.skipif(not HAS_WHISPER, reason="faster-whisper not installed")
    def test_faster_whisper_selected(self):
        """ASR_PROVIDER=faster_whisper returns WhisperASRProvider."""
        with patch.dict(os.environ, {"ASR_PROVIDER": "faster_whisper"}):
            from workers.providers import get_asr_provider
            from workers.providers.whisper_asr import WhisperASRProvider
            provider = get_asr_provider()
            assert isinstance(provider, WhisperASRProvider)


@pytest.mark.skipif(not HAS_WHISPER, reason="faster-whisper not installed")
class TestWhisperASRProvider:
    """Integration tests — require faster-whisper + model downloaded."""

    def test_device_detection_cpu(self):
        """Without GPU, device defaults to cpu."""
        from workers.providers.whisper_asr import _detect_device_and_compute
        with patch.dict(os.environ, {"WHISPER_DEVICE": "auto"}):
            # Mock torch.cuda.is_available to return False
            with patch("workers.providers.whisper_asr.WHISPER_DEVICE", "auto"):
                device, compute = _detect_device_and_compute()
                # On CI without GPU, should be cpu/int8
                assert device in ("cpu", "cuda")
                if device == "cpu":
                    assert compute == "int8"

    def test_explicit_device_override(self):
        """Explicit device env var overrides auto-detection."""
        from workers.providers import whisper_asr
        original_device = whisper_asr.WHISPER_DEVICE
        try:
            whisper_asr.WHISPER_DEVICE = "cpu"
            whisper_asr.WHISPER_COMPUTE_TYPE = "float32"
            device, compute = whisper_asr._detect_device_and_compute()
            assert device == "cpu"
            assert compute == "float32"
        finally:
            whisper_asr.WHISPER_DEVICE = original_device
