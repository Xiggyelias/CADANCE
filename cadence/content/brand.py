"""Brand kit: palettes, type, and the voice profile per account.

Why this file exists: the single biggest tell of an automated account is
inconsistent, default-looking design. A fixed palette and type scale per
account makes a feed look deliberate even when a machine built every frame.

Palettes are hand-picked rather than generated — four cohesive systems, each
with a tested light/dark pairing and a single accent that carries the CTA.
"""
from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import Any

from ..config import settings


@dataclass
class Palette:
    name: str
    bg: tuple[int, int, int]
    bg_alt: tuple[int, int, int]
    ink: tuple[int, int, int]
    ink_soft: tuple[int, int, int]
    accent: tuple[int, int, int]
    accent_ink: tuple[int, int, int]


PALETTES: dict[str, Palette] = {
    # Calm, clinical, credible. Built for the "evidence first" wellness voice.
    "sage": Palette(
        "sage",
        bg=(243, 241, 234), bg_alt=(226, 231, 222),
        ink=(31, 38, 35), ink_soft=(101, 112, 104),
        accent=(74, 112, 92), accent_ink=(255, 255, 255),
    ),
    # Warm editorial. Reads well for food and routine content.
    "clay": Palette(
        "clay",
        bg=(247, 242, 237), bg_alt=(236, 223, 212),
        ink=(42, 33, 28), ink_soft=(122, 104, 93),
        accent=(187, 106, 70), accent_ink=(255, 252, 249),
    ),
    # High-contrast dark. Strongest stopping power in a scrolling feed.
    "slate": Palette(
        "slate",
        bg=(22, 25, 28), bg_alt=(33, 38, 43),
        ink=(242, 244, 245), ink_soft=(158, 168, 175),
        accent=(126, 214, 170), accent_ink=(12, 28, 22),
    ),
    # Cool and quiet. Good for sleep, energy and recovery topics.
    "mist": Palette(
        "mist",
        bg=(238, 241, 246), bg_alt=(221, 228, 238),
        ink=(26, 34, 48), ink_soft=(96, 110, 131),
        accent=(62, 104, 174), accent_ink=(255, 255, 255),
    ),
    # Near-black with a warm metallic accent. The most "premium brand" of the
    # set and the strongest scroll-stopper — dark frames hold the eye in a
    # bright feed. Reads expensive, which suits a paid guide.
    "ink": Palette(
        "ink",
        bg=(16, 16, 18), bg_alt=(28, 28, 32),
        ink=(246, 243, 238), ink_soft=(158, 152, 143),
        accent=(206, 162, 93), accent_ink=(24, 18, 8),
    ),
    # Soft blush with a deep plum accent. Warmer and more personal than sage;
    # the obvious fit for skincare and the audience most likely to buy a
    # skin guide.
    "bloom": Palette(
        "bloom",
        bg=(250, 243, 241), bg_alt=(240, 225, 223),
        ink=(45, 28, 33), ink_soft=(130, 103, 107),
        accent=(140, 61, 86), accent_ink=(255, 250, 250),
    ),
}

# topic → palette, so a feed stays varied but never random
TOPIC_PALETTE = {
    "skincare": "clay",
    "weight_loss": "sage",
    "nutrition": "clay",
    "fitness": "slate",
    "energy": "mist",
    "wellbeing": "mist",
    "general": "sage",
}

# The first six are structural (what shape the sentence takes). The rest are
# psychological (which mechanism makes someone stop). Both are arms the bandit
# samples, so the account learns which actually holds ITS audience rather than
# inheriting a guess.
HOOK_STYLES = (
    "question", "mistake", "myth", "number", "plain", "contrast",
    "open_loop", "cost_reveal", "pattern_break", "identity",
    "specificity", "false_belief", "time_anchor",
    # Watch-time and return-visit mechanics rather than first-frame ones.
    # They are arms like the rest: the account decides which of them holds
    # its own audience, instead of inheriting anyone's guess.
    "anticipation", "stakes", "serial",
)

# Vocabulary used to match a product's NAME & DESCRIPTION to a content topic,
# so the right offer appears under the right post even when the scraped topic
# tag is noisy.
PRODUCT_TOPIC_WORDS: dict[str, tuple[str, ...]] = {
    "skincare": ("skin", "acne", "glow", "clear skin", "complexion", "barrier",
                 "face", "derm", "sensitive skin", "cleanser", "moisturizer"),
    "weight_loss": ("weight loss", "fat loss", "lose weight", "slim", "lean",
                    "metabolism", "metabolic", "calorie", "fat burning", "shred"),
    "nutrition": ("meal prep", "clean eating", "meal", "food", "eat", "nutrition",
                  "recipe", "plate", "kitchen", "macro", "grocery", "blood sugar"),
    "fitness": ("home workout", "workout", "fitness", "train", "strength",
                "move", "exercise", "mobility", "cardio", "progressive"),
    "energy": ("sleep", "energy", "fatigue", "rest", "recovery", "vitality",
               "circadian", "afternoon slump", "habit mastery"),
    "wellbeing": ("wellbeing", "wellness", "habit", "calm", "balance",
                  "mind", "stress", "lifestyle", "sleep"),
}


def infer_product_topics(label: str, description: str = "", url: str = "") -> list[str]:
    """Infer matching content topics from a product's own name & description."""
    haystack = f"{label} {description} {url}".lower()
    scored: list[tuple[int, str]] = []
    for topic, vocab in PRODUCT_TOPIC_WORDS.items():
        # Title hits count double so "Clear Skin Reset" stays skincare even if
        # description mentions habits or lifestyle.
        title_low = (label or "").lower()
        score = sum(2 if w in title_low else 1 for w in vocab if w in haystack)
        if score > 0:
            scored.append((score, topic))
    scored.sort(reverse=True)
    return [t for _s, t in scored]


@dataclass
class Brand:
    name: str = "Your brand"
    handle: str = ""
    blog_url: str = ""
    featured_book: str = ""
    voice: str = "calm, plain-language, evidence-minded; no hype, no guarantees"
    palette: str = "sage"
    # How a slide is composed. Same content, different feel:
    #   editorial — left-aligned, kicker chip, optically centred (magazine)
    #   centered  — centred type between hairline rules (poster)
    #   framed    — inset border with the content inside (gallery card)
    layout: str = "editorial"
    niche: str = "wellness"
    audience: str = "busy adults who want simple, evidence-informed habits"
    disclaimer: str = "Educational content, not medical advice."
    products: list[dict[str, Any]] = field(default_factory=list)
    banned_words: list[str] = field(default_factory=lambda: [
        "cure", "miracle", "guaranteed", "detox your body", "melts fat",
        "doctors hate", "instantly", "overnight results",
    ])
    cta_keywords: list[str] = field(default_factory=lambda: ["GUIDE", "RESET", "PLAN"])
    signature: str = ""

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> "Brand":
        data = data or {}
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name, "handle": self.handle,
            "blog_url": self.blog_url, "featured_book": self.featured_book,
            "voice": self.voice,
            "palette": self.palette, "niche": self.niche, "audience": self.audience,
            "layout": self.layout,
            "disclaimer": self.disclaimer, "products": self.products,
            "banned_words": self.banned_words, "cta_keywords": self.cta_keywords,
            "signature": self.signature,
        }

    def palette_for(self, topic: str) -> Palette:
        if self.palette and self.palette != "auto":
            return PALETTES.get(self.palette, PALETTES["sage"])
        return PALETTES[TOPIC_PALETTE.get(topic, "sage")]

    def primary_product(self) -> dict[str, Any] | None:
        if not self.products:
            return None
        if self.featured_book:
            for p in self.products:
                if self.featured_book.lower() in (p.get("label") or "").lower():
                    return p
        paid = [p for p in self.products if float(p.get("price") or 0) > 0]
        return (paid or self.products)[0]

    def product_for_topic(self, topic: str) -> dict[str, Any] | None:
        """Match the offer to the content.

        Selling a skin guide under a workout post is the fastest way to train
        an audience to ignore your CTAs. Matching scores the product's own
        name + description against the topic vocabulary first, then checks
        explicit tags, then falls back to the featured/primary product.
        """
        if not self.products:
            return None

        matched = self.matching_product(topic)
        if matched:
            return matched

        return self.primary_product()

    def matching_product(self, topic: str) -> dict[str, Any] | None:
        """The product that genuinely belongs to this topic, or None.

        Distinct from `product_for_topic`, which always returns *something* so
        a caption has an offer to point at. This one refuses to guess — the
        caller needs to know the difference between "this guide is about this
        topic" and "this is the only guide we have".
        """
        vocab = PRODUCT_TOPIC_WORDS.get(topic, ())
        best: tuple[int, dict[str, Any]] | None = None
        for p in self.products:
            title_low = (p.get("label") or "").lower()
            desc_low = (p.get("description") or "").lower()
            haystack = f"{title_low} {desc_low} {p.get('url', '')}".lower()
            score = sum(3 if w in title_low else 1 for w in vocab if w in haystack)
            tags = [t.lower() for t in (p.get("topics") or [])]
            if topic in tags:
                # Only give a modest tag bonus when the product name doesn't
                # clearly belong to another topic.
                inferred = infer_product_topics(p.get("label", ""), p.get("description", ""))
                if not inferred or topic in inferred[:2]:
                    score += 2
            if score and (best is None or score > best[0]):
                best = (score, p)
        return best[1] if best else None


# ── font resolution ─────────────────────────────────────────────────────────
_BUNDLED = ("Inter-Bold.ttf", "Inter-SemiBold.ttf", "Inter-Regular.ttf",
            "Inter-Medium.ttf")

_SYSTEM_CANDIDATES = {
    "bold": [
        "C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/HelveticaNeue.ttc",
    ],
    "regular": [
        "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/HelveticaNeue.ttc",
    ],
}

_font_cache: dict[tuple[str, int], Any] = {}


def font_path(weight: str = "bold") -> str | None:
    """Prefer a bundled Inter (deploy/install.sh fetches it), else a system
    face, else None → Pillow's bitmap default."""
    fonts_dir = settings().assets_path / "fonts"
    wanted = {
        "bold": ("Inter-Bold.ttf", "Inter-SemiBold.ttf"),
        "semibold": ("Inter-SemiBold.ttf", "Inter-Bold.ttf"),
        "medium": ("Inter-Medium.ttf", "Inter-Regular.ttf"),
        "regular": ("Inter-Regular.ttf", "Inter-Medium.ttf"),
    }.get(weight, ("Inter-Bold.ttf",))

    for name in wanted:
        p = fonts_dir / name
        if p.exists():
            return str(p)

    key = "bold" if weight in ("bold", "semibold") else "regular"
    for cand in _SYSTEM_CANDIDATES[key]:
        if pathlib.Path(cand).exists():
            return cand
    return None


def load_font(size: int, weight: str = "bold"):
    from PIL import ImageFont

    key = (weight, size)
    hit = _font_cache.get(key)
    if hit is not None:
        return hit

    path = font_path(weight)
    try:
        font = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    except Exception:
        try:
            font = ImageFont.load_default(size)
        except TypeError:
            font = ImageFont.load_default()

    # Bound the cache: 40 sizes is plenty and keeps the glyph atlases small.
    if len(_font_cache) > 40:
        _font_cache.clear()
    _font_cache[key] = font
    return font


def fonts_available() -> dict[str, str | None]:
    return {w: font_path(w) for w in ("bold", "semibold", "regular")}
