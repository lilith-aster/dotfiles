#!/usr/bin/env python3
"""Shrink a screenshot before anyone looks at it.

Crops (optionally), downscales to a maximum side length, optionally converts to
grayscale and overlays a coordinate grid, then writes a compressed copy. The
input file is never modified.

Prints one line describing the result, including the mapping needed to turn a
coordinate measured on the output image back into source-image pixels:

    src_x = crop_x + out_x / scale      src_y = crop_y + out_y / scale

Requires Pillow (`python3 -m pip install pillow`, or run with
`uv run --with pillow shot.py ...`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageOps
except ImportError:  # pragma: no cover
    sys.exit("shot.py: Pillow is missing; run via `uv run --with pillow shot.py ...`")


def parse_box(value: str, width: int, height: int) -> tuple[int, int, int, int]:
    """Parse `x,y,w,h` in pixels, or fractions of the image when every value <= 1."""
    parts = [float(p) for p in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("crop must be x,y,w,h")
    if all(0 <= p <= 1 for p in parts) and any(p != int(p) for p in parts):
        x, y, w, h = parts[0] * width, parts[1] * height, parts[2] * width, parts[3] * height
    else:
        x, y, w, h = parts
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(width, int(x + w)), min(height, int(y + h))
    if x1 <= x0 or y1 <= y0:
        sys.exit(f"shot.py: crop {value} lies outside the {width}x{height} image")
    return x0, y0, x1 - x0, y1 - y0


def draw_grid(img: Image.Image, step_src: int, scale: float, crop_x: int, crop_y: int) -> None:
    """Grid lines every `step_src` source pixels, labelled in source coordinates."""
    draw = ImageDraw.Draw(img)
    color = (255, 0, 160)
    first_x = (crop_x // step_src + 1) * step_src
    first_y = (crop_y // step_src + 1) * step_src
    for sx in range(first_x, crop_x + int(img.width / scale) + 1, step_src):
        ox = (sx - crop_x) * scale
        draw.line([(ox, 0), (ox, img.height)], fill=color, width=1)
        draw.text((ox + 2, 2), str(sx), fill=color)
    for sy in range(first_y, crop_y + int(img.height / scale) + 1, step_src):
        oy = (sy - crop_y) * scale
        draw.line([(0, oy), (img.width, oy)], fill=color, width=1)
        draw.text((2, oy + 2), str(sy), fill=color)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="default: <input stem>.small.<ext> beside the input")
    ap.add_argument("--crop", help="x,y,w,h in source pixels, or fractions (0.5,0,0.5,0.3)")
    ap.add_argument("--max-side", type=int, default=1024, help="longest output side in px (default 1024; 0 = no limit)")
    ap.add_argument("--gray", action="store_true", help="convert to grayscale (smaller file, same token cost)")
    ap.add_argument("--grid", type=int, metavar="PX", help="overlay a grid every PX source pixels, labelled in source coords")
    ap.add_argument("--format", choices=["jpeg", "png", "webp"], default="jpeg")
    ap.add_argument("--quality", type=int, default=70)
    ap.add_argument("--info", action="store_true", help="only print the input's size and estimated token cost")
    args = ap.parse_args()

    img = Image.open(args.input)
    img = ImageOps.exif_transpose(img)
    src_w, src_h = img.size

    if args.info:
        print(f"{args.input} size={src_w}x{src_h} claude_tokens~{estimate_tokens(src_w, src_h)}")
        return

    cx, cy, cw, ch = parse_box(args.crop, src_w, src_h) if args.crop else (0, 0, src_w, src_h)
    img = img.crop((cx, cy, cx + cw, cy + ch))

    scale = 1.0
    if args.max_side and max(cw, ch) > args.max_side:
        scale = args.max_side / max(cw, ch)
        img = img.resize((max(1, round(cw * scale)), max(1, round(ch * scale))), Image.LANCZOS)

    img = img.convert("L") if args.gray else img.convert("RGB")
    if args.grid:
        img = img.convert("RGB")  # keep the grid colored even on a grayscale image
        draw_grid(img, args.grid, scale, cx, cy)

    ext = {"jpeg": "jpg", "png": "png", "webp": "webp"}[args.format]
    out = args.output or args.input.with_name(f"{args.input.stem}.small.{ext}")
    if out.resolve() == args.input.resolve():
        sys.exit("shot.py: refusing to overwrite the input image")
    save_kwargs = {"optimize": True}
    if args.format in ("jpeg", "webp"):
        save_kwargs["quality"] = args.quality
    img.save(out, format=args.format.upper(), **save_kwargs)

    ow, oh = img.size
    print(
        f"out={out} size={ow}x{oh} from={src_w}x{src_h} crop={cx},{cy},{cw},{ch} "
        f"scale={scale:.4f} bytes={out.stat().st_size} claude_tokens~{estimate_tokens(ow, oh)} "
        f"(src_x = {cx} + out_x/{scale:.4f}, src_y = {cy} + out_y/{scale:.4f})"
    )


def estimate_tokens(w: int, h: int) -> int:
    """Rough Claude vision cost: the API caps the long side near 1568 px, then ~w*h/750."""
    long_side = max(w, h)
    if long_side > 1568:
        f = 1568 / long_side
        w, h = int(w * f), int(h * f)
    return round(w * h / 750)


if __name__ == "__main__":
    main()
