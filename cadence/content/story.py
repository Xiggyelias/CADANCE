"""Structured, continuous 4-beat storytelling Reels grounded in source atoms."""
from __future__ import annotations

import random
import re
from typing import Any

from . import hooks as psych_hooks


_STYLE_LABELS = {
    "anticipation": "PAYOFF REVEAL",
    "number": "THREE KEY SHIFTS",
    "myth": "MYTH VS REALITY",
    "question": "ASKED & ANSWERED",
    "specificity": "ONE CLEAR SHIFT",
    "identity": "THE DAILY PATTERN",
    "plain": "THE PRACTICAL MOVE",
}

_PROMO_ONLY = re.compile(
    r"(?i)\b(link in bio|fuller? blueprint|full guide|chapter\s+(?:one|two|three|\d+)|"
    r"follow for (?:part|episode|the next)|comment [\"'“]?\w+|buy now|shop now)\b"
)
_SERIES_MARKER = re.compile(
    r"(?i)(?:\b(?:part|episode|chapter)\s*#?\s*\d+\s*(?:of|/)\s*\d+\b|"
    r"(?:^|[:–—-])\s*\d+\s*(?:of|/)\s*\d+\b)"
)

_KIND_LABELS = {
    "mistake": "THE COMMON TRAP",
    "myth": "WHAT HAPPENS",
    "faq": "THE QUESTION",
    "faq_answer": "THE REAL ANSWER",
    "stat": "BY THE NUMBERS",
    "step": "THE CLEAN MOVE",
    "tip": "TRY THIS TODAY",
    "quote": "KEY TAKEAWAY",
}

_DANGLING_TAIL = frozenset({
    "a", "an", "and", "or", "but", "the", "to", "for", "of", "in", "on", "with",
    "when", "where", "while", "before", "after", "that", "which", "as", "by",
    "if", "your", "my", "our", "their", "its", "his", "her", "this", "these",
    "those", "is", "are", "was", "were", "can", "will", "could", "should",
    "would", "from", "into", "about", "so", "than", "unless", "until", "because",
    "without", "beyond", "against", "through", "at", "by", "per", "via", "upon",
    "around", "toward", "towards",
    "very", "stronger", "regular", "balanced", "better", "bigger", "smaller",
    "next", "first", "last", "same", "every", "other", "more", "less", "only",
    "even", "just", "real", "most", "daily", "own", "simple", "easy", "clean",
    "steady", "full", "triggers", "keeps", "makes", "causes", "stops", "builds",
    "turns", "helps", "feels",
})

_TOPIC_NOUN = {
    "skincare": "skin barrier",
    "weight_loss": "fat loss",
    "nutrition": "daily energy",
    "fitness": "training week",
    "energy": "afternoon focus",
    "wellbeing": "daily routine",
    "general": "daily health",
}

_BEAT1_LEADS = {
    "myth": "Here is what actually happens.",
    "identity": "You see the pattern right here.",
    "question": "Look closer at what causes it.",
    "anticipation": "Most people miss this detail first.",
    "number": "Step one starts right here.",
    "specificity": "Look at why this shifts things.",
    "plain": "Here is the catch underneath.",
}

_BEAT2_LEADS = {
    "myth": "Swap that habit with this:",
    "identity": "Make this quick adjustment instead:",
    "question": "Here is the clean answer:",
    "anticipation": "Here is the shift that works:",
    "number": "Next, lock in step two:",
    "specificity": "Turn that into this move:",
    "plain": "Apply this simple shift today:",
}


def _quality(atom: dict[str, Any]) -> float:
    try:
        return float(atom.get("quality") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _short_clause(text: str, *, max_words: int = 12, punctuate: bool = True, grace: int = 2) -> str:
    """Trim source text cleanly at a natural boundary without dangling endings."""
    clean = " ".join(str(text or "").replace("\u00a0", " ").replace("…", " ").split())
    if not clean:
        return ""
    first_sent = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)[0].strip()
    candidate = first_sent or clean
    words = candidate.split()
    # Keep whole sentences that are only 1-2 words above budget instead of
    # chopping the final noun/verb off a complete thought.
    if len(words) > max_words + grace:
        # Prefer breaking at punctuation or a natural clause connector within budget.
        for sep in (", ", "; ", " — ", " - ", " so ", " because ", " while ", " when ", " without ", " unless ", " before ", " after ", " at your ", " for your ", " in your "):
            idx = candidate.find(sep)
            if 0 < idx:
                head = candidate[:idx].strip()
                if 4 <= len(head.split()) <= max_words:
                    words = head.split()
                    break
        if len(words) > max_words:
            words = words[:max_words]
    while len(words) > 3 and words[-1].lower().strip(".,;:-—!?") in _DANGLING_TAIL:
        words.pop()
    out = " ".join(words).rstrip(" ,;:-—")
    if punctuate and out and not out.endswith((".", "!", "?")):
        out += "."
    return out


def _extract_stat_badge(atoms: list[dict[str, Any]]) -> str:
    """Pull a genuine source number/timeframe if present; return '' if none."""
    for a in atoms:
        txt = str(a.get("text") or "")
        m = re.search(
            r"\b(\d+(?:[–-]\d+)?\s?(?:%|days?|weeks?|hours?|mins?|minutes?|reps?|times?|g|grams?|liters?))\b",
            txt,
            re.I,
        )
        if m:
            return m.group(1).upper()
    return ""


def _chip_phrase(text: str, fallback: str) -> str:
    """Concise 2-4 word visual chip derived directly from source text."""
    trimmed = _short_clause(text, max_words=4, punctuate=False)
    if len(trimmed.split()) >= 2:
        return trimmed
    return fallback


def _spoken_beat(text: str, lead: str = "", *, max_words: int = 14) -> str:
    """Build crisp spoken voiceover for a scene (never blank silence)."""
    core = _short_clause(text, max_words=max_words, punctuate=True)
    if not core:
        return ""
    if lead and len((lead + " " + core).split()) <= 18:
        return f"{lead} [pause] {core}"
    return core


def _order_atoms(atoms: list[dict[str, Any]], hook_style: str) -> list[dict[str, Any]]:
    """Order cohesive atoms cleanly from tension/myth/question to actionable payoff."""
    body: list[dict[str, Any]] = []
    seen: set[str] = set()
    for atom in atoms:
        text = str(atom.get("text") or "").strip()
        kind = str(atom.get("kind") or "")
        if kind == "faq" and hook_style not in ("question", "anticipation"):
            text = str(atom.get("support") or "").strip()
            if not text:
                continue
            atom = {**atom, "kind": "faq_answer", "text": text, "support": ""}
            kind = "faq_answer"
        minimum = 4 if kind in ("faq", "faq_answer", "step", "tip") else 6
        fingerprint = psych_hooks._norm(text)
        if (
            kind != "hook"
            and len(text.split()) >= minimum
            and not _PROMO_ONLY.search(text)
            and not _SERIES_MARKER.search(text)
            and fingerprint not in seen
        ):
            body.append(atom)
            seen.add(fingerprint)
    if not body:
        return []

    def first_of(*kinds: str) -> dict[str, Any] | None:
        return max((a for a in body if a.get("kind") in kinds), key=_quality, default=None)

    lead_kind = {
        "myth": ("myth",),
        "question": ("faq",),
        "specificity": ("stat", "step"),
        "number": ("stat", "tip", "step"),
        "identity": ("mistake",),
    }.get(hook_style, ())
    lead = first_of(*lead_kind) if lead_kind else None
    ordered = ([lead] if lead else []) + [a for a in body if a is not lead]

    if hook_style in ("question", "anticipation"):
        lead = first_of("faq")
        ordered = ([lead] if lead else []) + [a for a in body if a is not lead]
    elif hook_style in ("anticipation", "number"):
        payoff = first_of("tip", "step") or max(body, key=_quality)
        ordered = [a for a in ordered if a is not payoff] + [payoff]
    elif hook_style == "plain":
        ordered.sort(key=_quality, reverse=True)
    return ordered[:4]


def _loop_closing_vo(
    payoff_text: str,
    *,
    topic: str,
    product: dict[str, Any] | None,
    keyword: str,
    rng: random.Random,
) -> str:
    """Close Scene 3 naturally so it loops smoothly back to Beat 1 without bloat."""
    payoff_short = _short_clause(payoff_text, max_words=10, punctuate=True)
    noun = _TOPIC_NOUN.get(topic, "daily routine")
    if keyword and product:
        invites = (
            f"Keep that {noun} rhythm simple. [pause] Comment {keyword}, and I'll send the full guide.",
            f"{payoff_short} [pause] Comment {keyword}, and I'll send your full checklist.",
        )
        return rng.choice(invites)
    closers = (
        f"{payoff_short} [pause] Save this so your next week starts smoother.",
        f"Make that one {noun} shift steady. [pause] Keep this saved for tomorrow.",
    )
    return rng.choice(closers)


def craft_reel_story(
    *,
    topic: str,
    article_title: str,
    article_excerpt: str = "",
    atoms: list[dict[str, Any]],
    product: dict[str, Any] | None = None,
    keyword: str = "",
    seed_idx: int = 0,
    prefer_article_variation: bool = True,
    hook_style: str = "plain",
    avoid: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build a structured 4-scene continuous story Reel grounded in article atoms.

    Every beat carries crisp on-screen visual hierarchy AND spoken narration
    so there are zero dead-air gaps, zero scattered random clips, and zero
    hallucinated health promises.
    """
    del article_excerpt, prefer_article_variation
    if hook_style not in psych_hooks.styles():
        hook_style = "specificity"
    ordered = _order_atoms(atoms, hook_style)
    if len(ordered) < 2:
        return []

    primary = ordered[0]
    story_atoms = ordered
    if hook_style in ("question", "anticipation"):
        faq = next((a for a in ordered if a.get("kind") == "faq"), None)
        answer = str((faq or {}).get("support") or "").strip()
        if not faq or not psych_hooks.is_source_question(str(faq.get("text") or "")) or len(answer.split()) < 5:
            return []
        primary = faq
        answer_norm = psych_hooks._norm(answer)
        supporting = [
            a for a in ordered
            if a is not faq and a.get("kind") != "faq"
            and psych_hooks._norm(str(a.get("text") or "")) not in answer_norm
            and answer_norm not in psych_hooks._norm(str(a.get("text") or ""))
        ][:2]
        answer_atom = {**faq, "kind": "faq_answer", "text": answer, "support": ""}
        if not supporting:
            return []
        story_atoms = (
            [*supporting, answer_atom] if hook_style == "anticipation"
            else [answer_atom, *supporting]
        )
    elif hook_style == "identity":
        primary = next((a for a in ordered if a.get("kind") == "mistake"), None)
        if not primary:
            return []
    elif hook_style == "myth":
        primary = next((a for a in ordered if a.get("kind") == "myth"), primary)
    elif hook_style == "specificity":
        primary = next((a for a in ordered if a.get("kind") in ("stat", "step", "tip")), primary)

    if hook_style not in ("question", "anticipation"):
        story_atoms = [a for a in ordered if a is not primary]
    if len(story_atoms) < 2:
        return []

    # Arrange cleanly into 3 post-hook story beats matching Scenes 1, 2, 3 of HyperFrames.
    # When 2 distinct body atoms are available, beat 3 spotlights the practical takeaway.
    if len(story_atoms) >= 3:
        b1_atom, b2_atom, b3_atom = story_atoms[0], story_atoms[1], story_atoms[2]
    else:
        b1_atom, b2_atom = story_atoms[0], story_atoms[1]
        b2_sents = re.split(r"(?<=[.!?])\s+", str(b2_atom.get("text") or "").strip())
        if len(b2_sents) >= 2 and len(b2_sents[1].split()) >= 5:
            b3_text_fallback = b2_sents[1].strip()
        else:
            topic_noun = _TOPIC_NOUN.get(topic, "daily routine")
            b3_text_fallback = (
                f"Repeat this {topic_noun} shift consistently so the payoff holds."
            )
        b3_atom = {**b2_atom, "kind": "step", "text": b3_text_fallback}

    source_title = str(article_title or "").strip()
    if _SERIES_MARKER.search(source_title) or _PROMO_ONLY.search(source_title):
        source_title = ""

    rng = random.Random(f"{seed_idx}:{source_title}:{hook_style}")
    payoff_is_action = bool(b3_atom.get("kind") in ("tip", "step"))
    effective_style = hook_style if hook_style in psych_hooks.styles() else "specificity"
    payoff_word = "step" if payoff_is_action else "detail"

    raw_subject = " ".join(str(primary.get("text") or "").split())
    first_sent = re.split(r"(?<=[.!?])\s+", raw_subject, maxsplit=1)[0].strip() if raw_subject else ""
    hook_subject = raw_subject
    if first_sent and len(first_sent) <= psych_hooks.MAX_HOOK_CHARS - 2 and len(first_sent.split()) <= 14:
        hook_subject = first_sent
    else:
        # Fit longer blog sentences cleanly inside the 3s visual cover budget before
        # psych_hooks runs, rather than dropping rich articles silently.
        for mw in (13, 12, 11, 10, 9, 8):
            cand = _short_clause(raw_subject, max_words=mw, punctuate=True, grace=0)
            if cand and len(cand) <= psych_hooks.MAX_HOOK_CHARS - 2:
                hook_subject = cand
                break

    hook = psych_hooks.build(
        effective_style,
        topic=topic,
        subject=hook_subject,
        n_points=3,
        payoff_word=payoff_word,
        payoff_text=str(b3_atom.get("text") or ""),
        rng=rng,
        avoid=avoid,
    )
    if not hook or not psych_hooks.first_frame_ok(hook)[0]:
        fallback_line = psych_hooks._source_line(hook_subject)
        if fallback_line and psych_hooks.first_frame_ok(fallback_line)[0]:
            hook = fallback_line
        elif hook_style != "plain":
            return []
        else:
            hook = fallback_line
    if not hook or not psych_hooks.first_frame_ok(hook)[0]:
        return []

    topic_label = str(topic or "wellbeing").replace("_", " ").upper()
    style_title = _STYLE_LABELS.get(hook_style, "THE USEFUL SHIFT")
    header_kicker = f"{style_title} · {topic_label}"

    b1_text = str(b1_atom.get("text") or "").strip()
    b2_text = str(b2_atom.get("text") or "").strip()
    b3_text = str(b3_atom.get("text") or "").strip()

    b1_head = _short_clause(b1_text, max_words=10, punctuate=False)
    b2_head = _short_clause(b2_text, max_words=10, punctuate=False)
    b3_head = _short_clause(b3_text, max_words=10, punctuate=False)
    topic_noun = _TOPIC_NOUN.get(topic, "daily routine")
    s1_head = b1_head or "Spot the hidden habit"
    s2_head = b2_head or "Make this simple swap"
    if not b3_head or psych_hooks._norm(b3_head) == psych_hooks._norm(s2_head):
        s3_head = "Lock the rhythm in"
        s3_body = f"Repeat this {topic_noun} shift daily so results stick"
    else:
        s3_head = b3_head
        s3_body = _short_clause(b3_text, max_words=10, punctuate=False)

    stat_badge = _extract_stat_badge([primary, b1_atom, b2_atom, b3_atom])
    visual_spec = {
        "arc_style": hook_style,
        "time_a": "01 · THE CATCH" if hook_style in ("myth", "identity") else "01 · STEP ONE",
        "time_b": "02 · THE SHIFT" if hook_style in ("myth", "identity") else "02 · NEXT MOVE",
        "bottle_note": _short_clause(b1_text, max_words=8, punctuate=True),
        "margin_quote": _short_clause(b2_text or b3_text, max_words=11, punctuate=False),
        "chips": [
            _chip_phrase(b1_text, _KIND_LABELS.get(str(b1_atom.get("kind") or ""), "KEY INSIGHT")),
            _chip_phrase(b2_text, _KIND_LABELS.get(str(b2_atom.get("kind") or ""), "DAILY SHIFT")),
        ],
        "step_cards": [
            ("01", s1_head, _short_clause(b1_text, max_words=10, punctuate=False)),
            ("02", s2_head, _short_clause(b2_text, max_words=10, punctuate=False)),
            ("03", s3_head, s3_body),
        ],
        "hero_stat": stat_badge or topic_label,
    }

    if hook_style in ("question", "anticipation"):
        hook_vo = f"{hook} [pause] {rng.choice(('Here is what most routines miss.', 'Let us break it down simply.'))}"
    elif hook_style == "myth":
        hook_vo = f"{hook} [pause] Let's look at why this quietly backfires."
    elif hook_style == "identity":
        hook_vo = f"{hook} [pause] Most people repeat this without noticing."
    else:
        hook_vo = f"{hook} [pause] This small change makes all the difference."
    hook_vo = _short_clause(hook_vo.replace(" [pause] ", " "), max_words=16, punctuate=True)
    # Keep natural pause cadence inside Beat 0
    if "[pause]" not in hook_vo and len(hook.split()) <= 10:
        tail_bridge = {
            "question": "Here is what actually works.",
            "anticipation": "Wait for the third shift.",
            "myth": "Here is what really happens.",
            "identity": "See how simple this fix feels.",
            "number": "Start with move number one.",
        }.get(hook_style, "Look at how cleanly this shifts.")
        hook_vo = f"{hook} [pause] {tail_bridge}"

    vo_1 = _spoken_beat(b1_text, _BEAT1_LEADS.get(hook_style, ""), max_words=13)
    vo_2 = _spoken_beat(b2_text, _BEAT2_LEADS.get(hook_style, ""), max_words=13)
    vo_3 = _loop_closing_vo(b3_text, topic=topic, product=product, keyword=keyword, rng=rng)

    slides: list[dict[str, Any]] = [
        {
            "type": "cover",
            "text": hook,
            "support": b1_head or (source_title if source_title.lower() != hook.lower() else ""),
            "kicker": header_kicker,
            "chapter": header_kicker,
            "voiceover": hook_vo,
            "creative_strategy": effective_style,
            "promised_payoff_kind": "action" if payoff_is_action else "detail",
            "visual_spec": visual_spec,
        },
        {
            "type": "body",
            "index": 1,
            "label": "STEP 01" if hook_style == "number" else _KIND_LABELS.get(str(b1_atom.get("kind") or ""), "THE INSIGHT"),
            "text": b1_text,
            "support": b1_head,
            "voiceover": vo_1,
            "source_kind": str(b1_atom.get("kind") or "quote"),
            "source_quality": _quality(b1_atom),
            "creative_strategy": hook_style,
            "product": None,
            "keyword": "",
        },
        {
            "type": "body",
            "index": 2,
            "label": "STEP 02" if hook_style == "number" else _KIND_LABELS.get(str(b2_atom.get("kind") or ""), "THE SHIFT"),
            "text": b2_text,
            "support": b2_head,
            "voiceover": vo_2,
            "source_kind": str(b2_atom.get("kind") or "tip"),
            "source_quality": _quality(b2_atom),
            "creative_strategy": hook_style,
            "product": None,
            "keyword": "",
        },
        {
            "type": "cta",
            "index": 3,
            "label": (
                "THE ANSWER" if str(b3_atom.get("kind") or "") == "faq_answer"
                else ("YOUR NEXT MOVE" if payoff_is_action else "KEY TAKEAWAY")
            ),
            "text": b3_text,
            "support": b3_head,
            "voiceover": vo_3,
            "source_kind": str(b3_atom.get("kind") or "tip"),
            "source_quality": _quality(b3_atom),
            "creative_strategy": hook_style,
            "product": product,
            "keyword": keyword,
        },
    ]
    return slides
