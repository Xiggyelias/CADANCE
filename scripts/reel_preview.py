#!/usr/bin/env python3
"""Lay a rendered Reel out as a filmstrip, so you can judge it without playing it.

    python scripts/reel_preview.py [path/to/reel.mp4]

Samples frames across the video and tiles them with timestamps. The last tile
is deliberately near the very end: a Reel built here fades back to its opening
frame, and the filmstrip is where you can actually check that the loop closes.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

from PIL import Image, ImageDraw  # noqa: E402

from cadence.config import settings  # noqa: E402
from cadence.content.brand import load_font  # noqa: E402
from cadence.content.render_video import probe  # noqa: E402

THUMB_W = 190
GAP = 12
HEADER = 64
LABEL_H = 26


def grab(video: pathlib.Path, at: float, out: pathlib.Path) -> bool:
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
        "-q:v", "3", str(out),
    ]
    return subprocess.run(cmd, capture_output=True).returncode == 0 and out.exists()


def filmstrip(video: pathlib.Path, shots: int = 8) -> Image.Image:
    info = probe(str(video))
    duration = info.get("duration_s") or 0.0
    if duration <= 0:
        raise SystemExit(f"  Could not read a duration from {video.name}")

    # Sample evenly, but pin the last sample just inside the end so the loop
    # frame is visible rather than a black tail.
    times = [duration * i / (shots - 1) for i in range(shots)]
    times[0] = 0.05
    times[-1] = max(0.0, duration - 0.12)

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cadence-strip-"))
    frames: list[tuple[float, Image.Image]] = []
    for i, t in enumerate(times):
        f = tmp / f"f{i:02d}.jpg"
        if grab(video, t, f):
            frames.append((t, Image.open(f).convert("RGB")))

    if not frames:
        raise SystemExit("  ffmpeg produced no frames")

    thumb_h = int(THUMB_W * 1920 / 1080)
    cols = len(frames)
    width = GAP + cols * (THUMB_W + GAP)
    height = HEADER + thumb_h + LABEL_H + GAP * 2

    sheet = Image.new("RGB", (width, height), (10, 11, 13))
    draw = ImageDraw.Draw(sheet)
    draw.text((GAP, 14), f"REEL  ·  {duration:.1f}s  ·  {info.get('size_mb', 0)} MB"
              f"  ·  1080×1920", font=load_font(19, "bold"), fill=(231, 233, 236))
    draw.text((GAP, 40), "Sampled across the video. The last frame should match the "
              "first — that is the loop closing.",
              font=load_font(13, "regular"), fill=(123, 130, 140))

    tfont = load_font(13, "semibold")
    for i, (t, im) in enumerate(frames):
        x = GAP + i * (THUMB_W + GAP)
        thumb = im.resize((THUMB_W, thumb_h), Image.LANCZOS)
        sheet.paste(thumb, (x, HEADER))
        thumb.close()
        im.close()
        label = f"{t:.1f}s"
        if i == 0:
            label += "  start"
        elif i == len(frames) - 1:
            label += "  loop"
        draw.text((x, HEADER + thumb_h + 6), label, font=tfont, fill=(139, 145, 155))

    for f in tmp.glob("*"):
        f.unlink(missing_ok=True)
    tmp.rmdir()
    return sheet


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video", nargs="?", default="")
    ap.add_argument("--out", default=str(ROOT / "data" / "previews" / "reel_strip.jpg"))
    ap.add_argument("--shots", type=int, default=8)
    args = ap.parse_args()

    if args.video:
        video = pathlib.Path(args.video)
    else:
        reels = sorted(settings().media_path.glob("reel_*.mp4"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        if not reels:
            raise SystemExit("  No rendered reels in data/media — run a dry run first.")
        video = reels[0]

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet = filmstrip(video, shots=args.shots)
    sheet.save(out, "JPEG", quality=88, optimize=True)
    sheet.close()
    print(f"\n  source: {video.name}\n  strip : {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
