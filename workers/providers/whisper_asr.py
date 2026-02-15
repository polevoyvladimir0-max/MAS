"""faster-whisper ASR provider — GPU with CPU fallback.

Model loaded lazily on first call (singleton).
Accepts raw audio bytes, decodes via ffmpeg to WAV for faster-whisper.

Requirements:
  pip install faster-whisper
  apt-get install ffmpeg
"""

import logging
import os
import subprocess
import tempfile
import time
from pathlib import Path

from workers.providers.base import ASRProvider, ASRResult

logger = logging.getLogger(__name__)

# ── Configuration via env vars ──────────────────────────────────────────────

WHISPER_MODEL_SIZE = os.environ.get("WHISPER_MODEL_SIZE", "medium")
WHISPER_DEVICE = os.environ.get("WHISPER_DEVICE", "auto")  # auto | cpu | cuda
WHISPER_COMPUTE_TYPE = os.environ.get("WHISPER_COMPUTE_TYPE", "auto")  # auto | float16 | int8 | float32
WHISPER_BEAM_SIZE = int(os.environ.get("WHISPER_BEAM_SIZE", "5"))
WHISPER_LANGUAGE = os.environ.get("WHISPER_LANGUAGE", "ru")
WHISPER_MODELS_DIR = os.environ.get("WHISPER_MODELS_DIR", "/app/models/whisper")

# ── Singleton model holder ──────────────────────────────────────────────────

_whisper_model = None


def _detect_device_and_compute() -> tuple[str, str]:
    """Auto-detect GPU availability, return (device, compute_type)."""
    device = WHISPER_DEVICE
    compute_type = WHISPER_COMPUTE_TYPE

    if device == "auto":
        try:
            import torch
            device = "cuda" if torch.cuda.is_available() else "cpu"
        except ImportError:
            device = "cpu"

    if compute_type == "auto":
        compute_type = "float16" if device == "cuda" else "int8"

    return device, compute_type


def _load_model():
    """Load faster-whisper model lazily (once per process)."""
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model

    from faster_whisper import WhisperModel

    device, compute_type = _detect_device_and_compute()

    logger.info(
        "Loading faster-whisper model: size=%s, device=%s, compute_type=%s, models_dir=%s",
        WHISPER_MODEL_SIZE, device, compute_type, WHISPER_MODELS_DIR,
    )

    model_path = WHISPER_MODEL_SIZE
    # If local model directory exists, use it
    local_dir = Path(WHISPER_MODELS_DIR) / WHISPER_MODEL_SIZE
    if local_dir.exists():
        model_path = str(local_dir)
        logger.info("Using local model: %s", model_path)

    start = time.monotonic()
    _whisper_model = WhisperModel(
        model_path,
        device=device,
        compute_type=compute_type,
    )
    elapsed = time.monotonic() - start
    logger.info("faster-whisper model loaded in %.1f sec", elapsed)

    return _whisper_model


# ── Audio decoding ──────────────────────────────────────────────────────────

def _decode_to_wav(audio_data: bytes) -> str:
    """Decode audio to 16kHz mono WAV file for faster-whisper.

    Returns path to temporary WAV file. Caller must delete it.
    """
    with tempfile.NamedTemporaryFile(suffix=".input", delete=False) as tmp_in:
        tmp_in.write(audio_data)
        input_path = tmp_in.name

    output_path = input_path + ".wav"
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", input_path,
            "-ar", "16000",
            "-ac", "1",
            output_path,
        ]
        result = subprocess.run(cmd, capture_output=True, timeout=60)
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")[-500:]
            raise RuntimeError(f"ffmpeg failed (rc={result.returncode}): {stderr}")
        return output_path
    finally:
        Path(input_path).unlink(missing_ok=True)


# ── Provider ────────────────────────────────────────────────────────────────

class WhisperASRProvider(ASRProvider):
    """faster-whisper ASR with GPU auto-detection and CPU fallback."""

    async def transcribe(self, audio_data: bytes, language: str = "ru") -> ASRResult:
        """Transcribe audio bytes using faster-whisper.

        Note: faster-whisper is synchronous — this runs in the calling thread.
        Celery workers use prefork pool, so this is safe.
        """
        model = _load_model()

        # Decode to WAV
        wav_path = _decode_to_wav(audio_data)
        try:
            lang = language or WHISPER_LANGUAGE

            start = time.monotonic()
            segments_iter, info = model.transcribe(
                wav_path,
                language=lang,
                beam_size=WHISPER_BEAM_SIZE,
                vad_filter=True,  # built-in Silero VAD filter
                vad_parameters=dict(
                    min_silence_duration_ms=500,
                    speech_pad_ms=100,
                ),
                word_timestamps=False,
            )

            # Consume iterator — faster-whisper uses lazy generation
            segments = []
            full_text_parts = []
            for seg in segments_iter:
                segments.append({
                    "start": round(seg.start, 2),
                    "end": round(seg.end, 2),
                    "text": seg.text.strip(),
                })
                full_text_parts.append(seg.text.strip())

            elapsed = time.monotonic() - start
            full_text = " ".join(full_text_parts)
            duration_sec = info.duration

            logger.info(
                "ASR done: lang=%s, duration=%.1fs, segments=%d, text_len=%d, elapsed=%.1fs, RTF=%.2f",
                info.language, duration_sec, len(segments), len(full_text),
                elapsed, elapsed / max(duration_sec, 0.1),
            )

            return ASRResult(
                text=full_text,
                segments=segments,
                language=info.language,
                duration_sec=duration_sec,
            )
        finally:
            Path(wav_path).unlink(missing_ok=True)
