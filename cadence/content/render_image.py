"""Image rendering with Pillow: carousels, single posts, story frames.

Everything is drawn from primitives — no stock photos, no external assets, no
model inference. That is a deliberate trade: generated imagery would look
better in isolation but needs a GPU or an API bill, and typographic slides
actually outperform decorated ones for saveable "how-to" content, which is the
format this blog's material suits.

Memory discipline:
  * one canvas open at a time, explicitly closed
  * RGB not RGBA (25% less resident per canvas)
  * noise via Image.effect_noise (C-level) rather than per-pixel Python
  * a 1080×1350 RGB canvas is ~4.4 MB; peak render footprint stays under 20 MB
"""
from __future__ import annotations

from dataclasses import replace as _dc_replace
import math
import pathlib
import random
import textwrap
import time
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import settings
from .brand import Brand, Palette, load_font

FEED = (1080, 1350)       # 4:5 — the tallest the feed allows, so most screen
STORY = (1080, 1920)      # 9:16
SQUARE = (1080, 1080)

MARGIN = 92


# ── text metrics ────────────────────────────────────────────────────────────
def text_size(draw: ImageDraw.ImageDraw, text: str, font) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def wrap_to_width(draw: ImageDraw.ImageDraw, text: str, font, max_w: int) -> list[str]:
    """Greedy wrap by measured width — textwrap's character counting is wrong
    for proportional faces and produces ragged slides."""
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for word in words[1:]:
        trial = f"{cur} {word}"
        if text_size(draw, trial, font)[0] <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def fit_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: tuple[int, int],
    *,
    weight: str = "bold",
    max_size: int = 112,
    min_size: int = 30,
    line_spacing: float = 1.18,
) -> tuple[Any, list[str], int]:
    """Binary-search the largest font size whose wrapped text fits `box`.

    Returns (font, lines, line_height).
    """
    max_w, max_h = box
    lo, hi = min_size, max_size

    # The fallback, used when nothing fits even at the smallest size, must
    # still be wrapped and still fit the box. Returning the raw string as a
    # single line sent it straight off the edge of the canvas — which is what
    # a slide "cut off mid-sentence" actually is. Clipping to whole lines
    # loses words, but it loses them at a word boundary inside the frame
    # rather than painting a sentence into the margin.
    floor_font = load_font(min_size, weight)
    floor_lh = int(min_size * line_spacing)
    floor_lines = wrap_to_width(draw, text, floor_font, max_w) or [text]
    keep = max(1, int(max_h // max(1, floor_lh)))
    best = (floor_font, floor_lines[:keep], floor_lh)
    while lo <= hi:
        mid = (lo + hi) // 2
        font = load_font(mid, weight)
        lines = wrap_to_width(draw, text, font, max_w)
        lh = int(mid * line_spacing)
        if len(lines) * lh <= max_h and all(
            text_size(draw, l, font)[0] <= max_w for l in lines
        ):
            best = (font, lines, lh)
            lo = mid + 2
        else:
            hi = mid - 2
    return best


def draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: Sequence[str],
    x: int,
    y: int,
    font,
    line_h: int,
    fill: tuple[int, int, int],
    align: str = "left",
    max_w: int = 0,
) -> int:
    for line in lines:
        lx = x
        if align in ("center", "right") and max_w:
            w = text_size(draw, line, font)[0]
            lx = x + (max_w - w) // 2 if align == "center" else x + (max_w - w)
        draw.text((lx, y), line, font=font, fill=fill)
        y += line_h
    return y


# ── backgrounds ─────────────────────────────────────────────────────────────
def _vertical_gradient(size: tuple[int, int], top: tuple, bottom: tuple) -> Image.Image:
    """Build a 1×H strip and stretch it — O(H) instead of O(W·H)."""
    w, h = size
    strip = Image.new("RGB", (1, h))
    px = strip.load()
    for y in range(h):
        t = y / max(1, h - 1)
        # ease-in-out so the blend has no visible midpoint band
        t = t * t * (3 - 2 * t)
        px[0, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
    out = strip.resize(size, Image.BILINEAR)
    strip.close()
    return out


def _add_grain(img: Image.Image, strength: int = 9) -> Image.Image:
    """A whisper of noise. Flat digital gradients read as cheap; grain reads as
    print."""
    noise = Image.effect_noise(img.size, strength).convert("L")
    noise = noise.filter(ImageFilter.GaussianBlur(0.4))
    out = Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.045)
    noise.close()
    return out


def make_canvas(size: tuple[int, int], pal: Palette, variant: str = "soft") -> Image.Image:
    if variant == "flat":
        img = Image.new("RGB", size, pal.bg)
    elif variant == "accent":
        img = _vertical_gradient(size, pal.accent, _mix(pal.accent, pal.bg, 0.35))
    else:
        img = _vertical_gradient(size, pal.bg, pal.bg_alt)

    img = _add_grain(img)

    # One large, very soft radial bloom. Subtle depth without looking like a
    # 2010s web gradient.
    w, h = size
    bloom = Image.new("L", (w // 6, h // 6), 0)
    bd = ImageDraw.Draw(bloom)
    cx = random.randint(int(w * 0.15), int(w * 0.85)) // 6
    cy = random.randint(int(h * 0.08), int(h * 0.45)) // 6
    r = max(w, h) // 14
    bd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=70)
    bloom = bloom.resize(size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(90))
    glow = Image.new("RGB", size, _mix(pal.bg, (255, 255, 255), 0.7))
    img = Image.composite(glow, img, bloom)
    bloom.close()
    glow.close()
    return img


def _mix(a: tuple, b: tuple, t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


_SCENE_ARCS: dict[str, tuple[str, ...]] = {
    "energy":      ("energy_dark.jpg", "nutrition_slump.jpg", "wellbeing_table.jpg", "energy_sunrise.jpg"),
    "weight_loss": ("fatloss_burnout.jpg", "nutrition_prep_clean.jpg", "fatloss_shift.jpg"),
    "nutrition":   ("nutrition_hook_bowl.jpg", "nutrition_prep_clean.jpg", "nutrition_plate.jpg"),
    "skincare":    ("skincare_chaos.jpg", "wellbeing_overwhelm.jpg", "energy_sunrise.jpg", "skincare_calm.jpg"),
    "fitness":     ("fitness_heavy.jpg", "fatloss_burnout.jpg", "fatloss_shift.jpg", "fitness_home.jpg"),
    "wellbeing":   ("wellbeing_overwhelm.jpg", "energy_dark.jpg", "energy_sunrise.jpg", "wellbeing_table.jpg"),
}


# How much tighter than "just fills the frame" a scene photo is cropped.
# A stock photo shown whole reads as a stock photo: the eye recognises the
# composition — a styled flat-lay, a model mid-pose — and files it as an advert
# before the caption is read. Cropping past the composition leaves texture:
# skin, steam, the wet edge of something. Texture has no genre, so the thumb
# slows down before the brain has classified the post.
PHOTO_ZOOM = 1.24

# Recovered after cropping, not invented. Downscaling a large JPEG softens local
# contrast and desaturates slightly; the scrim then takes another bite. Without
# this the result is accurate to the file and lifeless on a phone, which is the
# look of every post that gets scrolled past.
PHOTO_COLOR = 1.16
PHOTO_CONTRAST = 1.09


# The bundled scene library ranges from a mean luminance of 32 to 164 — a
# fivefold spread, with nine of twenty-six photographs below 50. A frame that
# dark is not moody on a phone held outdoors, it is blank, and a feed whose
# exposure swings that far has no look of its own at all. Sampled reels bear it
# out: the good one opens at 128, the one nobody watches at 37.
#
# 78 is chosen to stay dark enough for white type to sit on the image without
# help, while clearing the floor where a phone screen in daylight shows nothing.
EXPOSURE_FLOOR = 78.0
# Hardest gamma lift allowed. Below this a night photograph goes chalky.
GAMMA_LIMIT = 0.40


def normalise_exposure(img: Image.Image, floor: float = EXPOSURE_FLOOR) -> Image.Image:
    """Lift an underexposed photograph to a readable floor. Never darkens.

    Gamma rather than a linear multiply, so the lift lands on the shadows that
    need it and leaves highlights where they are — multiplying a night kitchen
    by 2 blows the window out and still leaves the mug black.
    """
    try:
        from PIL import ImageStat
        mean = ImageStat.Stat(img.convert("L")).mean[0]
        if mean >= floor or mean <= 1.0:
            return img

        def lift(gamma: float) -> Image.Image:
            lut = [min(255, int(255.0 * ((i / 255.0) ** gamma) + 0.5)) for i in range(256)]
            return img.point(lut * len(img.getbands()))

        def brightness(im: Image.Image) -> float:
            return ImageStat.Stat(im.convert("L")).mean[0]

        # Solving gamma from the mean in closed form undershoots, and badly.
        # ((mean/255) ** g) * 255 predicts where a single pixel lands, not where
        # the mean of a spread-out histogram lands, so a photograph at 32 came
        # out at 72 against a floor of 78 and the opening frame stayed dark.
        # Bisect on the measured result instead: six passes over a 256-entry LUT
        # is nothing next to a render, and it actually hits the floor.
        lo, hi = GAMMA_LIMIT, 1.0
        best = None
        for _ in range(7):
            g = (lo + hi) / 2.0
            cand = lift(g)
            if brightness(cand) < floor:
                hi = g          # still too dark; a smaller gamma lifts harder
            else:
                lo = g
                best = cand     # keep the gentlest lift that clears the floor
        if best is None:
            # Even the hardest lift we allow falls short. Take it anyway: a
            # washed photograph reads on a phone, a black one does not.
            best = lift(GAMMA_LIMIT)
        return best
    except Exception:
        return img


def _frame_photo(rgb: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Crop a scene photo to `size`, tighter than a plain cover-fit, and revive it.

    Kept in one place because every surface — cover, body, Story, CTA — needs
    the same treatment to look like one account rather than four.
    """
    w, h = size
    sw, sh = rgb.size
    scale = max(w / max(1, sw), h / max(1, sh)) * max(1.0, PHOTO_ZOOM)
    nw, nh = max(w, int(sw * scale)), max(h, int(sh * scale))
    resized = rgb.resize((nw, nh), Image.BILINEAR)
    # Bias the crop above centre. Faces, hands and the business of a photo sit
    # in the upper middle; a true centre crop on a tight zoom tends to land on
    # a torso or a table edge.
    x0 = (nw - w) // 2
    y0 = int((nh - h) * 0.42)
    cropped = resized.crop((x0, y0, x0 + w, y0 + h))
    resized.close()
    cropped = normalise_exposure(cropped)
    try:
        from PIL import ImageEnhance
        cropped = ImageEnhance.Color(cropped).enhance(PHOTO_COLOR)
        cropped = ImageEnhance.Contrast(cropped).enhance(PHOTO_CONTRAST)
    except Exception:
        pass
    return cropped


def scene_backdrop_image(
    topic: str, size: tuple[int, int], index: int = 0, *,
    total_slides: int = 4, scrim: tuple[int, int, int] = (11, 14, 18), scrim_alpha: float = 0.58,
    visual_seed: int | str = 0, exclude: tuple[str, ...] = (),
) -> Image.Image | None:
    """Load an editorial scene photo progressing from tension to resolution across slides."""
    try:
        from .anim_worlds import SCENE_BROLL, SCENE_PHOTOS, _TOPIC_POOL, _visual_rotation_index

        pair = SCENE_PHOTOS.get(topic) or SCENE_PHOTOS["general"]
        arc = _SCENE_ARCS.get(topic)
        raw_pool = list(_TOPIC_POOL.get(topic) or SCENE_BROLL.get(topic) or []) or list(
            arc or (pair[0], "wellbeing_overwhelm.jpg", "energy_sunrise.jpg", pair[-1])
        )
        pool = list(dict.fromkeys(
            fn for fn in raw_pool
            if not str(fn).startswith("derived/")
            and (settings().assets_path / "scenes" / fn).exists()
        ))
        if exclude:
            filtered = [fn for fn in pool if fn not in set(exclude)]
            if filtered:
                pool = filtered
        if not pool and (settings().assets_path / "scenes" / pair[-1]).exists():
            pool = [pair[-1]]
        if not pool:
            return None
        close = pair[-1] if (settings().assets_path / "scenes" / pair[-1]).exists() and pair[-1] in pool else pool[-1]
        open_pool = [fname for fname in pool if fname != close] or pool
        offset = _visual_rotation_index(visual_seed, len(open_pool))
        if total_slides > 1 and index >= total_slides - 1:
            fname = close
        else:
            fname = open_pool[(offset + index) % len(open_pool)]
        photo_p = settings().assets_path / "scenes" / fname
        if not photo_p.exists():
            return None
        w, h = size
        with Image.open(photo_p) as src:
            rgb = src.convert("RGB")
        cropped = _frame_photo(rgb, (w, h))
        rgb.close()
        if scrim_alpha <= 0:
            return cropped
        veil = Image.new("RGB", (w, h), scrim)
        out = Image.blend(cropped, veil, max(0.08, min(0.85, scrim_alpha)))
        cropped.close()
        veil.close()
        return out
    except Exception:
        return None


def _apply_directional_scrim(
    cropped: Image.Image, *, top_alpha: float = 0.74, mid_alpha: float = 0.44, bot_alpha: float = 0.54,
    scrim: tuple[int, int, int] = (9, 12, 16),
) -> Image.Image:
    """Apply a smooth top-to-bottom dark vignette so Carousel typography pops cleanly."""
    w, h = cropped.size
    grad = Image.new("L", (1, h), 0)
    px = grad.load()
    for y in range(h):
        t = y / max(1, h - 1)
        if t < 0.45:
            a = top_alpha + (mid_alpha - top_alpha) * (t / 0.45)
        elif t < 0.75:
            a = mid_alpha * (1.0 - (t - 0.45) / 0.30 * 0.45)
        else:
            a = mid_alpha * 0.55 + (bot_alpha - mid_alpha * 0.55) * ((t - 0.75) / 0.25)
        px[0, y] = max(0, min(240, int(round(a * 255))))
    alpha_mask = grad.resize((w, h), Image.BILINEAR)
    grad.close()
    veil = Image.new("RGBA", (w, h), (*scrim, 255))
    veil.putalpha(alpha_mask)
    alpha_mask.close()
    out = Image.alpha_composite(cropped.convert("RGBA"), veil).convert("RGB")
    cropped.close()
    veil.close()
    return out


def _with_scene_backdrop(
    img: Image.Image, topic: str, pal: Palette, strength: float = 0.22,
    visual_seed: int | str = 0, slide_index: int = 0,
) -> Image.Image:
    """Subtly blend distinct topic studio photography into cover/interior/CTA canvases."""
    try:
        from .anim_worlds import SCENE_PHOTOS, _TOPIC_POOL, _visual_rotation_index

        pool = list(dict.fromkeys(
            fn for fn in (_TOPIC_POOL.get(topic) or [])
            if not str(fn).startswith("derived/")
            and (settings().assets_path / "scenes" / fn).exists()
        ))
        if pool:
            idx = (_visual_rotation_index(visual_seed or topic, len(pool)) + max(0, int(slide_index))) % len(pool)
            fname = pool[idx]
        else:
            fname = (SCENE_PHOTOS.get(topic) or SCENE_PHOTOS["general"])[0]
        photo_p = settings().assets_path / "scenes" / fname
        if not photo_p.exists():
            return img
        w, h = img.size
        with Image.open(photo_p) as src:
            rgb = src.convert("RGB")
        sw, sh = rgb.size
        scale = max(w / max(1, sw), h / max(1, sh))
        nw, nh = max(w, int(sw * scale)), max(h, int(sh * scale))
        resized = rgb.resize((nw, nh), Image.BILINEAR)
        rgb.close()
        x0 = (nw - w) // 2
        y0 = (nh - h) // 2
        cropped = resized.crop((x0, y0, x0 + w, y0 + h))
        resized.close()
        blended = Image.blend(img, cropped, max(0.05, min(0.32, strength)))
        cropped.close()
        img.close()
        wash = Image.new("RGB", (w, h), pal.bg)
        out = Image.blend(blended, wash, 0.35)
        blended.close()
        wash.close()
        return out
    except Exception:
        return img


# ── components ──────────────────────────────────────────────────────────────
def chip(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    label: str,
    pal: Palette,
    *,
    filled: bool = True,
    size: int = 30,
) -> tuple[int, int]:
    font = load_font(size, "semibold")
    pad_x, pad_y = 26, 15
    tw, th = text_size(draw, label, font)
    x, y = xy
    w, h = tw + pad_x * 2, th + pad_y * 2
    radius = h // 2
    if filled:
        draw.rounded_rectangle((x, y, x + w, y + h), radius=radius, fill=pal.accent)
        draw.text((x + pad_x, y + pad_y - 2), label, font=font, fill=pal.accent_ink)
    else:
        draw.rounded_rectangle(
            (x, y, x + w, y + h), radius=radius, outline=pal.ink_soft, width=2
        )
        draw.text((x + pad_x, y + pad_y - 2), label, font=font, fill=pal.ink_soft)
    return w, h


def accent_rule(draw: ImageDraw.ImageDraw, x: int, y: int, pal: Palette, w: int = 96) -> None:
    draw.rounded_rectangle((x, y, x + w, y + 9), radius=5, fill=pal.accent)


def index_badge(
    draw: ImageDraw.ImageDraw, xy: tuple[int, int], n: int, pal: Palette, d: int = 92
) -> None:
    x, y = xy
    draw.ellipse((x, y, x + d, y + d), fill=pal.accent)
    font = load_font(int(d * 0.47), "bold")
    label = str(n)
    tw, th = text_size(draw, label, font)
    draw.text((x + (d - tw) / 2, y + (d - th) / 2 - d * 0.06), label,
              font=font, fill=pal.accent_ink)


def footer(
    draw: ImageDraw.ImageDraw,
    size: tuple[int, int],
    handle: str,
    pal: Palette,
    *,
    page: tuple[int, int] | None = None,
    note: str = "",
) -> None:
    w, h = size
    font = load_font(28, "medium")
    # Leave extra bottom clearance on tall 9:16 Reels so IG overlays/zoom never clip @handle.
    y = (h - MARGIN - 46) if h >= 1600 else (h - MARGIN + 6)
    if handle:
        draw.text((MARGIN, y), f"@{handle.lstrip('@')}", font=font, fill=pal.ink_soft)
    if note:
        nf = load_font(24, "regular")
        draw.text((MARGIN, y - 36), note, font=nf, fill=_mix(pal.ink_soft, pal.bg, 0.35))
    if page:
        cur, total = page
        label = f"{cur}/{total}"
        tw = text_size(draw, label, font)[0]
        draw.text((w - MARGIN - tw, y), label, font=font, fill=pal.ink_soft)


def swipe_cue(draw: ImageDraw.ImageDraw, size: tuple[int, int], pal: Palette) -> None:
    """A crisp pill swipe badge on Carousel covers to lift slide completion."""
    w, h = size
    font = load_font(25, "bold")
    label = "SWIPE  →"
    tw, th = text_size(draw, label, font)
    pad_x, pad_y = 18, 9
    bw, bh = tw + pad_x * 2, th + pad_y * 2
    bx = w - MARGIN - bw
    by = (h - MARGIN - 118) if h < 1600 else (h - MARGIN - 134)
    draw.rounded_rectangle(
        (bx, by, bx + bw, by + bh), radius=bh // 2,
        fill=pal.bg_alt, outline=pal.accent, width=2,
    )
    draw.text((bx + pad_x, by + pad_y - 2), label, font=font, fill=pal.accent)


# ── slide renderers ─────────────────────────────────────────────────────────
def _content_region(size: tuple[int, int], *, has_footer: bool = True) -> tuple[int, int]:
    """(top, height) of the area a slide may draw its content block into."""
    _, h = size
    top = MARGIN
    bottom = h - MARGIN - (116 if has_footer else 40)
    return top, bottom - top


def _block_origin(region: tuple[int, int], group_h: int, bias: float = 0.42) -> int:
    """Place a measured block inside a region.

    Optical centre sits a little above geometric centre — a block centred at
    exactly 50% reads as sagging. 0.42 is the standard editorial bias. If the
    block is taller than the region we just start at the top and let it run.
    """
    top, height = region
    if group_h >= height:
        return top
    return int(top + (height - group_h) * bias)


def frame_border(draw: ImageDraw.ImageDraw, size: tuple[int, int],
                 pal: Palette, inset: int = 46) -> None:
    """Hairline rectangle just inside the edge — the 'framed' layout."""
    w, h = size
    draw.rounded_rectangle(
        (inset, inset, w - inset, h - inset),
        radius=18, outline=_mix(pal.ink_soft, pal.bg, 0.55), width=2,
    )


def _cover_centered(
    text: str, brand: Brand, topic: str, *, size=FEED, kicker: str = "",
    subtitle: str = "", page: tuple[int, int] | None = None,
    visual_seed: int | str = 0,
) -> Image.Image:
    """Poster treatment: centred type between two hairline rules.

    Quieter and more formal than the editorial layout. It suits short hooks —
    a long headline centred over five lines gets hard to read, so the type
    scale is capped lower here on purpose.
    """
    pal = brand.palette_for(topic)
    img = make_canvas(size, pal, "soft")
    img = _with_scene_backdrop(img, topic, pal, strength=0.22, visual_seed=visual_seed)
    draw = ImageDraw.Draw(img)
    w, h = size
    inner = w - MARGIN * 2
    region = _content_region(size)

    sub_budget = 170 if subtitle else 0
    kicker_h = 44 if kicker else 0
    font, lines, lh = fit_text(
        draw, text, (inner, region[1] - sub_budget - kicker_h - 150),
        weight="bold", max_size=92, min_size=38, line_spacing=1.14,
    )
    slines: list[str] = []
    sfont = None
    slh = 0
    if subtitle:
        sfont, slines, slh = fit_text(
            draw, subtitle, (inner - 80, sub_budget), weight="regular",
            max_size=36, min_size=22,
        )
        slines = slines[:3]

    rule_gap = 34
    group_h = (kicker_h + 2 + rule_gap + len(lines) * lh + rule_gap + 2
               + (len(slines) * slh + 20 if slines else 0))
    y = _block_origin(region, group_h, bias=0.44)

    if kicker:
        kfont = load_font(26, "semibold")
        label = kicker.upper()
        tw = text_size(draw, label, kfont)[0]
        draw.text(((w - tw) / 2, y), label, font=kfont, fill=pal.accent)
        y += kicker_h

    rule_w = min(inner, 220)
    draw.line(((w - rule_w) / 2, y, (w + rule_w) / 2, y), fill=pal.accent, width=2)
    y += rule_gap

    y = draw_lines(draw, lines, MARGIN, y, font, lh, pal.ink,
                   align="center", max_w=inner)

    y += rule_gap - 8
    draw.line(((w - rule_w) / 2, y, (w + rule_w) / 2, y),
              fill=_mix(pal.ink_soft, pal.bg, 0.5), width=1)
    y += 24

    if slines and sfont:
        draw_lines(draw, slines, MARGIN + 40, y, sfont, slh, pal.ink_soft,
                   align="center", max_w=inner - 80)

    if page and page[1] > 1:
        swipe_cue(draw, size, pal)
    footer(draw, size, brand.handle, pal, page=page)
    return img


def _layout_of(brand: Brand) -> str:
    layout = getattr(brand, "layout", "editorial") or "editorial"
    return layout if layout in ("editorial", "centered", "framed") else "editorial"


def _dark_photo_palette(pal: Palette) -> Palette:
    """High-contrast editorial palette paired over dark-scrimmed photography."""
    return _dc_replace(
        pal,
        bg=(12, 15, 20),
        bg_alt=(22, 30, 38),
        ink=(248, 247, 242),
        ink_soft=(210, 219, 224),
        accent=(111, 216, 168),
        accent_ink=(8, 30, 22),
    )


# A cover line has to be readable from a thumbnail in a feed, not merely fit
# in the frame. fit_text will happily shrink to 40px to make anything fit, and
# at that size a long article title becomes a grey block nobody reads.
COVER_MAX_CHARS = 72

# Where a title can be cut without losing the claim. An article headline
# usually carries the subject before the punctuation and the actual promise
# after it: "Back Acne ('Bacne'): Why Pimples Pop Up and How to Get Rid of
# Them" is two headlines, and the second one is the one worth showing.
_SPLITS = (": ", " — ", " – ", " - ", "? ", ". ")


def cover_display_text(text: str, limit: int = COVER_MAX_CHARS) -> str:
    """Shorten an over-long cover line without mangling it.

    Trims at a clause boundary and keeps the half that carries the claim;
    only falls back to cutting at a word if no boundary helps. Never adds an
    ellipsis — a cover is a statement, and trailing dots read as a cut-off
    sentence rather than a deliberate one.
    """
    t = " ".join(str(text or "").split())
    if len(t) <= limit:
        return t

    for sep in _SPLITS:
        if sep in t:
            head, _, tail = t.partition(sep)
            keep_tail = sep in (": ", " — ", " – ", " - ")
            # Prefer the promise over the label, but only if it stands alone.
            for candidate in ((tail, head) if keep_tail else (head, tail)):
                c = candidate.strip(" -–—:")
                if 18 <= len(c) <= limit:
                    return c[0].upper() + c[1:] if c else c

    words = t.split()
    out: list[str] = []
    for word in words:
        if len(" ".join(out + [word])) > limit:
            break
        out.append(word)
    # Never end on a word that leaves the line dangling.
    while out and out[-1].lower() in {"and", "or", "but", "the", "a", "an",
                                      "to", "of", "for", "with", "in", "on"}:
        out.pop()
    return " ".join(out) if len(out) >= 3 else t[:limit].rstrip()


def render_cover(
    text: str, brand: Brand, topic: str, *, size=FEED, kicker: str = "",
    subtitle: str = "", page: tuple[int, int] | None = None,
    visual_seed: int | str = 0,
) -> Image.Image:
    layout = _layout_of(brand)
    if layout == "centered":
        return _cover_centered(text, brand, topic, size=size, kicker=kicker,
                               subtitle=subtitle, page=page, visual_seed=visual_seed)

    pal = brand.palette_for(topic)
    photo_bg = scene_backdrop_image(
        topic, size, index=0, total_slides=(page[1] if page else 4),
        scrim=(10, 14, 18), scrim_alpha=0.0,
        visual_seed=visual_seed,
    )
    if photo_bg is not None:
        img = _apply_directional_scrim(photo_bg, top_alpha=0.74, mid_alpha=0.44, bot_alpha=0.52)
        draw_pal = _dark_photo_palette(pal)
    else:
        img = make_canvas(size, pal, "soft")
        draw_pal = pal
    draw = ImageDraw.Draw(img)
    w, h = size
    framed = layout == "framed"
    margin = MARGIN + (34 if framed else 0)
    if framed:
        frame_border(draw, size, draw_pal)
    inner = w - margin * 2
    top, height = _content_region(size)
    region = (top + 30, height - 60) if framed else (top, height)

    # ── measure ──
    kicker_h = 60 if kicker else 26
    gap_after_kicker = 44 if kicker else 34
    sub_budget = 190 if subtitle else 0
    head_budget = region[1] - kicker_h - gap_after_kicker - sub_budget - 40

    font, lines, lh = fit_text(
        draw, cover_display_text(text), (inner, head_budget),
        weight="bold", max_size=114, min_size=40
    )
    head_h = len(lines) * lh

    slines: list[str] = []
    sfont = None
    slh = 0
    if subtitle:
        sfont, slines, slh = fit_text(
            draw, subtitle, (inner, sub_budget), weight="regular",
            max_size=40, min_size=24,
        )
        slines = slines[:3]
    sub_h = (len(slines) * slh + 34) if slines else 0

    group_h = kicker_h + gap_after_kicker + head_h + sub_h

    # ── draw ──
    y = _block_origin(region, group_h, bias=0.38 if photo_bg is not None else 0.42)
    if kicker:
        _, ch = chip(draw, (margin, y), kicker.upper(), draw_pal, filled=True, size=28)
        y += ch + gap_after_kicker
    else:
        accent_rule(draw, margin, y + 10, draw_pal)
        y += kicker_h + gap_after_kicker - 26

    y = draw_lines(draw, lines, margin, y, font, lh, draw_pal.ink)

    if slines and sfont:
        y += 34
        draw_lines(draw, slines, margin, y, sfont, slh, draw_pal.ink_soft)

    if page and page[1] > 1:
        swipe_cue(draw, size, draw_pal)
    footer(draw, size, brand.handle, draw_pal, page=page)
    return img


def render_body(
    text: str, brand: Brand, topic: str, *, index: int = 0, size=FEED,
    support: str = "", page: tuple[int, int] | None = None, label: str = "",
    visual_seed: int | str = 0,
) -> Image.Image:
    layout = _layout_of(brand)
    pal = brand.palette_for(topic)
    # Give interior Carousel cards visual contrast & depth (dark botanical alternating
    # editorial cards or photo-tinted backdrop) so swiping feels magazine-grade.
    use_dark_card = bool(index and index % 2 == 1)
    photo_bg = scene_backdrop_image(
        topic, size, index=max(1, index), total_slides=(page[1] if page else 5),
        scrim=(11, 15, 20), scrim_alpha=0.0, visual_seed=visual_seed,
    )
    if photo_bg is not None:
        if use_dark_card:
            img = _apply_directional_scrim(photo_bg, top_alpha=0.72, mid_alpha=0.48, bot_alpha=0.58, scrim=(10, 14, 18))
            draw_pal = _dark_photo_palette(pal)
        else:
            # Alternating deep evergreen-slate contrast card on even slides (never washed-out fog or duplicate slide 0 photo)
            img = _apply_directional_scrim(photo_bg, top_alpha=0.76, mid_alpha=0.52, bot_alpha=0.62, scrim=(15, 24, 21))
            draw_pal = _dark_photo_palette(pal)
    elif use_dark_card:
        img = make_canvas(size, pal, "flat")
        draw_pal = pal
    else:
        img = make_canvas(size, pal, "soft")
        draw_pal = pal
    draw = ImageDraw.Draw(img)
    w, h = size

    framed = layout == "framed"
    centred = layout == "centered"
    margin = MARGIN + (34 if framed else 0)
    if framed:
        frame_border(draw, size, draw_pal)
    inner = w - margin * 2
    top, height = _content_region(size)
    region = (top + 30, height - 60) if framed else (top, height)

    # ── measure ──
    if index:
        head_mark_h, gap = 92, 44
    elif label:
        head_mark_h, gap = 60, 40
    else:
        head_mark_h, gap = 26, 34

    sup_budget = 230 if support else 0
    body_budget = region[1] - head_mark_h - gap - sup_budget - 40
    font, lines, lh = fit_text(
        draw, text, (inner, body_budget), weight="bold", max_size=84, min_size=34
    )
    body_h = len(lines) * lh

    slines: list[str] = []
    sfont = None
    slh = 0
    if support:
        sfont, slines, slh = fit_text(
            draw, support, (inner, sup_budget), weight="regular",
            max_size=38, min_size=23,
        )
        slines = slines[:5]
    sup_h = (len(slines) * slh + 62) if slines else 0

    group_h = head_mark_h + gap + body_h + sup_h

    # ── draw ──
    y = _block_origin(region, group_h)
    align = "center" if centred else "left"

    if index:
        bx = (w - 92) // 2 if centred else margin
        index_badge(draw, (bx, y), index, draw_pal)
        y += head_mark_h + gap
    elif label:
        cw = text_size(draw, label.upper(), load_font(27, "semibold"))[0] + 52
        lx = (w - cw) // 2 if centred else margin
        _, ch = chip(draw, (lx, y), label.upper(), draw_pal, filled=False, size=27)
        y += ch + gap
    else:
        rx = (w - 96) // 2 if centred else margin
        accent_rule(draw, rx, y + 8, draw_pal)
        y += head_mark_h + gap - 26

    if not centred:
        draw.rounded_rectangle((margin - 24, y + 6, margin - 16, y + body_h - 6), radius=4, fill=draw_pal.accent)

    y = draw_lines(draw, lines, margin, y, font, lh, draw_pal.ink,
                   align=align, max_w=inner)

    if slines and sfont:
        y += 34
        if centred:
            draw.line(((w - 54) / 2, y, (w + 54) / 2, y), fill=draw_pal.accent, width=4)
        else:
            draw.line((margin, y, margin + 54, y), fill=draw_pal.accent, width=4)
        y += 28
        draw_lines(draw, slines, margin, y, sfont, slh, draw_pal.ink_soft,
                   align=align, max_w=inner)

    footer(draw, size, brand.handle, draw_pal, page=page)
    return img


def render_quote(text: str, brand: Brand, topic: str, *, size=FEED,
                 page: tuple[int, int] | None = None) -> Image.Image:
    pal = brand.palette_for(topic)
    img = make_canvas(size, pal, "accent")
    draw = ImageDraw.Draw(img)
    w, h = size
    inner = w - MARGIN * 2
    ink = pal.accent_ink
    soft = _mix(pal.accent_ink, pal.accent, 0.35)

    if _layout_of(brand) == "framed":
        draw.rounded_rectangle(
            (46, 46, w - 46, h - 46), radius=18,
            outline=_mix(pal.accent_ink, pal.accent, 0.55), width=2,
        )

    qfont = load_font(190, "bold")
    draw.text((MARGIN - 10, MARGIN - 40), "“", font=qfont, fill=soft)

    box = (inner, h - MARGIN * 2 - 300)
    font, lines, lh = fit_text(draw, text, box, weight="bold", max_size=96, min_size=36)
    total = len(lines) * lh
    y = (h - total) // 2
    draw_lines(draw, lines, MARGIN, y, font, lh, ink, align="left", max_w=inner)

    # The shared footer draws in ink_soft, which is unreadable on an accent
    # field. Earlier this called it and then tried to paint over the result
    # with a fill=None rectangle, which PIL renders as a black outline — a
    # visible box across the bottom of every quote slide. Draw it correctly
    # instead of covering it up.
    ffont = load_font(28, "medium")
    fy = h - MARGIN + 6
    if brand.handle:
        draw.text((MARGIN, fy), f"@{brand.handle.lstrip('@')}", font=ffont, fill=soft)
    if page:
        plabel = f"{page[0]}/{page[1]}"
        pw = text_size(draw, plabel, ffont)[0]
        draw.text((w - MARGIN - pw, fy), plabel, font=ffont, fill=soft)
    return img


def render_cta(
    brand: Brand, topic: str, *, size=FEED, headline: str = "",
    keyword: str = "", product: dict[str, Any] | None = None,
    page: tuple[int, int] | None = None, visual_seed: int | str = 0,
    instruction: str = "", keyword_label: str = "",
) -> Image.Image:
    """The last slide. Converts carousel saves & readers directly into DM/bio buyers."""
    pal = brand.palette_for(topic)
    slide_idx = (page[1] - 1) if page and page[1] > 1 else 4
    photo_bg = scene_backdrop_image(
        topic, size, index=slide_idx, total_slides=(page[1] if page else 5),
        scrim=(10, 14, 18), scrim_alpha=0.0, visual_seed=visual_seed,
    )
    if photo_bg is not None:
        img = _apply_directional_scrim(photo_bg, top_alpha=0.76, mid_alpha=0.54, bot_alpha=0.66)
        draw_pal = _dark_photo_palette(pal)
    else:
        img = make_canvas(size, pal, "soft")
        img = _with_scene_backdrop(
            img, topic, pal, strength=0.22, visual_seed=visual_seed, slide_index=slide_idx,
        )
        draw_pal = pal
    draw = ImageDraw.Draw(img)
    w, h = size
    inner = w - MARGIN * 2
    region = _content_region(size)

    if _layout_of(brand) == "framed":
        frame_border(draw, size, draw_pal)

    head = headline or (product.get("label") if product else "") or "Want the full step-by-step guide?"
    price_val = float(product.get("price") or 0) if product else 0.0
    price_str = f"${price_val:.2f}".rstrip("0").rstrip(".") if price_val > 0 else ""
    if instruction:
        instruction = instruction.strip()
    elif keyword and product:
        p_note = f" ({price_str})" if price_str else ""
        instruction = f"Comment “{keyword}” and I'll DM you {product.get('label') or 'the guide'}{p_note} immediately — or tap the link in bio."
    elif keyword:
        instruction = f"Comment “{keyword}” below and I'll send the direct link to your DMs right away."
    elif product:
        p_note = f" · {price_str}" if price_str else ""
        instruction = f"{product.get('label') or 'The full guide'}{p_note} — tap link in bio."
    else:
        instruction = "Tap the link in bio for the full digital guides."

    # ── measure ──
    tag_h = 56 if (product or keyword) else 0
    rule_h, gap = 9, 44
    chip_h = 84 if keyword else 0
    font, lines, lh = fit_text(
        draw, head, (inner, region[1] * 0.42), weight="bold", max_size=78, min_size=36
    )
    ifont, ilines, ilh = fit_text(
        draw, instruction, (inner, 250), weight="semibold", max_size=44, min_size=26
    )
    group_h = ((tag_h + 24 if tag_h else rule_h + gap) + len(lines) * lh + 42
               + len(ilines) * ilh + (chip_h + 46 if keyword else 0))

    # ── draw ──
    y = _block_origin(region, group_h, bias=0.40)
    if tag_h:
        top_lbl = f"COMPLETE GUIDE  •  {price_str}" if price_str else "GET THE GUIDE"
        _, ch = chip(draw, (MARGIN, y), top_lbl, draw_pal, filled=False, size=26)
        y += ch + 28
    else:
        accent_rule(draw, MARGIN, y, draw_pal, w=72)
        y += gap

    y = draw_lines(draw, lines, MARGIN, y, font, lh, draw_pal.ink)
    y += 42
    y = draw_lines(draw, ilines, MARGIN, y, ifont, ilh, draw_pal.ink_soft)

    if keyword:
        y += 46
        btn_txt = keyword_label or f"COMMENT {keyword.upper()} FOR LINK ↓"
        chip(draw, (MARGIN, y), btn_txt, draw_pal, filled=True, size=36)

    footer(draw, size, brand.handle, draw_pal, page=page, note=brand.disclaimer)
    return img


# ── public API ──────────────────────────────────────────────────────────────
def _out_path(prefix: str, ext: str = "jpg") -> pathlib.Path:
    stamp = f"{int(time.time())}{random.randint(1000, 9999)}"
    return settings().media_path / f"{prefix}_{stamp}.{ext}"


def save(img: Image.Image, path: pathlib.Path, *, quality: int = 90) -> str:
    """Instagram re-encodes everything, so there is no point shipping a 4 MB
    JPEG. 90 at 1080 wide looks identical after their pass and uploads faster."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "JPEG", quality=quality, optimize=True, progressive=True,
             subsampling=1)
    img.close()
    return str(path)


def render_carousel(
    slides: list[dict[str, Any]], brand: Brand, topic: str, *, size=FEED,
    visual_seed: int | str = 0,
) -> list[str]:
    """Render a deck. `slides` is a list of
    {"type": cover|body|quote|cta, "text": ..., "support": ..., "index": ...}.
    """
    total = len(slides)
    paths: list[str] = []
    for i, slide in enumerate(slides, start=1):
        page = (i, total)
        stype = slide.get("type", "body")
        if stype == "cover":
            img = render_cover(
                slide.get("text", ""), brand, topic, size=size,
                kicker=slide.get("kicker", ""), subtitle=slide.get("support", ""),
                page=page, visual_seed=visual_seed,
            )
        elif stype == "quote":
            img = render_quote(slide.get("text", ""), brand, topic, size=size, page=page)
        elif stype == "cta":
            img = render_cta(
                brand, topic, size=size, headline=slide.get("text", ""),
                keyword=slide.get("keyword", ""), product=slide.get("product"),
                page=page, visual_seed=visual_seed,
            )
        else:
            img = render_body(
                slide.get("text", ""), brand, topic, size=size,
                index=int(slide.get("index") or 0), support=slide.get("support", ""),
                label=slide.get("label", ""), page=page,
                visual_seed=visual_seed,
            )
        paths.append(save(img, _out_path(f"slide{i:02d}")))
    return paths


def render_single(text: str, brand: Brand, topic: str, *, support: str = "",
                  kicker: str = "", visual_seed: int | str = 0) -> str:
    img = render_cover(text, brand, topic, kicker=kicker, subtitle=support,
                       visual_seed=visual_seed)
    return save(img, _out_path("post"))


def render_story_frame(text: str, brand: Brand, topic: str, *, keyword: str = "",
                       support: str = "", visual_seed: int | str = 0,
                       exclude_photos: tuple[str, ...] = ()) -> str:
    """Render an Instagram Story teaser frame with rotating editorial layouts & unique imagery."""
    import re as _re
    from .anim_worlds import _visual_rotation_index

    pal = brand.palette_for(topic)
    m_seed = _re.search(r"(\d+)", str(visual_seed or ""))
    if m_seed:
        style_idx = int(m_seed.group(1)) % 4
    else:
        style_idx = _visual_rotation_index(f"{visual_seed}-{topic}", 4)
    # Styles 2 and 3 veil the whole frame evenly, which is the flattest
    # treatment in the system — it costs the photo its colour everywhere to
    # buy legibility in the one band that needed it. Both carry their own
    # card or spotlight behind the text, so the veil can come down a long way.
    scrim_alpha = 0.16 if style_idx == 1 else (0.40 if style_idx == 2 else 0.36)
    bg = scene_backdrop_image(
        topic, STORY, index=0, total_slides=4, scrim=(9, 12, 16),
        scrim_alpha=scrim_alpha, visual_seed=visual_seed, exclude=exclude_photos,
    )
    if bg is None:
        if keyword:
            img = render_cta(
                brand, topic, size=STORY, headline=text, keyword=keyword,
                instruction=support,
                keyword_label="LINK IN BIO →",
                visual_seed=visual_seed,
            )
        else:
            img = render_cover(text, brand, topic, size=STORY, subtitle=support,
                               visual_seed=visual_seed)
        return save(img, _out_path("story"))

    w, h = STORY
    margin = MARGIN
    inner = w - margin * 2
    draw_pal = _dark_photo_palette(pal)
    kicker = (topic or "daily tip").replace("_", " ").upper()

    if style_idx == 1:
        # Architectural split postcard: clean pure photo window above a snug bottom slate card
        probe = ImageDraw.Draw(bg)
        font, lines, lh = fit_text(probe, text, (inner - 16, 420), weight="bold", max_size=74, min_size=36)
        sfont, slines, slh = fit_text(probe, support, (inner - 16, 170), weight="regular", max_size=34, min_size=22) if support else (None, [], 0)
        slines = slines[:2]
        text_h = len(lines) * lh + (24 + len(slines) * slh if slines else 0) + (98 if keyword else 0)
        card_h = max(380, min(680, 124 + text_h + 44))
        card_bot = h - 185
        sheet_top = card_bot - card_h

        draw = ImageDraw.Draw(bg)
        draw.rounded_rectangle(
            [(44, sheet_top), (w - 44, card_bot)],
            radius=36, fill=(13, 17, 22), outline=draw_pal.accent, width=2,
        )
        chip(draw, (margin, 230), f"NEW REEL  •  {kicker}", draw_pal, filled=True, size=27)
        accent_rule(draw, margin + 8, sheet_top + 44, draw_pal, w=92)
        y = sheet_top + 80
        y = draw_lines(draw, lines, margin + 8, y, font, lh, draw_pal.ink)
        if slines and sfont:
            y += 24
            y = draw_lines(draw, slines, margin + 8, y, sfont, slh, draw_pal.ink_soft)
        if keyword:
            chip(draw, (margin + 8, y + 36),
                 "GET THE GUIDE · LINK IN BIO →", draw_pal, filled=True, size=31)
        footer(draw, STORY, brand.handle, draw_pal)
        return save(bg, _out_path("story"))

    if style_idx == 2:
        # Framed editorial glass spotlight card tightly wrapping its headline & CTA
        probe_img = Image.new("RGB", (w, 120))
        probe = ImageDraw.Draw(probe_img)
        font, lines, lh = fit_text(probe, text, (inner - 24, 520), weight="bold", max_size=80, min_size=38)
        sfont, slines, slh = fit_text(probe, support, (inner - 24, 210), weight="regular", max_size=34, min_size=22) if support else (None, [], 0)
        slines = slines[:2]
        _, probe_ch = chip(probe, (0, 0), f"{kicker} NOTE", draw_pal, filled=False, size=26)
        probe_img.close()
        inner_h = (52 + probe_ch + 36 + len(lines) * lh + 26 + 8
                   + (28 + len(slines) * slh if slines else 0) + (96 if keyword else 0) + 52)
        card_h = max(460, min(920, inner_h))
        card_top = max(360, (h - card_h) // 2 - 40)
        card_bot = card_top + card_h

        draw = ImageDraw.Draw(bg)
        draw.rounded_rectangle(
            [(56, card_top), (w - 56, card_bot)],
            radius=32, fill=(13, 17, 22), outline=draw_pal.accent, width=2,
        )
        _, ch = chip(draw, (margin + 8, card_top + 52), f"{kicker} NOTE", draw_pal, filled=False, size=26)
        y = card_top + 52 + ch + 36
        y = draw_lines(draw, lines, margin + 8, y, font, lh, draw_pal.ink)
        y += 26
        accent_rule(draw, margin + 8, y, draw_pal, w=84)
        y += 30
        if slines and sfont:
            y = draw_lines(draw, slines, margin + 8, y, sfont, slh, draw_pal.ink_soft)
        if keyword:
            chip(draw, (margin + 8, y + 36),
                 "LINK IN BIO →", draw_pal, filled=True, size=31)
        footer(draw, STORY, brand.handle, draw_pal)
        return save(bg, _out_path("story"))

    if style_idx == 3:
        # High-contrast vertical stripe spotlight with bold typographic anchor
        draw = ImageDraw.Draw(bg)
        draw.rounded_rectangle([(margin - 24, 290), (margin - 12, 930)], radius=6, fill=draw_pal.accent)
        _, ch = chip(draw, (margin + 8, 290), f"TAP TO WATCH  •  {kicker}", draw_pal, filled=True, size=26)
        y = 290 + ch + 44
        font, lines, lh = fit_text(draw, text, (inner - 16, 600), weight="bold", max_size=88, min_size=40)
        y = draw_lines(draw, lines, margin + 8, y, font, lh, draw_pal.ink)
        if support:
            y += 32
            sfont, slines, slh = fit_text(draw, support, (inner - 16, 220), weight="regular", max_size=36, min_size=24)
            y = draw_lines(draw, slines[:3], margin + 8, y, sfont, slh, draw_pal.ink_soft)
        if keyword:
            chip(draw, (margin + 8, min(h - 370, y + 52)),
                 "LINK IN BIO →", draw_pal, filled=True, size=32)
        footer(draw, STORY, brand.handle, draw_pal)
        return save(bg, _out_path("story"))

    # Style 0: Classic full-bleed spotlight with clean CTA card
    draw = ImageDraw.Draw(bg)
    _, ch = chip(draw, (margin, 250), kicker, draw_pal, filled=True, size=28)
    y = 250 + ch + 44
    font, lines, lh = fit_text(draw, text, (inner, 680), weight="bold", max_size=96, min_size=40)
    y = draw_lines(draw, lines, margin, y, font, lh, draw_pal.ink)
    if support:
        y += 32
        sfont, slines, slh = fit_text(draw, support, (inner, 260), weight="regular", max_size=38, min_size=24)
        y = draw_lines(draw, slines[:3], margin, y, sfont, slh, draw_pal.ink_soft)
    if keyword:
        y += 48
        chip(draw, (margin, min(y, h - 420)),
             "GET THE GUIDE · LINK IN BIO →", draw_pal, filled=True, size=32)
    footer(draw, STORY, brand.handle, draw_pal)
    return save(bg, _out_path("story"))


def render_reel_frames(
    slides: list[dict[str, Any]], brand: Brand, topic: str,
    *, visual_seed: int | str = 0,
) -> list[str]:
    """Vertical frames for the video renderer to animate."""
    paths: list[str] = []
    total = len(slides)
    for i, slide in enumerate(slides, start=1):
        stype = slide.get("type", "body")
        if stype == "cover":
            img = render_cover(slide.get("text", ""), brand, topic, size=STORY,
                               kicker=slide.get("kicker", ""),
                               subtitle=slide.get("support", ""),
                               visual_seed=visual_seed)
        elif stype == "cta":
            img = render_cta(brand, topic, size=STORY, headline=slide.get("text", ""),
                             keyword=slide.get("keyword", ""),
                             product=slide.get("product"),
                             visual_seed=visual_seed)
        elif stype == "quote":
            img = render_quote(slide.get("text", ""), brand, topic, size=STORY)
        else:
            img = render_body(slide.get("text", ""), brand, topic, size=STORY,
                              index=int(slide.get("index") or 0),
                              support=slide.get("support", ""),
                              label=slide.get("label", ""),
                              visual_seed=visual_seed)
        paths.append(save(img, _out_path(f"frame{i:02d}"), quality=92))
    return paths


# Instagram crops a Reel cover to its centre square for the profile grid. A
# 1080x1920 cover therefore loses its top and bottom 420px there, while the
# Reels tab still shows the whole frame. Everything that has to be read goes
# between these two lines; outside them is for atmosphere only.
GRID_TOP = (STORY[1] - STORY[0]) // 2
GRID_BOT = GRID_TOP + STORY[0]


def render_reel_cover(
    headline: str,
    brand: Brand,
    topic: str,
    *,
    product: dict[str, Any] | None = None,
    visual_seed: int | str = 0,
    out: pathlib.Path | None = None,
) -> str:
    """Render the still Instagram shows for a Reel, in the grid and the tab.

    Without one Instagram takes frame 0 of the video, which on these Reels is
    whatever the opening shot happens to be -- usually a dim establishing
    frame with the hook not yet typed on. The grid is the shop window for an
    account selling books, so it is worth composing deliberately.

    The book is on the cover because the Reel is a sales story, not a tip
    card: real cover art, the real title, and nothing claimed about it here
    that the product page does not say.
    """
    pal = _dark_photo_palette(brand.palette_for(topic))
    img = scene_backdrop_image(
        topic, STORY, index=0, total_slides=4, scrim=(9, 12, 16),
        scrim_alpha=0.40, visual_seed=visual_seed,
    )
    if img is None:
        img = make_canvas(STORY, pal, "soft")
    img = normalise_exposure(img)

    w, h = STORY
    inner = w - MARGIN * 2

    # A photograph is never uniformly dark, so the type gets its own panel
    # inside the grid band rather than relying on the scrim alone.
    veil = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(veil).rounded_rectangle(
        [(MARGIN - 34, GRID_TOP + 18), (w - MARGIN + 34, GRID_BOT - 18)],
        radius=44, fill=(10, 13, 18, 150),
    )
    img = Image.alpha_composite(img.convert("RGBA"), veil).convert("RGB")
    veil.close()

    draw = ImageDraw.Draw(img)
    chip(draw, (MARGIN, GRID_TOP + 62),
         (topic or "health").replace("_", " ").upper(), pal, filled=True, size=27)
    accent_rule(draw, MARGIN, GRID_TOP + 150, pal, w=104)

    book_h = 250 if (product or {}).get("cover_path") else 0
    head_box = (inner, GRID_BOT - (GRID_TOP + 210) - book_h - 60)
    font, lines, lh = fit_text(
        draw, cover_display_text(headline), head_box,
        weight="bold", max_size=96, min_size=42)
    y = draw_lines(draw, lines, MARGIN, GRID_TOP + 210, font, lh, pal.ink)

    prod = product or {}
    cover_path = str(prod.get("cover_path") or "")
    if cover_path and pathlib.Path(cover_path).exists():
        try:
            with Image.open(cover_path) as src:
                art = src.convert("RGB")
            art.thumbnail((176, 240), Image.LANCZOS)
            art_y = GRID_BOT - 60 - art.height
            img.paste(art, (MARGIN, art_y))
            ImageDraw.Draw(img).rectangle(
                [(MARGIN, art_y), (MARGIN + art.width, art_y + art.height)],
                outline=pal.accent, width=3)
            tx = MARGIN + art.width + 30
            tfont, tlines, tlh = fit_text(
                draw, str(prod.get("label") or ""),
                (inner - art.width - 30, art.height - 46),
                weight="semibold", max_size=38, min_size=24)
            ty = draw_lines(draw, tlines, tx, art_y + 4, tfont, tlh, pal.ink)
            draw.text((tx, min(ty + 10, art_y + art.height - 34)),
                      "in our bookstore", font=load_font(27, "medium"),
                      fill=pal.ink_soft)
            art.close()
        except Exception:
            pass

    # Put @handle top-right on Reel covers — Instagram overlays the bottom-left
    # view counter right over footer()'s baseline on the Reels tab.
    if brand.handle:
        hf = load_font(26, "medium")
        htxt = f"@{brand.handle.lstrip('@')}"
        hw = text_size(draw, htxt, hf)[0]
        draw.text((w - MARGIN - hw, GRID_TOP - 46), htxt, font=hf, fill=pal.ink_soft)
    return save(img, out or _out_path("reelcover"))
