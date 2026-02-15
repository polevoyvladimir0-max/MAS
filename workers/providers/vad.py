"""Silero VAD provider — strips silence from audio before ASR.

Loads the Silero VAD model lazily on first call (singleton).
Accepts raw audio bytes (opus/wav/mp3), decodes via ffmpeg to 16 kHz mono PCM,
then applies VAD to strip long silence regions.

Requirements:
  pip install silero-vad torch torchaudio
  apt-get install ffmpeg   (for opus/mp3 decode)
"""

import io
import logging
import struct
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

# ── Singleton model holder ──────────────────────────────────────────────────

_vad_model = None
_vad_utils = None


def _load_vad_model():
    """Load Silero VAD model lazily (once per process)."""
    global _vad_model, _vad_utils
    if _vad_model is not None:
        return _vad_model, _vad_utils

    import torch

    model, utils = torch.hub.load(
        repo_or_dir="snakers4/silero-vad",
        model="silero_vad",
        force_reload=False,
        trust_repo=True,
    )
    _vad_model = model
    _vad_utils = utils
    logger.info("Silero VAD model loaded")
    return _vad_model, _vad_utils


# ── Audio decoding via ffmpeg ───────────────────────────────────────────────

SAMPLE_RATE = 16000  # Silero VAD expects 16 kHz


def _decode_audio_to_pcm16(audio_data: bytes) -> bytes:
    """Decode any audio format to 16 kHz mono s16le PCM via ffmpeg.

    Returns raw PCM bytes (int16 little-endian).
    """
    with tempfile.NamedTemporaryFile(suffix=".audio", delete=False) as tmp:
        tmp.write(audio_data)
        tmp_path = tmp.name

    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", tmp_path,
            "-ar", str(SAMPLE_RATE),
            "-ac", "1",
            "-f", "s16le",
            "-acodec", "pcm_s16le",
            "pipe:1",
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=60,
        )
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")[-500:]
            raise RuntimeError(f"ffmpeg failed (rc={result.returncode}): {stderr}")
        return result.stdout
    finally:
        Path(tmp_path).unlink(missing_ok=True)


def _pcm16_to_float32(pcm_bytes: bytes) -> list[float]:
    """Convert int16 PCM bytes to list of float32 samples in [-1.0, 1.0]."""
    n_samples = len(pcm_bytes) // 2
    samples = struct.unpack(f"<{n_samples}h", pcm_bytes[: n_samples * 2])
    return [s / 32768.0 for s in samples]


def _float32_to_pcm16(samples: list[float]) -> bytes:
    """Convert float32 samples back to int16 PCM bytes."""
    int_samples = [max(-32768, min(32767, int(s * 32768))) for s in samples]
    return struct.pack(f"<{len(int_samples)}h", *int_samples)


# ── Public API ──────────────────────────────────────────────────────────────

# Silence gap shorter than this (seconds) is kept (intra-phrase pause)
MIN_SILENCE_DURATION_SEC = 0.5

# Padding around speech chunks (seconds)
SPEECH_PAD_SEC = 0.1


def strip_silence(
    audio_data: bytes,
    min_silence_duration: float = MIN_SILENCE_DURATION_SEC,
    speech_pad: float = SPEECH_PAD_SEC,
) -> bytes:
    """Strip silence from audio using Silero VAD.

    Args:
        audio_data: Raw audio bytes in any ffmpeg-supported format.
        min_silence_duration: Minimum silence gap to strip (seconds).
        speech_pad: Padding around speech segments (seconds).

    Returns:
        PCM16 audio bytes with silence removed, 16 kHz mono.
        If VAD fails or finds no speech, returns the decoded PCM unchanged.
    """
    import torch

    # 1. Decode to PCM
    pcm_bytes = _decode_audio_to_pcm16(audio_data)
    total_samples = len(pcm_bytes) // 2
    duration_sec = total_samples / SAMPLE_RATE
    logger.info("VAD input: %d samples, %.1f sec", total_samples, duration_sec)

    if total_samples < SAMPLE_RATE:  # < 1 sec — skip VAD
        logger.info("Audio too short for VAD (%.1f sec), passing through", duration_sec)
        return pcm_bytes

    # 2. Convert to float tensor
    float_samples = _pcm16_to_float32(pcm_bytes)
    audio_tensor = torch.FloatTensor(float_samples)

    # 3. Load model and get speech timestamps
    model, utils = _load_vad_model()
    get_speech_timestamps = utils[0]

    try:
        speech_timestamps = get_speech_timestamps(
            audio_tensor,
            model,
            sampling_rate=SAMPLE_RATE,
            min_silence_duration_ms=int(min_silence_duration * 1000),
            speech_pad_ms=int(speech_pad * 1000),
            return_seconds=False,  # return sample indices
        )
    except Exception as e:
        logger.warning("VAD failed, passing through unchanged: %s", e)
        return pcm_bytes

    if not speech_timestamps:
        logger.warning("VAD found no speech, passing through unchanged")
        return pcm_bytes

    # 4. Collect speech chunks
    speech_chunks: list[float] = []
    for ts in speech_timestamps:
        start = max(0, ts["start"])
        end = min(total_samples, ts["end"])
        speech_chunks.extend(float_samples[start:end])

    speech_duration = len(speech_chunks) / SAMPLE_RATE
    stripped = duration_sec - speech_duration
    logger.info(
        "VAD result: %d speech chunks, %.1f sec speech, %.1f sec silence stripped",
        len(speech_timestamps), speech_duration, stripped,
    )

    # 5. Convert back to PCM16
    return _float32_to_pcm16(speech_chunks)
