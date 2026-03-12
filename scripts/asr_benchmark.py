#!/usr/bin/env python3
"""Benchmark faster-whisper models on real audio files.

Usage:
    python scripts/asr_benchmark.py --input test.wav --models small,medium,large-v3 --device cuda --compute float16
    python scripts/asr_benchmark.py --input /path/to/wavs/ --models small,medium --device cuda --compute float16

Output: table with model_size | device | compute | audio_sec | wall_sec | RTF | transcript_len | keyword_hits
"""

import argparse
import gc
import sys
import time
import wave
from pathlib import Path

# Default dental keywords for quality check
_DEFAULT_KEYWORDS = (
    "зуб,зубы,кариес,пульпит,периодонтит,пломба,коронка,канал,каналы,"
    "анестезия,удаление,имплант,десна,корень,рентген,снимок,прикус,"
    "пародонт,эндо,обтурация,ирригация,гипохлорит,кариозн,пломбирован,"
    "артикаин,ультракаин,мепивакаин,лидокаин,адреналин,"
    "верхн,нижн,моляр,премоляр,резец,клык"
)


def _get_audio_duration(wav_path: str) -> float:
    """Get audio duration in seconds using stdlib wave (PCM WAV only)."""
    try:
        with wave.open(wav_path, "rb") as wf:
            return wf.getnframes() / wf.getframerate()
    except Exception as exc:
        print(f"WARNING: cannot read duration from {wav_path} (not PCM WAV or corrupted: {exc}); audio_sec=0.0", file=sys.stderr)
        return 0.0


def _count_keyword_hits(text: str, keywords: list[str]) -> int:
    """Count how many keywords appear in the transcript (case-insensitive)."""
    lower = text.lower()
    return sum(1 for kw in keywords if kw in lower)


def _collect_wav_files(input_path: str) -> list[Path]:
    """Collect WAV files from a file path or directory."""
    p = Path(input_path)
    if p.is_file():
        return [p]
    if p.is_dir():
        files = sorted(p.glob("*.wav"))
        if not files:
            print(f"WARNING: No .wav files found in {p}", file=sys.stderr)
        return files
    print(f"ERROR: {input_path} is not a file or directory", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark faster-whisper models")
    parser.add_argument("--input", required=True, help="Path to WAV file or directory of WAVs")
    parser.add_argument("--models", default="small,medium,large-v3", help="Comma-separated model sizes")
    parser.add_argument("--device", default="cuda", help="Device: cuda|cpu")
    parser.add_argument("--compute", default="float16", help="Compute type: float16|int8")
    parser.add_argument("--download-root", default="/mnt/data/models/whisper", help="Model download directory")
    parser.add_argument("--keywords", default=None, help="Comma-separated keywords for quality check")
    args = parser.parse_args()

    from faster_whisper import WhisperModel

    wav_files = _collect_wav_files(args.input)
    model_sizes = [s.strip() for s in args.models.split(",")]
    keywords = [k.strip() for k in (args.keywords or _DEFAULT_KEYWORDS).split(",") if k.strip()]

    print(f"Files: {len(wav_files)}, Models: {model_sizes}, Device: {args.device}, Compute: {args.compute}")
    print(f"Keywords: {len(keywords)}")
    print()

    # Header
    header = f"{'model_size':<12} | {'device':<6} | {'compute':<8} | {'audio_sec':>9} | {'wall_sec':>8} | {'RTF':>6} | {'txt_len':>7} | {'kw_hits':>7}"
    sep = "-" * len(header)
    print(header)
    print(sep)

    for model_size in model_sizes:
        model_path = model_size
        local_dir = Path(args.download_root) / model_size
        if local_dir.exists():
            model_path = str(local_dir)

        # Load model
        try:
            model = WhisperModel(
                model_path,
                device=args.device,
                compute_type=args.compute,
                download_root=args.download_root,
            )
        except Exception as exc:
            print(f"{model_size:<12} | LOAD ERROR: {exc}", file=sys.stderr)
            continue

        for wav_file in wav_files:
            audio_sec = _get_audio_duration(str(wav_file))

            t0 = time.monotonic()
            try:
                segments_iter, info = model.transcribe(
                    str(wav_file),
                    language="ru",
                    beam_size=5,
                    vad_filter=True,
                    vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=100),
                    word_timestamps=False,
                )
                text_parts = []
                for seg in segments_iter:
                    text_parts.append(seg.text.strip())
                full_text = " ".join(text_parts)
            except Exception as exc:
                wall_sec = time.monotonic() - t0
                print(f"{model_size:<12} | {args.device:<6} | {args.compute:<8} | {audio_sec:>9.1f} | ERROR: {exc}")
                continue

            wall_sec = time.monotonic() - t0
            rtf = wall_sec / max(audio_sec, 0.1)
            txt_len = len(full_text)
            kw_hits = _count_keyword_hits(full_text, keywords)

            print(
                f"{model_size:<12} | {args.device:<6} | {args.compute:<8} | "
                f"{audio_sec:>9.1f} | {wall_sec:>8.2f} | {rtf:>6.3f} | "
                f"{txt_len:>7} | {kw_hits:>7}"
            )

        # Release model to free GPU memory before loading next
        del model
        gc.collect()  # prompt Python to release ctranslate2 CUDA buffers

    print(sep)
    print("Done.")


if __name__ == "__main__":
    main()
