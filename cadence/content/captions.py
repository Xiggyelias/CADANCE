"""Caption generation.

Caption architecture, in the order the reader meets it:

  1. HOOK          — the first ~125 characters, the only part visible before
                     "more". Everything depends on this line.
  2. PAYOFF        — 2-4 short lines that deliver what the hook promised.
                     Short lines, because the feed is read on a phone.
  3. SEND PROMPT   — an explicit reason to forward the post. Mosseri has named
                     sends-per-reach as a top ranking signal and it is the one
                     most tied to reaching non-followers, so it gets its own
                     line rather than being folded into a generic CTA.
  4. CONVERSION    — exactly one ask: comment a keyword, or the bio link.
                     Two asks halve both.
  5. DISCLAIMER    — non-negotiable on health content.
  6. HASHTAGS      — a small laddered set (see hashtags.py).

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
        "Ever wondered this: {subject}?",
        "Quick question: {subject}?",
    ],
    "mistake": [
        "The {topic_word} mistake almost everyone makes:",
        "If you're doing this, stop.",
        "This one habit is quietly undoing your {topic_word} routine.",
    ],
    "myth": [
        "This {topic_word} advice is everywhere. It's also wrong.",
        "Let's kill a myth.",
        "Most people believe this. The evidence doesn't.",
    ],
    "number": [
        "{n} things I wish I'd known about {topic_word}.",
        "{n} small changes that actually hold up.",
        "Read this in {n} steps.",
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

# Sends-per-reach is the signal most tied to reaching non-followers, so the
# send line is engineered rather than decorative. The ones that work name a
# *specific person* the reader can picture — "someone who'd find this useful"
# names nobody and gets forwarded to nobody.
SEND_PROMPTS = [
    "Send this to the person who keeps asking you about {topic_word}.",
    "Someone in your phone is getting {topic_word} wrong this exact way. Send it.",
    "Tag the friend who swears by the opposite.",
    "Forward this to whoever told you {wrong_belief}.",
    "If you've had this argument with someone, send them the receipts.",
]

# Topic-specific, because a generic send line is a generic result.
SEND_BY_TOPIC = {
    "skincare": [
        "Send this to whoever's been scrubbing their face raw.",
        "Tag the friend with fourteen serums and no barrier.",
    ],
    "weight_loss": [
        "Send this to anyone still eating 1,200 calories and wondering why they're tired.",
        "Tag someone who needs to hear that slower is working.",
    ],
    "nutrition": [
        "Send this to whoever says they 'don't have time to cook'.",
        "Tag the person whose lunch is a coffee.",
    ],
    "fitness": [
        "Send this to your gym friend who skips the warm-up.",
        "Tag whoever's been training through a niggle.",
    ],
    "energy": [
        "Send this to the friend who's tired every single afternoon.",
        "Tag someone who thinks more coffee is the fix.",
    ],
    "wellbeing": [
        "Send this to someone trying to fix everything at once.",
        "Tag the friend who needs permission to start smaller.",
    ],
}

SAVE_PROMPTS = [
    "Save it so you've got it when you need it.",
    "Worth saving — you'll want the list later.",
    "Bookmark this one for the next time you're second-guessing.",
]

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
# Health content carries real risk, for the reader and for the account.
# Instagram restricts miracle-cure and body-shaming claims, and these phrasings
# are also what gets wellness accounts reported.
CLAIM_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bcures?\b", re.I), "helps with"),
    (re.compile(r"\bmiracle\b", re.I), "useful"),
    (re.compile(r"\bguaranteed?\b", re.I), "likely"),
    (re.compile(r"\bmelts? (?:away )?fat\b", re.I), "supports fat loss"),
    (re.compile(r"\bdetox(?:es|ing)? your body\b", re.I), "supports your body"),
    (re.compile(r"\bovernight results?\b", re.I), "early changes"),
    (re.compile(r"\binstantly\b", re.I), "quickly"),
    (re.compile(r"\bdoctors hate\b", re.I), "doctors discuss"),
    (re.compile(r"\b100% effective\b", re.I), "well supported"),
    (re.compile(r"\bnever fails?\b", re.I), "reliable"),
]


def scrub_claims(text: str, extra_banned: list[str] | None = None) -> tuple[str, list[str]]:
    """Soften unsupportable health claims. Returns (clean_text, what_changed)."""
    changed: list[str] = []
    for pattern, replacement in CLAIM_PATTERNS:
        if pattern.search(text):
            changed.append(pattern.pattern)
            text = pattern.sub(replacement, text)
    for word in (extra_banned or []):
        if word and word.lower() in text.lower():
            changed.append(word)
            text = re.sub(re.escape(word), "", text, flags=re.I)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip(), changed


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
    rng = rng or random.Random()
    subject_clean = subject.rstrip("?.! ")
    contrast = _split_contrast(subject_clean)

    # A template that needs something the subject doesn't have produces
    # nonsense, so fall back rather than force it.
    if style == "contrast" and not contrast:
        style = rng.choice(("mistake", "plain", "number"))
    if style == "question" and not _reads_as_question(subject_clean):
        # "Simple Habits That Support a Healthy Heart Every Day?" is not a
        # question, it is a statement with a question mark bolted on.
        style = rng.choice(("plain", "mistake"))

    templates = HOOKS.get(style) or HOOKS["plain"]
    tpl = rng.choice(templates)
    wrong, right = contrast or ("", "")
    hook = tpl.format(
        subject=subject_clean,
        topic_word=_topic_word(topic),
        n=n,
        wrong=wrong,
        right=right,
    )
    hook = re.sub(r"\s{2,}", " ", hook).strip()
    hook = re.sub(r"\?{2,}", "?", hook)      # "…difference??" from a title that already asked
    if len(hook) > HOOK_BUDGET:
        hook = hook[: HOOK_BUDGET - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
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
    tw = _topic_word(topic)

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

    # Prefer a topic-specific send line; they name a person the reader can
    # actually picture, which is the whole mechanism.
    specific = SEND_BY_TOPIC.get(topic)
    if specific and rng.random() < 0.7:
        send_line = rng.choice(specific)
    else:
        contrast = _split_contrast(headline)
        send_line = rng.choice(SEND_PROMPTS).format(
            topic_word=tw,
            wrong_belief=(contrast[0].lower()[:50] if contrast else "the opposite"),
        )
    save_line = rng.choice(SAVE_PROMPTS)

    if cta_keyword:
        cta = (
            f"Comment “{cta_keyword}” and I'll send you the full write-up."
        )
    elif product and product.get("label"):
        price = product.get("price")
        price_s = f" (${price:.2f})".rstrip("0").rstrip(".") if price else ""
        cta = f"The full guide — {product['label']}{price_s} — is linked in my bio."
    elif link_url:
        cta = "Full write-up is linked in my bio."
    else:
        cta = "More on the blog — link in bio."

    parts = [hook, ""]
    if body_lines:
        parts += body_lines + [""]
    parts += [rng.choice([send_line, save_line]), "", cta]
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
        log_event(f"softened {len(scrubbed)} health claim(s) in caption",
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
    "You write Instagram captions for a wellness blog. You are careful with "
    "health claims: you never promise cures, guaranteed outcomes, or specific "
    "timelines, and you never shame a reader's body. You write plainly, in "
    "short lines, with no emoji walls and no hashtag stuffing."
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

    offer = ""
    if cta_keyword:
        offer = f'Ask the reader to comment the exact word "{cta_keyword}".'
    elif product:
        offer = (
            f"Point to the bio link for: {product.get('label','the guide')}"
            + (f" (${product.get('price')})" if product.get("price") else "")
        )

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
  line visible before "more".
- Then 2-4 very short lines delivering the payoff. Do not just restate the slides.
- Then exactly one line that gives a concrete reason to SEND the post to a
  specific person.
- Then exactly one call to action: {offer or 'point to the bio link'}
- No health claims that are not already in the key points. No cures, no
  guarantees, no timelines.
- No emoji walls. At most two emoji, or none.
- Do not include hashtags — they are added separately.

Return JSON: {{"hook": "...", "body": "...", "send_line": "...", "cta": "..."}}"""

    data = llm.complete_json(prompt, system=SYSTEM, max_tokens=800)
    if not isinstance(data, dict) or not data.get("hook"):
        return None

    pieces = [
        str(data.get("hook", "")).strip(), "",
        str(data.get("body", "")).strip(), "",
        str(data.get("send_line", "")).strip(), "",
        str(data.get("cta", "")).strip(),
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


def compose(**kwargs) -> dict[str, Any]:
    """LLM first when configured, templates otherwise. Never raises."""
    try:
        result = compose_llm(**{k: v for k, v in kwargs.items() if k != "seed"})
        if result:
            return result
    except Exception as exc:
        log_event(f"LLM caption failed, using templates: {exc}",
                  level="warn", scope="captions")
    return compose_offline(**kwargs)


def preview_first_line(caption: str) -> str:
    """What the feed actually shows before 'more'."""
    first = caption.split("\n", 1)[0]
    return first if len(first) <= 125 else first[:122] + "…"
