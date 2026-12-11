#!/usr/bin/env python3
"""Transcribe a 16 kHz mono PCM WAV file with faster-whisper.

Loads PCM samples directly with wave + numpy to avoid PyAV metadata_errors
incompatibilities in newer av releases, automatically configures pip-installed
NVIDIA CUDA libraries when available, and reports long speech gaps for visual
inspection.
"""

import argparse
import glob
import os
import sys
import time
import wave

import numpy as np


def ensure_cuda_lib_path() -> None:
    """Re-exec once with pip-installed NVIDIA library directories on LD_LIBRARY_PATH."""
    if os.environ.get("_BVS_LD_READY") == "1":
        return
    site_dirs = glob.glob(os.path.join(sys.prefix, "lib*", "python*", "site-packages"))
    nvidia_libs = []
    for site in site_dirs:
        nvidia_libs.extend(glob.glob(os.path.join(site, "nvidia", "*", "lib")))
    existing = os.environ.get("LD_LIBRARY_PATH", "")
    missing = [p for p in nvidia_libs if p not in existing.split(":")]
    if missing:
        os.environ["LD_LIBRARY_PATH"] = ":".join(missing + ([existing] if existing else []))
        os.environ["_BVS_LD_READY"] = "1"
        os.execv(sys.executable, [sys.executable, *sys.argv])


def fmt_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def load_wav_float32(path: str) -> tuple[np.ndarray, float]:
    with wave.open(path, "rb") as wf:
        channels = wf.getnchannels()
        rate = wf.getframerate()
        width = wf.getsampwidth()
        if channels != 1 or rate != 16000 or width != 2:
            raise ValueError(
                f"Expected 16 kHz mono 16-bit PCM WAV, got {rate} Hz, {channels} ch, {width * 8}-bit"
            )
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, n_frames / float(rate)


def load_model(model_name: str, device: str, cpu_threads: int):
    from faster_whisper import WhisperModel

    if device in ("auto", "cuda"):
        try:
            return WhisperModel(model_name, device="cuda", compute_type="float16"), "cuda"
        except Exception as exc:
            if device == "cuda":
                raise
            print(f"CUDA unavailable ({exc}); falling back to CPU int8...", file=sys.stderr, flush=True)
    return WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads), "cpu"


def main() -> None:
    parser = argparse.ArgumentParser(description="Transcribe 16 kHz mono PCM WAV using faster-whisper.")
    parser.add_argument("audio_wav", help="Path to 16 kHz mono 16-bit PCM WAV file")
    parser.add_argument("-o", "--output", default="transcript.txt", help="Output transcript path")
    parser.add_argument(
        "--model",
        default="deepdml/faster-whisper-large-v3-turbo-ct2",
        help="faster-whisper model name or local path",
    )
    parser.add_argument("--language", default=None, help="Language code (e.g. zh, en); omit for auto-detect")
    parser.add_argument("--prompt", default=None, help="Optional initial prompt for domain vocabulary")
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto", help="Inference device")
    parser.add_argument("--cpu-threads", type=int, default=min(16, os.cpu_count() or 4))
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument(
        "--gap-threshold",
        type=float,
        default=15.0,
        help="Minimum silence/music gap duration (seconds) to report for visual inspection",
    )
    args = parser.parse_args()

    if args.device != "cpu":
        ensure_cuda_lib_path()

    t0 = time.time()
    model, active_device = load_model(args.model, args.device, args.cpu_threads)
    print(f"Loaded {args.model} on {active_device} in {time.time() - t0:.1f}s", flush=True)

    audio, duration = load_wav_float32(args.audio_wav)
    lang = None if not args.language or args.language == "auto" else args.language

    t1 = time.time()
    segments_iter, info = model.transcribe(
        audio,
        language=lang,
        beam_size=args.beam_size,
        vad_filter=True,
        initial_prompt=args.prompt,
    )
    print(f"Detected language: {info.language} ({info.language_probability:.2f})", flush=True)

    lines = []
    gaps = []
    prev_end = 0.0
    for seg in segments_iter:
        if seg.start - prev_end >= args.gap_threshold:
            gaps.append((prev_end, seg.start))
        prev_end = max(prev_end, seg.end)
        lines.append(f"[{fmt_time(seg.start)} - {fmt_time(seg.end)}] {seg.text.strip()}")

    if duration - prev_end >= args.gap_threshold:
        gaps.append((prev_end, duration))

    with open(args.output, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))

    print(f"Transcribed {len(lines)} segments in {time.time() - t1:.1f}s -> {args.output}", flush=True)
    if gaps:
        windows_arg = ",".join(f"{int(a)}-{int(round(b))}" for a, b in gaps)
        print(f"Speech gaps >= {args.gap_threshold:.0f}s (check visually):", flush=True)
        for a, b in gaps:
            print(f"  {fmt_time(a)} - {fmt_time(b)} ({b - a:.1f}s)", flush=True)
        print(f"Suggested --windows arg: {windows_arg}", flush=True)


if __name__ == "__main__":
    main()
