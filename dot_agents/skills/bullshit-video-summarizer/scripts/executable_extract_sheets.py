#!/usr/bin/env python3
"""Extract timestamped contact sheets or full-res frames via PyAV + ffmpeg.

Decodes video streams using PyAV (which bundles H.264/HEVC decoders even when
the system ffmpeg omits them) and pipes rgb24 frames to ffmpeg for tiling.
"""

import argparse
import os
import subprocess
import tempfile

import av
import numpy as np

# 5x7 bitmap glyphs for stamping exact MM:SS / HH:MM:SS timestamps onto frames.
FONT_5X7 = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    ":": ("00000", "00100", "00100", "00000", "00100", "00100", "00000"),
}


def fmt_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def stamp_label(rgb: np.ndarray, label: str) -> np.ndarray:
    """Burn a high-contrast timestamp label onto the top-left corner of an rgb24 array."""
    h, w, _ = rgb.shape
    scale = max(2, min(6, w // 320))
    pad = scale * 2
    char_w = 6 * scale
    box_w = min(w, pad * 2 + len(label) * char_w)
    box_h = min(h, pad * 2 + 7 * scale)
    rgb[:box_h, :box_w] = (rgb[:box_h, :box_w].astype(np.uint16) // 4).astype(np.uint8)

    for idx, ch in enumerate(label):
        glyph = FONT_5X7.get(ch)
        if not glyph:
            continue
        x0 = pad + idx * char_w
        for gy, row in enumerate(glyph):
            y0 = pad + gy * scale
            if y0 + scale > h:
                break
            for gx, bit in enumerate(row):
                if bit == "1":
                    x1 = x0 + gx * scale
                    if x1 + scale <= w:
                        rgb[y0 : y0 + scale, x1 : x1 + scale] = (255, 225, 64)
    return rgb


def parse_windows(spec: str) -> list[tuple[float, float]]:
    windows = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        start_s, end_s = part.split("-", 1)
        windows.append((float(start_s), float(end_s)))
    return sorted(windows)


def save_exact_frames(video_path: str, out_dir: str, timestamps: list[float]) -> None:
    container = av.open(video_path)
    stream = container.streams.video[0]
    for target in sorted(timestamps):
        seek_pts = int(max(0.0, target - 5.0) * 1_000_000)
        container.seek(seek_pts)
        saved = False
        for pkt in container.demux(stream):
            for frame in pkt.decode():
                t = float(frame.pts * frame.time_base)
                if t >= target:
                    rgb = frame.to_ndarray(format="rgb24")
                    fh, fw, _ = rgb.shape
                    out_jpg = os.path.join(out_dir, f"exact_{int(round(target)):04d}s.jpg")
                    with tempfile.NamedTemporaryFile(suffix=".ppm", delete=False) as tmp:
                        tmp.write(f"P6\n{fw} {fh}\n255\n".encode("ascii") + rgb.tobytes())
                        tmp_path = tmp.name
                    try:
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", tmp_path, "-q:v", "2", out_jpg],
                            check=True,
                            capture_output=True,
                        )
                    finally:
                        os.unlink(tmp_path)
                    print(f"Saved {out_jpg} (actual pts {t:.2f}s)")
                    saved = True
                    break
            if saved:
                break
        if not saved:
            print(f"Warning: could not reach timestamp {target}s")


def generate_sheets(
    video_path: str,
    out_dir: str,
    prefix: str,
    interval: float,
    windows: list[tuple[float, float]] | None,
    grid: str,
    thumb_width: int,
) -> None:
    container = av.open(video_path)
    stream = container.streams.video[0]
    w, h = stream.width, stream.height
    out_pattern = os.path.join(out_dir, f"{prefix}_%02d.jpg")

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-r",
        "1",
        "-i",
        "-",
        "-vf",
        f"scale={thumb_width}:-2,tile={grid}",
        "-q:v",
        "3",
        out_pattern,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    next_t = 0.0
    count = 0
    for pkt in container.demux(stream):
        for frame in pkt.decode():
            t = float(frame.pts * frame.time_base)
            if windows is not None:
                in_win = any(a <= t <= b for a, b in windows)
                if not in_win:
                    continue
            if t >= next_t:
                rgb = stamp_label(frame.to_ndarray(format="rgb24").copy(), fmt_time(t))
                proc.stdin.write(rgb.tobytes())
                count += 1
                next_t = t + interval

    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {err.decode(errors='replace')[-500:]}")
    print(f"Extracted {count} frames into {out_dir}/{prefix}_*.jpg (grid {grid})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract timestamped video contact sheets or exact frames.")
    parser.add_argument("video", help="Input video file")
    parser.add_argument("--out-dir", default="frames", help="Output directory")
    parser.add_argument("--prefix", default="sheet", help="Contact sheet filename prefix")
    parser.add_argument("--interval", type=float, default=12.0, help="Sampling interval in seconds")
    parser.add_argument("--windows", default=None, help="Comma-separated start-end windows in seconds")
    parser.add_argument("--grid", default="4x5", help="ffmpeg tile layout COLSxROWS")
    parser.add_argument("--thumb-width", type=int, default=480, help="Tile width in pixels")
    parser.add_argument(
        "--exact-timestamps",
        default=None,
        help="Comma-separated timestamps in seconds to extract full-res individual JPEGs",
    )
    args = parser.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    if args.exact_timestamps:
        ts = [float(x.strip()) for x in args.exact_timestamps.split(",") if x.strip()]
        save_exact_frames(args.video, args.out_dir, ts)
    else:
        windows = parse_windows(args.windows) if args.windows else None
        generate_sheets(args.video, args.out_dir, args.prefix, args.interval, windows, args.grid, args.thumb_width)


if __name__ == "__main__":
    main()
