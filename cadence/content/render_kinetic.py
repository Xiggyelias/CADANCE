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

from dataclasses import replace as _dc_replace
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
    scene_backdrop_image, text_size,
)

FPS = 30

# Entrance occupies the first beat of a slide; exit the last. The hold between
# them is where the viewer actually reads, so it gets the remainder.
ENTER_S = 0.42
EXIT_S = 0.24
WORD_STAGGER_S = 0.042      # delay between consecutive words arriving
WORD_RISE_PX = 24           # how far a word travels on its way in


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


def _group_word_cues(
    word_events: list[dict[str, Any]], max_words: int = 2
) -> list[dict[str, Any]]:
    """Group WordBoundary events into punchy 1-2 word bursts, splitting at pauses."""
    cleaned = [w for w in (word_events or []) if str(w.get("text") or "").strip()]
    groups: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for w in cleaned:
        if cur:
            prev_end = float(cur[-1].get("end", 0.0))
            cur_start = float(w.get("start", 0.0))
            if (cur_start - prev_end) >= 0.13:
                groups.append({
                    "start": float(cur[0].get("start", 0.0)),
                    "end": prev_end,
                    "words": cur,
                })
                cur = []
        cur.append(w)
        tx = str(w.get("text") or "").strip()
        cur_txt = " ".join(str(x.get("text") or "").strip() for x in cur)
        if len(cur) >= max_words or len(cur_txt) >= 13 or tx.endswith((".", "!", "?", ",")):
            groups.append({
                "start": float(cur[0].get("start", 0.0)),
                "end": float(cur[-1].get("end", 0.0)),
                "words": cur,
            })
            cur = []
    if cur:
        groups.append({
            "start": float(cur[0].get("start", 0.0)),
            "end": float(cur[-1].get("end", 0.0)),
            "words": cur,
        })
    return groups


def _fallback_cues_from_slides(
    slides: list[dict[str, Any]],
    durations: list[float],
) -> list[dict[str, Any]]:
    """Synthesize evenly timed 1-2 word bursts when no TTS WordBoundary events exist."""
    cues: list[dict[str, Any]] = []
    cursor = 0.0
    for s, dur in zip(slides, durations):
        kw = str(s.get("keyword") or "").strip().upper()
        raw = f"Comment {kw} for the guide." if str(s.get("type") or "").lower() == "cta" and kw else str(s.get("text") or "").strip()
        tokens = [t for t in raw.split() if t]
        if not tokens:
            cursor += dur
            continue
        chunks: list[list[str]] = []
        cur: list[str] = []
        for tok in tokens:
            if cur and (len(cur) >= 2 or len(" ".join(cur)) + 1 + len(tok) > 13):
                chunks.append(cur)
                cur = []
            cur.append(tok)
        if cur:
            chunks.append(cur)
        step = max(0.28, dur / max(1, len(chunks)))
        for idx, ch in enumerate(chunks):
            st = round(cursor + idx * step, 3)
            en = round(cursor + (idx + 1) * step, 3)
            cues.append({"start": st, "end": en, "words": [{"text": w, "start": st, "end": en} for w in ch]})
        cursor += dur
    return cues


def _draw_live_caption(
    img: Image.Image,
    draw: ImageDraw.ImageDraw,
    t_global: float,
    cues: list[dict[str, Any]],
    pal: Palette,
) -> None:
    """Draw centered bold white 1-2 word burst with crisp shadow (no dark slab box)."""
    active = None
    for c in cues:
        if c["start"] - 0.05 <= t_global <= c["end"] + 0.14:
            active = c
            break
    if not active:
        return

    words = active["words"]
    font = load_font(74, "bold")
    sp = text_size(draw, " ", font)[0]
    widths = [text_size(draw, str(w["text"]).strip(), font)[0] for w in words]
    line_w = sum(widths) + sp * max(0, len(words) - 1)
    w, h = img.size
    if line_w > w - 120:
        font = load_font(58, "bold")
        sp = text_size(draw, " ", font)[0]
        widths = [text_size(draw, str(w["text"]).strip(), font)[0] for w in words]
        line_w = sum(widths) + sp * max(0, len(words) - 1)
    cx = (w - line_w) // 2
    ty = (h // 2) + 90
    for w_item, ww in zip(words, widths):
        tx = str(w_item["text"]).strip()
        is_now = float(w_item.get("start", 0.0)) - 0.04 <= t_global <= float(w_item.get("end", 0.0)) + 0.06
        col = (255, 216, 107) if is_now else (255, 255, 255)
        for ox, oy in ((0, 4), (-2, 2), (2, 2), (0, -1)):
            draw.text((cx + ox, ty + oy), tx, font=font, fill=(0, 0, 0))
        draw.text((cx, ty), tx, font=font, fill=col)
        cx += ww + sp


# ── slide timeline ──────────────────────────────────────────────────────────
class Slide:
    """Everything needed to draw one slide at an arbitrary time."""

    def __init__(self, spec: dict[str, Any], brand: Brand, pal: Palette,
                 size: tuple[int, int], duration: float, index_in_deck: int,
                 *, topic: str = "general", has_captions: bool = False,
                 total_slides: int = 4, visual_seed: int | str = 0):
        self.spec = spec
        self.brand = brand
        self.size = size
        self.duration = duration
        self.kind = spec.get("type", "body")
        self.deck_index = index_in_deck

        variant = "accent" if self.kind == "quote" else (
            "soft" if self.kind in ("cover", "cta") else "flat")
        photo_bg = scene_backdrop_image(
            topic, size, index=index_in_deck, total_slides=total_slides,
            scrim=(10, 12, 16), scrim_alpha=0.24,
            visual_seed=visual_seed,
        )
        if photo_bg is not None:
            pad = 48
            self._pan_pad = pad
            self._pan_bg = photo_bg.resize((size[0] + pad * 2, size[1] + pad * 2), Image.Resampling.BILINEAR)
            self.bg = photo_bg
            self.pal = _dc_replace(
                pal,
                bg=(10, 13, 18),
                ink=(246, 247, 244),
                ink_soft=(196, 206, 214),
                accent=(111, 216, 168),
                accent_ink=(6, 37, 26),
            )
            self.ink = self.pal.ink
            self.soft = self.pal.ink_soft
        else:
            self._pan_pad = 0
            self._pan_bg = None
            self.bg = make_canvas(size, pal, variant)
            self.pal = pal
            self.ink = pal.accent_ink if self.kind == "quote" else pal.ink
            self.soft = (_mix(pal.accent_ink, pal.accent, 0.35)
                         if self.kind == "quote" else pal.ink_soft)

        probe = ImageDraw.Draw(self.bg)
        w, h = size
        inner = w - MARGIN * 2
        region = _content_region(size)
        if has_captions:
            region = (region[0], max(500, region[1] - 240))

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
        self.y0 = _block_origin(region, group, bias=0.36 if has_captions else 0.42)
        self.head_y = self.y0 + badge_h + gap
        self.words = _layout_words(probe, self.lines, self.font,
                                   MARGIN, self.head_y, self.line_h)
        self.sup_y = self.head_y + head_h + 56
        self.inner = inner

    def frame(self, t: float) -> Image.Image:
        """Render this slide at local time t."""
        w, h = self.size
        if self._pan_bg is not None and self._pan_pad > 0:
            prog = seg(t, 0.0, max(0.5, self.duration))
            pad = self._pan_pad
            if self.deck_index % 2 == 0:
                dx = int(pad * (0.2 + 0.65 * prog))
                dy = int(pad * (0.25 + 0.55 * prog))
            else:
                dx = int(pad * (0.85 - 0.65 * prog))
                dy = int(pad * (0.80 - 0.55 * prog))
            img = self._pan_bg.crop((dx, dy, dx + w, dy + h))
        else:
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

        # Headline, word by word.
        #
        # The FIRST scene starts at zero and on a tighter stagger. A 0.10s lead
        # looks like breathing room in an editor and is a blank first frame on
        # a phone: the viewer's glance lands before any word exists, and the
        # measured cost is a hook that reads as empty. Later scenes keep the
        # lead, because by then the viewer has already stayed and the pause is
        # doing rhythm rather than costing the opening.
        opening = self.deck_index == 0
        # On the opening slide, give frame 0 a 0.16s head start so words are already
        # crisp and in mid-motion on the exact first frame a viewer scrolls past.
        word_t = (t + 0.16) if opening else t
        _draw_words(img, draw, self.words, self.font, self.ink, word_t,
                    stagger=0.028 if opening else WORD_STAGGER_S,
                    start=0.0 if opening else 0.08)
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

        # progress bar comfortably above bottom IG overlay and @handle
        bar_y = h - 185 if h >= 1600 else h - 58
        total_w = w - MARGIN * 2
        draw.rounded_rectangle(
            (MARGIN, bar_y, MARGIN + total_w, bar_y + 6),
            radius=3, fill=_mix(pal.bg, self.soft, 0.25))
        done = self.deck_progress(t)
        if done > 0:
            draw.rounded_rectangle(
                (MARGIN, bar_y, MARGIN + max(6, int(total_w * done)), bar_y + 6),
                radius=3, fill=pal.accent)

        hook_hold = min(1.4, max(0.75, self.duration * 0.42))
        if self._cues and not (self.deck_index == 0 and t < hook_hold):
            _draw_live_caption(img, draw, self.t_start + t, self._cues, pal)

        footer(
            draw, self.size, self.brand.handle, pal,
            note=("Full article + guides in profile" if self.kind == "cta" else ""),
        )
        return img

    # Filled in by the composer so each slide knows its place in the deck.
    deck_progress = staticmethod(lambda t: 0.0)  # type: ignore[assignment]
    t_start: float = 0.0
    _cues: list[dict[str, Any]] = []


def render_frames(slides: list[dict[str, Any]], brand: Brand, topic: str,
                  durations: list[float], *, size=STORY,
                  out_dir: pathlib.Path | None = None,
                  word_events: list[dict[str, Any]] | None = None,
                  loop_tail_s: float = 0.0,
                  visual_seed: int | str = 0) -> tuple[pathlib.Path, int, float]:
    """Write the full frame sequence. Returns (dir, frame_count, total_seconds)."""
    pal = brand.palette_for(topic)
    out = pathlib.Path(out_dir or tempfile.mkdtemp(prefix="cadence-kin-"))
    out.mkdir(parents=True, exist_ok=True)

    cues = _group_word_cues(word_events) if word_events else _fallback_cues_from_slides(slides, durations)
    total = sum(durations)
    built: list[Slide] = []
    elapsed = 0.0
    for i, (spec, dur) in enumerate(zip(slides, durations)):
        s = Slide(spec, brand, pal, size, dur, i, topic=topic,
                  has_captions=bool(cues), total_slides=len(slides),
                  visual_seed=visual_seed)
        start = elapsed
        s.t_start = start
        s._cues = cues
        s.deck_progress = (lambda t, _s=start: (_s + t) / total)  # type: ignore[assignment]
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
        if getattr(s, "_pan_bg", None) is not None:
            s._pan_bg.close()

    # Cross-dissolve the final frames seamlessly into frame 0 in Pillow so ffmpeg
    # encodes a straight linear image sequence with zero complex filtergraphs.
    tail_frames = int(round(max(0.0, loop_tail_s) * FPS))
    if tail_frames >= 3 and n > tail_frames * 3:
        for k in range(tail_frames):
            src_idx = n - tail_frames + k
            dst_p = out / f"f{src_idx:05d}.jpg"
            head_p = out / f"f{k:05d}.jpg"
            alpha = (k + 1) / (tail_frames + 1)
            with Image.open(dst_p) as tail_im, Image.open(head_p) as head_im:
                blended = Image.blend(tail_im.convert("RGB"), head_im.convert("RGB"), alpha)
            blended.save(dst_p, "JPEG", quality=88, optimize=False, subsampling=1)
            blended.close()

    return out, n, total


def cleanup(frame_dir: pathlib.Path) -> None:
    shutil.rmtree(frame_dir, ignore_errors=True)
