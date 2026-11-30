#!/usr/bin/env python3
"""Derive extra b-roll cuts so a Reel never shows the same photo twice.

    python scripts/build_scene_variants.py

Only `nutrition` shipped with five distinct scenes. Every other topic had two,
and the selector padded them out as `(tension, tension, tension, calm, calm)` —
so a 32-second skincare Reel held one bathroom photo for sixteen seconds, then
one bright photo for the rest, and every skincare Reel looked identical to the
last.

Rather than wait for more photography, this derives three further cuts from
each pair the way an editor would cover a scene with one camera: a tighter
push, a colder graded beat for the "why it failed" turn, and a warm close.
Same subject, different shot — which is what stops a cut reading as a repeat.

Output goes to `assets/scenes/derived/` and is safe to re-run; it overwrites.
"""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

from PIL import Image, ImageEnhance, ImageFilter  # noqa: E402

from cadence.config import settings  # noqa: E402
from cadence.content.anim_worlds import SCENE_PHOTOS  # noqa: E402

TARGET = (1080, 1920)


def _cover(img: Image.Image, zoom: float = 1.0,
           anchor: tuple[float, float] = (0.5, 0.5)) -> Image.Image:
    """Fill the 9:16 frame, optionally pushed in and re-centred."""
    tw, th = TARGET
    scale = max(tw / img.width, th / img.height) * zoom
    w, h = int(img.width * scale + 0.5), int(img.height * scale + 0.5)
    big = img.resize((w, h), Image.LANCZOS)
    ax, ay = anchor
    left = max(0, min(w - tw, int((w - tw) * ax)))
    top = max(0, min(h - th, int((h - th) * ay)))
    out = big.crop((left, top, left + tw, top + th))
    big.close()
    return out


def _grade(img: Image.Image, *, warmth: float = 0.0, contrast: float = 1.0,
           saturation: float = 1.0, brightness: float = 1.0,
           blur: float = 0.0) -> Image.Image:
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    if saturation != 1.0:
        img = ImageEnhance.Color(img).enhance(saturation)
    if contrast != 1.0:
        img = ImageEnhance.Contrast(img).enhance(contrast)
    if brightness != 1.0:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if warmth:
        r, g, b = img.split()
        r = ImageEnhance.Brightness(r).enhance(1.0 + warmth)
        b = ImageEnhance.Brightness(b).enhance(1.0 - warmth)
        img = Image.merge("RGB", (r, g, b))
    return img


# (suffix, source, zoom, anchor, grade) — the five beats of a story Reel.
CUTS = (
    # open: the wide establishing shot, as supplied
    ("open", "tension", 1.00, (0.5, 0.45), {}),
    # detail: push in hard, slight lift — a different shot of the same subject
    ("detail", "tension", 1.42, (0.42, 0.58),
     {"contrast": 1.08, "brightness": 1.04}),
    # turn: the "why it failed" beat — colder, darker, a touch soft
    ("turn", "tension", 1.18, (0.58, 0.40),
     {"warmth": -0.07, "saturation": 0.82, "brightness": 0.88, "blur": 0.6}),
    # shift: the resolution arrives — warm, tighter
    ("shift", "calm", 1.30, (0.5, 0.52),
     {"warmth": 0.06, "saturation": 1.08, "brightness": 1.05}),
    # close: settle back wide for the CTA
    ("close", "calm", 1.04, (0.5, 0.48), {"warmth": 0.03, "contrast": 1.03}),
)


def build(force: bool = True) -> dict[str, tuple[str, ...]]:
    scenes = settings().assets_path / "scenes"
    out_dir = scenes / "derived"
    out_dir.mkdir(parents=True, exist_ok=True)

    built: dict[str, tuple[str, ...]] = {}
    for topic, (tension, calm) in SCENE_PHOTOS.items():
        sources = {"tension": scenes / tension, "calm": scenes / calm}
        if not all(p.exists() for p in sources.values()):
            print(f"  {topic:<12} SKIP — missing source photo")
            continue

        names: list[str] = []
        for suffix, which, zoom, anchor, grade in CUTS:
            name = f"{topic}_{suffix}.jpg"
            dest = out_dir / name
            if dest.exists() and not force:
                names.append(f"derived/{name}")
                continue
            with Image.open(sources[which]) as src:
                frame = _cover(src.convert("RGB"), zoom=zoom, anchor=anchor)
            frame = _grade(frame, **grade)
            frame.save(dest, "JPEG", quality=88, optimize=True, subsampling=1)
            frame.close()
            names.append(f"derived/{name}")

        built[topic] = tuple(names)
        print(f"  {topic:<12} {len(names)} distinct cuts")

    return built


def main() -> int:
    print("\n  Deriving b-roll cuts\n")
    built = build()
    print(f"\n  {len(built)} topic(s) now have 5 distinct cuts each.")
    print(f"  Written to {settings().assets_path / 'scenes' / 'derived'}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
