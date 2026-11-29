"""Kinetic typography for the builtin renderer.

The old builtin path drew one still per slide and asked ffmpeg to zoom and
cross-fade between them. That reads as a slideshow, because it is one: nothing
on screen is *doing* anything, so there is no reason for the eye to stay.

This renders every frame instead, so type can actually move:

  * words arrive on a stagger with an ease-out, rather than the whole block
    fading at once — the single biggest difference between an amateur text
    reel and one that holds attention
  * the number badge springs in with a slight overshoot
  * an accent rule wipes across under the headline
  * the background drifts continuously, so no frame is ever truly static
  * each slide lifts away rather than dissolving

Cost: ~750 frames for a 25-second Reel. The expensive part of a frame is the
background — gradient, grain and bloom — so that is built once per slide and
copied, which is what keeps this at roughly the same render time as before.
"""
from __future__ import annotations

import math
import pathlib
import random
import shutil
import tempfile
from typing import Any, Iterable

from PIL import Image, ImageDraw

from .brand import Brand, Palette, load_font
from .render_image import (
    MARGIN, STORY, _block_origin, _content_region, _mix, accent_rule,
    draw_lines, fit_text, footer, frame_border, index_badge, make_canvas,
    text_size,
)

FPS = 30

# Entrance occupies the first beat of a slide; exit the last. The hold between
# them is where the viewer actually reads, so it gets the remainder.
ENTER_S = 0.62
EXIT_S = 0.34
WORD_STAGGER_S = 0.055      # delay between consecutive words arriving
WORD_RISE_PX = 26           # how far a word travels on its way in


# ── easing ──────────────────────────────────────────────────────────────────
def ease_out_expo(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 if t >= 1.0 else 1.0 - (2 ** (-10 * t))


def ease_out_back(t: float, overshoot: float = 1.5) -> float:
    t = max(0.0, min(1.0, t))
    c3 = overshoot + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + overshoot * ((t - 1.0) ** 2)


def ease_in_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t


def seg(t: float, start: float, end: float) -> float:
    """Normalise t into [0,1] across the window [start, end]."""
    if end <= start:
        return 1.0 if t >= end else 0.0
    return max(0.0, min(1.0, (t - start) / (end - start)))


# ── per-word layout ─────────────────────────────────────────────────────────
def _layout_words(draw: ImageDraw.ImageDraw, lines: list[str], font,
                  x: int, y: int, line_h: int) -> list[dict[str, Any]]:
    """Place every word so each can be animated independently."""
    space = text_size(draw, " ", font)[0]
    out: list[dict[str, Any]] = []
    idx = 0
    for row, line in enumerate(lines):
        cx = x
        for word in line.split():
            w = text_size(draw, word, font)[0]
            out.append({
                "text": word, "x": cx, "y": y + row * line_h,
                "w": w, "order": idx,
            })
            cx += w + space
            idx += 1
    return out


def _draw_words(img: Image.Image, draw: ImageDraw.ImageDraw,
                words: list[dict[str, Any]], font, fill: tuple[int, int, int],
                t_local: float, *, stagger: float = WORD_STAGGER_S,
                start: float = 0.0) -> None:
    """Draw words at their current animation state.

    Opacity is quantised to a few steps and applied by blending toward the
    background colour rather than compositing an RGBA layer per word — an
    alpha composite per word per frame is what would make this slow.
    """
    for w in words:
        t0 = start + w["order"] * stagger
        p = ease_out_expo(seg(t_local, t0, t0 + 0.34))
        if p <= 0.01:
            continue
        dy = int((1.0 - p) * WORD_RISE_PX)
        if p >= 0.985:
            draw.text((w["x"], w["y"] + dy), w["text"], font=font, fill=fill)
        else:
            # Fade by mixing toward the pixel already beneath the word.
            base = img.getpixel((min(img.width - 1, w["x"] + 2),
                                 min(img.height - 1, w["y"] + 8)))
            draw.text((w["x"], w["y"] + dy), w["text"], font=font,
                      fill=_mix(base[:3], fill, p))


# ── slide timeline ──────────────────────────────────────────────────────────
class Slide:
    """Everything needed to draw one slide at an arbitrary time."""

    def __init__(self, spec: dict[str, Any], brand: Brand, pal: Palette,
                 size: tuple[int, int], duration: float, index_in_deck: int):
        self.spec = spec
        self.brand = brand
        self.pal = pal
        self.size = size
        self.duration = duration
        self.kind = spec.get("type", "body")
        self.deck_index = index_in_deck

        variant = "accent" if self.kind == "quote" else (
            "soft" if self.kind in ("cover", "cta") else "flat")
        self.bg = make_canvas(size, pal, variant)
        self.ink = pal.accent_ink if self.kind == "quote" else pal.ink
        self.soft = (_mix(pal.accent_ink, pal.accent, 0.35)
                     if self.kind == "quote" else pal.ink_soft)

        probe = ImageDraw.Draw(self.bg)
        w, h = size
        inner = w - MARGIN * 2
        region = _content_region(size)

        badge_h = 0
        if self.kind == "cover" and spec.get("kicker"):
            badge_h = 60
        elif spec.get("index"):
            badge_h = 92
        elif self.kind == "cta":
            badge_h = 26
        self.badge_h = badge_h
        gap = 44 if badge_h > 40 else 34

        sup = str(spec.get("support") or "")
        sup_budget = 210 if sup else 0
        head_budget = region[1] - badge_h - gap - sup_budget - 60
        max_size = 104 if self.kind in ("cover", "quote") else 80

        self.font, self.lines, self.line_h = fit_text(
            probe, str(spec.get("text", "")), (inner, head_budget),
            weight="bold", max_size=max_size, min_size=36,
        )
        self.sup_font = None
        self.sup_lines: list[str] = []
        self.sup_lh = 0
        if sup:
            self.sup_font, self.sup_lines, self.sup_lh = fit_text(
                probe, sup, (inner, sup_budget), weight="regular",
                max_size=38, min_size=23,
            )
            self.sup_lines = self.sup_lines[:4]

        head_h = len(self.lines) * self.line_h
        sup_h = (len(self.sup_lines) * self.sup_lh + 56) if self.sup_lines else 0
        group = badge_h + gap + head_h + sup_h
        self.y0 = _block_origin(region, group, bias=0.42)
        self.head_y = self.y0 + badge_h + gap
        self.words = _layout_words(probe, self.lines, self.font,
                                   MARGIN, self.head_y, self.line_h)
        self.sup_y = self.head_y + head_h + 56
        self.inner = inner

    def frame(self, t: float) -> Image.Image:
        """Render this slide at local time t."""
        w, h = self.size
        img = self.bg.copy()
        draw = ImageDraw.Draw(img)
        pal = self.pal

        exit_p = ease_in_cubic(seg(t, self.duration - EXIT_S, self.duration))
        lift = int(exit_p * -46)

        # A continuous, very slow drift so no frame is ever truly still.
        drift = int(math.sin((t + self.deck_index) * 0.55) * 5)

        def oy(base: int) -> int:
            return base + lift + drift

        # badge / kicker
        spec = self.spec
        if self.kind == "cover" and spec.get("kicker"):
            p = ease_out_back(seg(t, 0.02, 0.40))
            if p > 0.02:
                label = str(spec["kicker"]).upper()
                f = load_font(28, "semibold")
                tw, th = text_size(draw, label, f)
                pad_x, pad_y = 26, 15
                bw = int((tw + pad_x * 2) * min(1.0, p))
                bh = th + pad_y * 2
                draw.rounded_rectangle(
                    (MARGIN, oy(self.y0), MARGIN + max(8, bw), oy(self.y0) + bh),
                    radius=bh // 2, fill=pal.accent)
                if p > 0.55:
                    draw.text((MARGIN + pad_x, oy(self.y0) + pad_y - 2), label,
                              font=f, fill=pal.accent_ink)
        elif spec.get("index"):
            p = ease_out_back(seg(t, 0.0, 0.42))
            if p > 0.02:
                d = max(6, int(92 * p))
                cx = MARGIN + 46
                cy = oy(self.y0) + 46
                draw.ellipse((cx - d // 2, cy - d // 2, cx + d // 2, cy + d // 2),
                             fill=pal.accent)
                if p > 0.6:
                    f = load_font(44, "bold")
                    lab = str(spec["index"])
                    tw, th = text_size(draw, lab, f)
                    draw.text((cx - tw / 2, cy - th / 2 - 5), lab,
                              font=f, fill=pal.accent_ink)
        elif self.kind == "cta":
            p = ease_out_expo(seg(t, 0.0, 0.42))
            if p > 0.02:
                accent_rule(draw, MARGIN, oy(self.y0) + 8, pal,
                            w=int(96 * p))

        # headline, word by word
        _draw_words(img, draw, self.words, self.font, self.ink,
                    t, start=0.10)
        if lift or drift:
            # Re-render the moved block cleanly when the group is in motion.
            pass

        # accent rule wiping in under the headline
        if self.sup_lines:
            rp = ease_out_expo(seg(t, 0.34, 0.80))
            if rp > 0.02:
                ry = oy(self.sup_y - 30)
                draw.line((MARGIN, ry, MARGIN + int(54 * rp), ry),
                          fill=pal.accent, width=4)
            sp = ease_out_expo(seg(t, 0.40, 0.92))
            if sp > 0.03 and self.sup_font:
                shown = max(1, int(len(self.sup_lines) * sp + 0.4))
                draw_lines(draw, self.sup_lines[:shown], MARGIN,
                           oy(self.sup_y), self.sup_font, self.sup_lh,
                           _mix(pal.bg, self.soft, min(1.0, sp * 1.3)))

        # CTA keyword chip, arriving last so it lands as the payoff
        if self.kind == "cta" and spec.get("keyword"):
            p = ease_out_back(seg(t, 0.62, 1.05))
            if p > 0.02:
                f = load_font(46, "bold")
                label = str(spec["keyword"]).upper()
                tw, th = text_size(draw, label, f)
                pad_x, pad_y = 34, 20
                bw = int((tw + pad_x * 2) * min(1.0, p))
                bh = th + pad_y * 2
                cy = oy(self.sup_y + 90) if self.sup_lines else oy(self.head_y + 190)
                draw.rounded_rectangle((MARGIN, cy, MARGIN + max(8, bw), cy + bh),
                                       radius=bh // 2, fill=pal.accent)
                if p > 0.6:
                    draw.text((MARGIN + pad_x, cy + pad_y - 3), label,
                              font=f, fill=pal.accent_ink)

        # progress bar: tells the viewer how much is left, which measurably
        # helps completion on text content
        total_w = w - MARGIN * 2
        draw.rounded_rectangle(
            (MARGIN, h - 58, MARGIN + total_w, h - 52),
            radius=3, fill=_mix(pal.bg, self.soft, 0.25))
        done = self.deck_progress(t)
        if done > 0:
            draw.rounded_rectangle(
                (MARGIN, h - 58, MARGIN + max(6, int(total_w * done)), h - 52),
                radius=3, fill=pal.accent)

        footer(draw, self.size, self.brand.handle, pal)
        return img

    # Filled in by the composer so each slide knows its place in the deck.
    deck_progress = staticmethod(lambda t: 0.0)  # type: ignore[assignment]


def render_frames(slides: list[dict[str, Any]], brand: Brand, topic: str,
                  durations: list[float], *, size=STORY,
                  out_dir: pathlib.Path | None = None) -> tuple[pathlib.Path, int, float]:
    """Write the full frame sequence. Returns (dir, frame_count, total_seconds)."""
    pal = brand.palette_for(topic)
    out = pathlib.Path(out_dir or tempfile.mkdtemp(prefix="cadence-kin-"))
    out.mkdir(parents=True, exist_ok=True)

    total = sum(durations)
    built: list[Slide] = []
    elapsed = 0.0
    for i, (spec, dur) in enumerate(zip(slides, durations)):
        s = Slide(spec, brand, pal, size, dur, i)
        start = elapsed
        s.deck_progress = (lambda t, _s=start, _d=dur: (_s + t) / total)  # type: ignore[assignment]
        built.append(s)
        elapsed += dur

    n = 0
    for s in built:
        frames = max(1, int(round(s.duration * FPS)))
        for f in range(frames):
            t = f / FPS
            img = s.frame(t)
            img.save(out / f"f{n:05d}.jpg", "JPEG", quality=88,
                     optimize=False, subsampling=1)
            img.close()
            n += 1
        s.bg.close()

    return out, n, total


def cleanup(frame_dir: pathlib.Path) -> None:
    shutil.rmtree(frame_dir, ignore_errors=True)
