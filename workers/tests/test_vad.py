"""Tests for Silero VAD provider.

These tests skip automatically if silero-vad/torch are not installed.
PCM/WAV conversion tests run without torch (pure stdlib).
"""

import io
import struct
import wave

import pytest

# Core VAD functions are importable without torch (they use stdlib)
from workers.providers.vad import (
    SAMPLE_RATE,
    _pcm16_to_wav,
)

# Skip VAD-model-dependent tests if torch not available
try:
    import torch
    from workers.providers.vad import strip_silence
    HAS_VAD = True
except ImportError:
    HAS_VAD = False

# numpy-based PCM functions — import always works, numpy is optional inside
from workers.providers.vad import _float32_to_pcm16, _pcm16_to_float32


class TestPCMConversion:
    """Test PCM16 <-> float32 conversion."""

    def test_roundtrip(self):
        """Convert PCM16 -> float32 -> PCM16 produces same data."""
        import math
        n = 1000
        samples = [int(16000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE)) for i in range(n)]
        pcm = struct.pack(f"<{n}h", *samples)

        floats = _pcm16_to_float32(pcm)
        assert len(floats) == n

        pcm_back = _float32_to_pcm16(floats)
        assert len(pcm_back) == len(pcm)

    def test_empty_input(self):
        """Empty PCM input produces empty output."""
        floats = _pcm16_to_float32(b"")
        assert len(floats) == 0
        pcm = _float32_to_pcm16([])
        assert pcm == b""

    def test_factory_returns_pcm(self):
        """Verify _float32_to_pcm16 output is valid PCM16."""
        samples = [0.0, 0.5, -0.5, 1.0, -1.0]
        pcm = _float32_to_pcm16(samples)
        assert len(pcm) == len(samples) * 2  # 2 bytes per sample

        # Unpack and verify
        unpacked = struct.unpack(f"<{len(samples)}h", pcm)
        assert unpacked[0] == 0
        assert unpacked[1] == 16384  # 0.5 * 32768
        assert unpacked[2] == -16384
        assert unpacked[3] == 32767  # clipped to max
        assert unpacked[4] == -32768  # clipped to min


class TestPCM16ToWAV:
    """Test PCM16 -> WAV container wrapping."""

    def test_valid_wav_header(self):
        """_pcm16_to_wav produces valid WAV with correct properties."""
        n = 8000  # 0.5 sec at 16 kHz
        pcm = struct.pack(f"<{n}h", *([0] * n))

        wav_bytes = _pcm16_to_wav(pcm)

        # Must start with RIFF header
        assert wav_bytes[:4] == b"RIFF"
        assert wav_bytes[8:12] == b"WAVE"

        # Parse with wave module
        buf = io.BytesIO(wav_bytes)
        with wave.open(buf, "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == SAMPLE_RATE
            assert wf.getnframes() == n

    def test_empty_pcm_produces_valid_wav(self):
        """Empty PCM input produces valid empty WAV."""
        wav_bytes = _pcm16_to_wav(b"")

        assert wav_bytes[:4] == b"RIFF"
        buf = io.BytesIO(wav_bytes)
        with wave.open(buf, "rb") as wf:
            assert wf.getnframes() == 0

    def test_roundtrip_data_integrity(self):
        """PCM data survives WAV wrapping and extraction."""
        import math
        n = 100
        samples = [int(10000 * math.sin(2 * math.pi * 440 * i / SAMPLE_RATE)) for i in range(n)]
        pcm = struct.pack(f"<{n}h", *samples)

        wav_bytes = _pcm16_to_wav(pcm)

        buf = io.BytesIO(wav_bytes)
        with wave.open(buf, "rb") as wf:
            frames = wf.readframes(wf.getnframes())

        assert frames == pcm


@pytest.mark.skipif(not HAS_VAD, reason="silero-vad or torch not installed")
class TestStripSilence:
    """Integration tests for strip_silence (require ffmpeg + torch)."""

    def test_short_audio_passthrough_returns_wav(self):
        """Audio shorter than 1 sec passes through as WAV."""
        # Generate 0.5 sec of silence as WAV (strip_silence needs ffmpeg-decodable input)
        n = SAMPLE_RATE // 2
        pcm = struct.pack(f"<{n}h", *([0] * n))
        input_wav = _pcm16_to_wav(pcm)

        result = strip_silence(input_wav)

        # Result should be valid WAV
        assert result[:4] == b"RIFF"
        buf = io.BytesIO(result)
        with wave.open(buf, "rb") as wf:
            assert wf.getnchannels() == 1
            assert wf.getsampwidth() == 2
            assert wf.getframerate() == SAMPLE_RATE
