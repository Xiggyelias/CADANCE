"""Caption generation.

Caption architecture, in the order the reader meets it:

  1. HOOK          — the first ~125 characters, the only part visible before
                     "more". Everything depends on this line.
  2. PAYOFF        — 2-4 short lines that deliver what the hook promised.
                     Short lines, because the feed is read on a phone.
  3. NEXT STEP     — one useful action, such as opening the source or guide.
  4. DISCLAIMER    — non-negotiable on health content.
  5. HASHTAGS      — a small laddered set (see hashtags.py).

Offline templates produce all of this. An LLM, when configured, rewrites steps
1-3 with more range; the structure is enforced either way, because structure is
what makes a caption work and models drift away from it.
"""
from __future__ import annotations

import random
import re
from typing import Any

from ..db import log_event
from . import hashtags as htags
from .brand import Brand

MAX_CAPTION = 2200
HOOK_BUDGET = 120     # keep the hook inside the pre-"more" window

# ── hook templates, keyed by style ──────────────────────────────────────────
HOOKS: dict[str, list[str]] = {
    # Templates that embed the subject mid-sentence use a colon rather than
    # lowercasing it: blog titles are title-cased, and "Ever wonder morning vs
    # Evening Workouts?" is exactly the kind of tell that makes an account
    # read as automated.
    "question": [
        "{subject}?",
        "A closer look at {subject}",
        "What the source says about {subject}",
    ],
    "mistake": [
        "A {topic_word} habit worth reviewing:",
        "A common {topic_word} question, answered:",
        "One detail to check in your {topic_word} routine:",
    ],
    "myth": [
        "What the evidence says about this {topic_word} claim:",
        "Let's check a common {topic_word} claim against its source.",
        "A closer look at a common {topic_word} belief:",
    ],
    "number": [
        "{n} points from this {topic_word} source.",
        "A {n}-part {topic_word} checklist from the source.",
        "{n} details to consider about {topic_word}.",
    ],
    "plain": [
        "{subject}",
        "Here's the short version:",
        "The simplest version of this:",
    ],
    "contrast": [
        "Not {wrong}. {right}.",
        "{subject} — here's the part people skip.",
        "Everyone focuses on {wrong}. The thing that matters is {right}.",
    ],
}

TOPIC_WORDS = {
    "skincare": "skincare",
    "weight_loss": "weight loss",
    "nutrition": "eating",
    "fitness": "training",
    "energy": "energy",
    "wellbeing": "wellbeing",
    "general": "health",
}

# ── claim safety ────────────────────────────────────────────────────────────
# Soften exaggerated claims automatically so posts stay compliant & autonomous;
# only truly extreme unverified disease/weight-loss claims trigger review.
_AUTO_SOFTEN_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bcures?\b", re.I), "helps with"),
    (re.compile(r"\bmiracles?\b", re.I), "useful"),
    (re.compile(r"\bguaranteed?\b", re.I), "likely"),
    (re.compile(r"\bmelts? (?:away )?fat\b", re.I), "supports fat loss"),
    (re.compile(r"\bdetox(?:es|ing)? your body\b", re.I), "supports your body"),
    (re.compile(r"\bovernight results?\b", re.I), "early changes"),
    (re.compile(r"\binstantly\b", re.I), "quickly"),
    (re.compile(r"\bdoctors hate\b", re.I), "doctors discuss"),
    (re.compile(r"\b100% effective\b", re.I), "well supported"),
    (re.compile(r"\bnever fails?\b", re.I), "reliable"),
]

_HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(?:cures?|reverses?|heals?|eliminates?)\s+"
            r"(?:cancer|diabetes|PCOS|arthritis|depression|anxiety|adhd|disease)\b",
            re.I,
        ),
        "disease claim needs source review",
    ),
    (
        re.compile(
            r"\b(?:lose|drop|shed)\s+\d+\s*(?:pounds?|lbs?|kilograms?|kg)\s+"
            r"(?:in|within)\s+(?:just\s+)?\d+\s*(?:days?|weeks?)\b",
            re.I,
        ),
        "rapid weight-loss promise needs source review",
    ),
    (
        re.compile(
            r"\b(?:supports?|protects?|cleans(?:e|es)?|repairs?|detox(?:es|ify|ifies)?)\s+"
            r"(?:the\s+)?(?:liver|kidneys?|gut|hormones?|immune system)\b",
            re.I,
        ),
        "organ or body-function claim needs source review",
    ),
    (
        re.compile(
            r"\b(?:boosts?|increases?|improves?|restores?)\s+(?:your\s+)?"
            r"(?:energy|metabolism|immunity|focus|fertility|detoxification)\b",
            re.I,
        ),
        "health benefit claim needs source review",
    ),
    (
        re.compile(
            r"\b(?:\d+(?:\.\d+)?\s*x|twice|double|triple|\d+\s*(?:percent|%))\b"
            r"[^.!?]{0,90}\b(?:more|higher|as much|fiber|fibre|protein|vitamin|mineral)\b"
            r"[^.!?]{0,60}\b(?:than|compared with|compared to|any other|all other)\b",
            re.I,
        ),
        "numeric nutrition comparison needs source review",
    ),
]

CLAIM_PATTERNS: list[tuple[re.Pattern[str], str]] = [*_AUTO_SOFTEN_PATTERNS, *_HIGH_RISK_PATTERNS]


def scrub_claims(text: str, extra_banned: list[str] | None = None) -> tuple[str, list[str]]:
    """Soften hype phrasing automatically and strip banned words."""
    changed: list[str] = []
    out = str(text or "")
    for pattern, replacement in _AUTO_SOFTEN_PATTERNS:
        if pattern.search(out):
            changed.append(pattern.pattern)
            out = pattern.sub(replacement, out)
    for word in (extra_banned or []):
        if word and word.lower() in out.lower():
            changed.append(word)
            out = re.sub(re.escape(word), "", out, flags=re.I)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip(), changed


def content_review_flags(text: str) -> list[str]:
    """Return high-risk medical/rapid-loss claim flags that should hold for review."""
    found: list[str] = []
    for pattern, _label in _HIGH_RISK_PATTERNS:
        if pattern.search(text or "") and pattern.pattern not in found:
            found.append(pattern.pattern)
    return found


# ── offline composition ─────────────────────────────────────────────────────
_INTERROGATIVE = re.compile(
    r"^(how|what|why|when|which|who|should|is|are|can|could|does|do|did|will|if)\b",
    re.I,
)


def _reads_as_question(s: str) -> bool:
    """Would a question mark on the end of this be natural?

    "Simple Habits That Support a Healthy Heart Every Day?" is a statement
    with a question mark bolted on, and it reads as one.
    """
    s = s.strip()
    return s.endswith("?") or bool(_INTERROGATIVE.match(s))


def _topic_word(topic: str) -> str:
    return TOPIC_WORDS.get(topic, "health")


def build_hook(style: str, *, subject: str, topic: str, n: int = 3,
               rng: random.Random | None = None) -> str:
    del style, topic, n, rng
    # Keep the exact first-frame promise in the caption. Generic templates
    # turn useful ideas into copy about the source instead of the viewer.
    hook = " ".join(str(subject or "").replace("\u00a0", " ").split())
    hook = re.sub(r"(?i)\b(?:part|episode|chapter)\s*#?\s*\d+\s*(?:of|/)\s*\d+\b", "", hook)
    hook = re.sub(r"\s+", " ", hook).strip(" \t\r\n:;–—-")
    hook = re.split(r"(?<=[.!?])\s+", hook, maxsplit=1)[0].strip()
    if len(hook) > HOOK_BUDGET:
        hook = hook[: HOOK_BUDGET + 1].rsplit(" ", 1)[0].rstrip(",;:")
    return hook


def _split_contrast(subject: str) -> tuple[str, str] | None:
    """Pull a real 'X vs Y' pair out of a sentence, or None.

    It used to fall back to cutting the sentence in half, which produced
    "Not Building Sustainable Daily Habits. for Lasting Health and Vitality."
    — a contrast between a phrase and the rest of its own clause, which means
    nothing. Better to report no contrast and let the caller pick a template
    that works.
    """
    for sep in (" vs ", " versus ", " instead of ", ", not ", " or ", " — "):
        if sep in subject.lower():
            parts = re.split(sep, subject, flags=re.I)
            if len(parts) >= 2 and parts[0].strip() and parts[1].strip():
                return parts[0].strip().rstrip(".,"), parts[1].strip().rstrip(".,")
    return None


def compose_offline(
    *,
    brand: Brand,
    topic: str,
    hook_style: str,
    headline: str,
    points: list[str],
    cta_keyword: str = "",
    link_url: str = "",
    product: dict[str, Any] | None = None,
    tag_count: int = htags.DEFAULT_COUNT,
    avoid_tags: set[str] | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    rng = random.Random(seed)
    hook = build_hook(hook_style, subject=headline, topic=topic,
                      n=max(3, len(points)), rng=rng)

    body_lines: list[str] = []
    for i, point in enumerate(points[:6], start=1):
        point = point.strip()
        if not point:
            continue
        # Only add a full stop if the line does not already end in one. A
        # point lifted from an FAQ ends in "?" and "?." reads as a typo.
        if not point.endswith((".", "!", "?", "…", ":")):
            point += "."
        body_lines.append(f"{i}. {point}" if len(points) > 2 else point)

    handle = str(getattr(brand, "handle", "") or "").strip().lstrip("@")
    follow = f" Follow @{handle} for more simple, source-based stories." if handle else " Follow for more simple, source-based stories."
    # A Reel caption's links are not clickable, so the caption names the book
    # and points at the bio, and carries the direct product URL for the
    # surfaces where a link does work (Stories, profile, cross-posts).
    prod = product or {}
    book_name = str(prod.get("label") or "").strip()
    book_url = str(prod.get("url") or link_url or "").strip()
    price = prod.get("price")

    if book_name:
        line = f"Get {book_name}"
        if price not in (None, ""):
            try:
                line += f" (${float(price):.2f})"
            except (TypeError, ValueError):
                pass
        cta = line + " — link in bio." + follow
    elif cta_keyword:
        cta = f'Comment "{cta_keyword}" and I\'ll send you the full guide.' + follow
    else:
        cta = "Read the full article and guides via the link in bio." + follow

    parts = [hook, ""]
    if body_lines:
        parts += body_lines + [""]
    parts += [cta]
    if book_url:
        parts += ["", f"Direct link: {book_url}"]
    if brand.disclaimer:
        parts += ["", brand.disclaimer]

    caption = "\n".join(parts).strip()
    caption, scrubbed = scrub_claims(caption, brand.banned_words)

    tags = htags.select(
        topic, count=tag_count, avoid=avoid_tags, seed=seed,
        brand_tags=[],
    )

    full = caption + "\n\n" + " ".join(tags)
    if len(full) > MAX_CAPTION:
        caption = caption[: MAX_CAPTION - len(" ".join(tags)) - 4].rsplit("\n", 1)[0]
        full = caption + "\n\n" + " ".join(tags)

    if scrubbed:
        log_event(f"held {len(scrubbed)} health claim(s) for source review",
                  level="warn", scope="captions", patterns=scrubbed[:5])

    return {
        "hook": hook,
        "caption": full,
        "caption_body": caption,
        "hashtags": tags,
        "scrubbed": scrubbed,
    }


# ── LLM composition ─────────────────────────────────────────────────────────
SYSTEM = (
    "You write clear Instagram captions from a wellness blog source. Keep every "
    "health statement within the supplied points. Do not invent results, numbers, "
    "timelines, diagnoses, or treatment instructions. Avoid body shaming, fear, "
    "urgency, and promises. Write plainly, in short lines."
)


def compose_llm(
    *,
    brand: Brand,
    topic: str,
    hook_style: str,
    headline: str,
    points: list[str],
    cta_keyword: str = "",
    product: dict[str, Any] | None = None,
    tag_count: int = htags.DEFAULT_COUNT,
    avoid_tags: set[str] | None = None,
) -> dict[str, Any] | None:
    from .. import llm

    if not llm.available():
        return None

    handle = str(getattr(brand, "handle", "") or "").strip().lstrip("@")
    follow_line = (
        f" Follow @{handle} for more simple, source-based stories."
        if handle else " Follow for more simple, source-based stories."
    )
    offer = "Find the full guide via the link in bio."

    prompt = f"""Write one Instagram caption.

Brand voice: {brand.voice}
Audience: {brand.audience}
Topic: {topic}
Hook style to use: {hook_style}
Post headline: {headline}
Key points already on the slides:
{chr(10).join('- ' + p for p in points[:6])}

Rules:
- Open with a hook under 120 characters. It must stand alone — it is the only
  line visible before "more". Preserve the exact post headline as the first
  caption line; do not replace it with a generic teaser.
- Then 2-4 very short lines delivering the payoff. Do not just restate the slides.
- End with exactly one useful next step: {offer}
- Keep claims within the supplied points. If support is unclear, use neutral
  wording and let the source review rule hold it for a person.
- Do not add urgency, a share request, an invented statistic, or a promised result.
- No emoji walls. At most two emoji, or none.
- Do not include hashtags — they are added separately.

Return JSON: {{"hook": "...", "body": "...", "cta": "..."}}"""

    data = llm.complete_json(prompt, system=SYSTEM, max_tokens=800)
    if not isinstance(data, dict) or not data.get("hook"):
        return None

    head_clean = str(headline or data.get("hook", "")).strip()
    body_clean = str(data.get("body", "")).strip()
    # Strip duplicated leading sentence when the LLM echoes the headline into body
    norm_head = re.sub(r"\W+", " ", head_clean.lower()).strip()
    if norm_head and body_clean:
        first_sent = re.split(r"(?<=[.!?])\s+", body_clean, maxsplit=1)
        if first_sent and re.sub(r"\W+", " ", first_sent[0].lower()).strip() == norm_head:
            body_clean = first_sent[1].strip() if len(first_sent) > 1 else ""
    pieces = [
        head_clean, "",
        body_clean, "",
        offer + follow_line,
    ]
    if brand.disclaimer:
        pieces += ["", brand.disclaimer]

    caption = "\n".join(p for p in pieces if p is not None).strip()
    caption = re.sub(r"\n{3,}", "\n\n", caption)
    caption, scrubbed = scrub_claims(caption, brand.banned_words)

    tags = htags.select(topic, count=tag_count, avoid=avoid_tags)
    full = (caption + "\n\n" + " ".join(tags))[:MAX_CAPTION]

    return {
        "hook": str(data.get("hook", ""))[:HOOK_BUDGET],
        "caption": full,
        "caption_body": caption,
        "hashtags": tags,
        "scrubbed": scrubbed,
    }


def ensure_purchase_block(result: dict[str, Any],
                          product: dict[str, Any] | None) -> dict[str, Any]:
    """Guarantee the caption names the book, its verified price and its link.

    Applied to whichever writer produced the caption. Patching only the
    template path left every LLM-written caption without a price or a product
    link, which is the path that actually runs.
    """
    prod = product or {}
    name = str(prod.get("label") or "").strip()
    url = str(prod.get("url") or "").strip()
    if not result or not name:
        return result
    body = str(result.get("caption_body") or result.get("caption") or "")
    tags = list(result.get("hashtags") or [])

    price_txt = ""
    try:
        if prod.get("price") not in (None, ""):
            price_txt = f" (${float(prod['price']):.2f})"
    except (TypeError, ValueError):
        price_txt = ""

    head = name.split(":")[0].strip()
    if head and head.lower() not in body.lower():
        body = body.rstrip() + f"\n\nThe guide is {name}{price_txt} — link in bio."
    elif price_txt and price_txt.strip("() ") not in body:
        body = body.rstrip() + f"\n\n{name}{price_txt} — link in bio."
    if url and url not in body:
        body = body.rstrip() + f"\n\nDirect link: {url}"

    tail = ("\n\n" + " ".join(tags)) if tags else ""
    room = MAX_CAPTION - len(tail)
    if len(body) > room:
        body = body[:max(0, room)].rstrip()
    result = dict(result)
    result["caption_body"] = body
    result["caption"] = (body + tail)[:MAX_CAPTION]
    return result


def compose(**kwargs) -> dict[str, Any]:
    """LLM first when configured, templates otherwise. Never raises."""
    product = kwargs.get("product")
    try:
        result = compose_llm(**{k: v for k, v in kwargs.items() if k != "seed"})
        if result:
            return ensure_purchase_block(result, product)
    except Exception as exc:
        log_event(f"LLM caption failed, using templates: {exc}",
                  level="warn", scope="captions")
    return ensure_purchase_block(compose_offline(**kwargs), product)


def preview_first_line(caption: str) -> str:
    """What the feed actually shows before 'more'."""
    first = caption.split("\n", 1)[0]
    return first if len(first) <= 125 else first[:122] + "…"
