"""Silero VAD provider — strips silence from audio before ASR.

Loads the Silero VAD model lazily on first call (singleton).
Accepts raw audio bytes (opus/wav/mp3), decodes via ffmpeg to 16 kHz mono PCM,
then applies VAD to strip long silence regions.
Returns WAV container (not raw PCM) so downstream tools (ffmpeg/whisper) can decode it.

Requirements:
  pip install silero-vad torch torchaudio
  apt-get install ffmpeg   (for opus/mp3 decode)
"""

import io
import logging
import os
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

logger = logging.getLogger(__name__)

# ── Singleton model holder ──────────────────────────────────────────────────

_vad_model = None
_vad_utils = None


def _load_vad_model():
    """Load Silero VAD model lazily (once per process).

    Tries local model first (VAD_MODEL_DIR env), falls back to GitHub download.
    """
    global _vad_model, _vad_utils
    if _vad_model is not None:
        return _vad_model, _vad_utils

    import torch

    # Try local model first (for offline/air-gapped environments)
    local_model_dir = os.environ.get("VAD_MODEL_DIR", "/app/models/vad")
    if os.path.isdir(local_model_dir) and os.path.exists(
        os.path.join(local_model_dir, "silero_vad.onnx")
    ):
        logger.info("Loading Silero VAD from local dir: %s", local_model_dir)
        model, utils = torch.hub.load(
            repo_or_dir=local_model_dir,
            model="silero_vad",
            source="local",
            trust_repo=True,
        )
    else:
        logger.info("Downloading Silero VAD from GitHub...")
        # NOTE: trust_repo=True allows execution of arbitrary code from the repo.
        # For production, pin a specific commit or use local model (VAD_MODEL_DIR).
        # See: https://github.com/snakers4/silero-vad/releases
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


def _pcm16_to_float32(pcm_bytes: bytes):
    """Convert int16 PCM bytes to float32 array. Uses numpy if available."""
    try:
        import numpy as np
        return np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
    except ImportError:
        n_samples = len(pcm_bytes) // 2
        samples = struct.unpack(f"<{n_samples}h", pcm_bytes[: n_samples * 2])
        return [s / 32768.0 for s in samples]


def _float32_to_pcm16(samples) -> bytes:
    """Convert float32 samples back to int16 PCM bytes. Uses numpy if available."""
    try:
        import numpy as np
        if isinstance(samples, np.ndarray):
            int_samples = np.clip(samples * 32768, -32768, 32767).astype(np.int16)
            return int_samples.tobytes()
    except ImportError:
        pass
    # Fallback: list of floats
    int_samples = [max(-32768, min(32767, int(s * 32768))) for s in samples]
    return struct.pack(f"<{len(int_samples)}h", *int_samples)


def _pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    """Wrap raw PCM16 bytes in WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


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
        WAV bytes (16 kHz mono PCM16 in WAV container) with silence removed.
        If VAD fails or finds no speech, returns the decoded audio as WAV unchanged.
    """
    import torch

    # 1. Decode to PCM
    pcm_bytes = _decode_audio_to_pcm16(audio_data)
    total_samples = len(pcm_bytes) // 2
    duration_sec = total_samples / SAMPLE_RATE
    logger.info("VAD input: %d samples, %.1f sec", total_samples, duration_sec)

    if total_samples < SAMPLE_RATE:  # < 1 sec — skip VAD
        logger.info("Audio too short for VAD (%.1f sec), passing through", duration_sec)
        return _pcm16_to_wav(pcm_bytes)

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
        return _pcm16_to_wav(pcm_bytes)

    if not speech_timestamps:
        logger.warning("VAD found no speech, passing through unchanged")
        return _pcm16_to_wav(pcm_bytes)

    # 4. Collect speech chunks
    speech_chunks = []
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

    # 5. Convert back to PCM16 and wrap in WAV container
    pcm_result = _float32_to_pcm16(speech_chunks)
    return _pcm16_to_wav(pcm_result)
