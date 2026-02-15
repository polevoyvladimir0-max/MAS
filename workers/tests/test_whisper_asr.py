"""Tests for faster-whisper ASR provider.

Tests skip automatically if faster-whisper is not installed.
Provider factory test always runs (verifies env-based selection).
"""

import os
from unittest.mock import patch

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


class TestWhisperDeviceDetection:
    """Test device/compute auto-detection — reads env at call time now."""

    def test_explicit_cpu(self):
        """Explicit WHISPER_DEVICE=cpu returns cpu."""
        from workers.providers.whisper_asr import _detect_device_and_compute
        with patch.dict(os.environ, {"WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "float32"}):
            device, compute = _detect_device_and_compute()
            assert device == "cpu"
            assert compute == "float32"

    def test_auto_device(self):
        """WHISPER_DEVICE=auto detects cpu or cuda."""
        from workers.providers.whisper_asr import _detect_device_and_compute
        with patch.dict(os.environ, {"WHISPER_DEVICE": "auto", "WHISPER_COMPUTE_TYPE": "auto"}):
            device, compute = _detect_device_and_compute()
            assert device in ("cpu", "cuda")
            if device == "cpu":
                assert compute == "int8"
            else:
                assert compute == "float16"

    def test_auto_compute_with_explicit_device(self):
        """WHISPER_COMPUTE_TYPE=auto derives from device."""
        from workers.providers.whisper_asr import _detect_device_and_compute
        with patch.dict(os.environ, {"WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "auto"}):
            device, compute = _detect_device_and_compute()
            assert device == "cpu"
            assert compute == "int8"
