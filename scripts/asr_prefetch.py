#!/usr/bin/env python3
"""Prefetch & warmup a faster-whisper model: download, load, first transcribe.

Usage:
    python scripts/asr_prefetch.py --size medium --device cuda --compute float16
    python scripts/asr_prefetch.py --size large-v3 --device cuda --compute float16
    python scripts/asr_prefetch.py --size small --device cpu --compute int8
"""

import argparse
import math
import struct
import sys
import tempfile
import time
import wave
from pathlib import Path


def _generate_silent_wav(path: str, duration_sec: float = 2.0, sample_rate: int = 16000) -> None:
    """Generate a short WAV file with near-silence (tiny sine to avoid VAD skip)."""
    n_samples = int(sample_rate * duration_sec)
    amplitude = 100  # very quiet
    with wave.open(path, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = b""
        for i in range(n_samples):
            value = int(amplitude * math.sin(2 * math.pi * 440 * i / sample_rate))
            frames += struct.pack("<h", value)
        wf.writeframes(frames)


def main() -> None:
    parser = argparse.ArgumentParser(description="Prefetch & warmup faster-whisper model")
    parser.add_argument("--size", default="medium", help="Model size: small|medium|large-v3")
    parser.add_argument("--device", default="cuda", help="Device: cuda|cpu")
    parser.add_argument("--compute", default="float16", help="Compute type: float16|int8")
    parser.add_argument("--download-root", default="/mnt/data/models/whisper", help="Model download directory")
    args = parser.parse_args()

    print(f"[prefetch] size={args.size} device={args.device} compute={args.compute} root={args.download_root}")

    # --- Load model ---
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("ERROR: faster-whisper not installed. Run: pip install faster-whisper", file=sys.stderr)
        sys.exit(1)

    model_path = args.size
    local_dir = Path(args.download_root) / args.size
    if local_dir.exists():
        model_path = str(local_dir)
        print(f"[prefetch] Using local model: {model_path}")
    else:
        print(f"[prefetch] Local dir {local_dir} not found, will download from HuggingFace...")

    try:
        t0 = time.monotonic()
        model = WhisperModel(
            model_path,
            device=args.device,
            compute_type=args.compute,
            download_root=args.download_root,
        )
        load_sec = time.monotonic() - t0
        print(f"[prefetch] Model loaded in {load_sec:.2f}s")
    except Exception as exc:
        _handle_error(exc, args)
        sys.exit(1)

    # --- Warmup transcribe ---
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        _generate_silent_wav(wav_path, duration_sec=2.0)
        t0 = time.monotonic()
        segments, _info = model.transcribe(wav_path, language="ru", beam_size=5)
        # Consume iterator
        for _ in segments:
            pass
        first_transcribe_sec = time.monotonic() - t0
        print(f"[prefetch] First transcribe (2s silence) in {first_transcribe_sec:.2f}s")
    except Exception as exc:
        _handle_error(exc, args)
        sys.exit(1)
    finally:
        Path(wav_path).unlink(missing_ok=True)

    # --- Summary ---
    print()
    print(f"model_size        : {args.size}")
    print(f"device            : {args.device}")
    print(f"compute_type      : {args.compute}")
    print(f"load_sec          : {load_sec:.2f}")
    print(f"first_transcribe_sec: {first_transcribe_sec:.2f}")
    print()
    print("[prefetch] Done. Model is cached and ready.")


def _handle_error(exc: Exception, args) -> None:
    """Print user-friendly error message for common CUDA/OOM failures."""
    msg = str(exc).lower()
    print(f"\nERROR: {exc}", file=sys.stderr)

    if "out of memory" in msg or "oom" in msg or "cuda" in msg or "cublas" in msg:
        print(
            "\n--- GPU memory issue. Try one of these: ---\n"
            "  1. Use --device cpu --compute int8\n"
            "  2. Use a smaller model (--size small)\n"
            "  3. Lower LLM GPU layers: export LLM_N_GPU_LAYERS=20\n"
            "  4. Kill other GPU processes: nvidia-smi\n",
            file=sys.stderr,
        )
    elif "library" in msg or "libcublas" in msg or "libcudnn" in msg:
        print(
            "\n--- Missing CUDA library. Install: ---\n"
            "  sudo apt-get install -y libcublas-12-9\n"
            "  # If cuDNN needed: sudo apt-get install -y libcudnn9-cuda-12\n",
            file=sys.stderr,
        )


if __name__ == "__main__":
    main()
