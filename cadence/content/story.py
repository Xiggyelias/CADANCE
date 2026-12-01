"""Compact, source-led Reel scripts with a fulfilled hook and visible payoff."""
from __future__ import annotations

import random
import re
from typing import Any

from . import hooks as psych_hooks


_STYLE_LABELS = {
    "anticipation": "ONE SMALL STEP",
    "number": "THREE QUICK POINTS",
    "myth": "MYTH CHECK",
    "question": "A CLEAR ANSWER",
    "specificity": "ONE SPECIFIC POINT",
    "identity": "A FAMILIAR MOMENT",
    "plain": "THE USEFUL POINT",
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
    "mistake": "THE COMMON MISSTEP",
    "myth": "MYTH CHECK",
    "faq": "THE ANSWER",
    "faq_answer": "THE ANSWER",
    "stat": "THE SPECIFIC DETAIL",
    "step": "THE PRACTICAL STEP",
    "tip": "TRY THIS",
    "quote": "THE TAKEAWAY",
}


def _quality(atom: dict[str, Any]) -> float:
    try:
        return float(atom.get("quality") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _order_atoms(atoms: list[dict[str, Any]], hook_style: str) -> list[dict[str, Any]]:
    """Use one clear creative treatment while retaining complete source atoms."""
    body = []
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
        if (kind != "hook" and len(text.split()) >= minimum
                and not _PROMO_ONLY.search(text)
                and not _SERIES_MARKER.search(text)
                and fingerprint not in seen):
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
        "number": ("stat",),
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
    return ordered[:3]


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
    """Make a 4-beat Reel: clear hook, two source beats, useful final payoff.

    Voiceover uses the source atoms themselves. It does not invent a dramatic
    health outcome or add a spoken product pitch. The final visual and caption
    can still show the matching guide offer.
    """
    del article_excerpt, prefer_article_variation
    if hook_style not in psych_hooks.styles():
        hook_style = "specificity"
    ordered = _order_atoms(atoms, hook_style)
    if len(ordered) < 2:
        return []

    # Lead with the point a viewer can use, never with a series name or blog
    # category. The title remains metadata; it is not the Reel's opening.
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
        # A question earns attention only when its answer is actually delivered.
        # Question treatment answers immediately; anticipation holds it to the
        # final beat, still within this Reel.
        story_atoms = ([*supporting, answer_atom] if hook_style == "anticipation"
                       else [answer_atom, *supporting])
        if not supporting:
            return []
    elif hook_style == "identity":
        primary = next((a for a in ordered if a.get("kind") == "mistake"), None)
        if not primary:
            return []
    if hook_style == "myth":
        primary = next((a for a in ordered if a.get("kind") == "myth"), primary)
    elif hook_style == "specificity":
        primary = next((a for a in ordered if a.get("kind") in ("stat", "step", "tip")), primary)
    if hook_style not in ("question", "anticipation"):
        # The source point on the cover is the hook, not a second body slide.
        story_atoms = [a for a in ordered if a is not primary]
    if len(story_atoms) < 2:
        return []
    source_title = str(article_title or "").strip()
    if _SERIES_MARKER.search(source_title) or _PROMO_ONLY.search(source_title):
        source_title = ""
    payoff_is_action = bool(story_atoms and story_atoms[-1].get("kind") in ("tip", "step"))
    effective_style = hook_style if hook_style in psych_hooks.styles() else "specificity"
    if hook_style in ("anticipation", "number") and not ordered:
        effective_style = "plain"
    payoff_word = "step" if payoff_is_action else "detail"

    hook = psych_hooks.build(
        effective_style,
        topic=topic,
        subject=str(primary.get("text") or ""),
        n_points=max(1, len(story_atoms)),
        payoff_word=payoff_word,
        payoff_text=str(story_atoms[-1].get("text") or ""),
        rng=random.Random(f"{seed_idx}:{source_title}"),
        avoid=avoid,
    )
    if not hook or not psych_hooks.first_frame_ok(hook)[0]:
        if hook_style != "plain":
            return []
        hook = psych_hooks._source_line(str(primary.get("text") or ""))
    if not hook or not psych_hooks.first_frame_ok(hook)[0]:
        return []

    label = str(topic or "wellbeing").replace("_", " ").upper()
    if hook_style == "number":
        label = f"{len(story_atoms) + 1} QUICK POINTS · {label}"
    elif hook_style == "identity":
        label = f"A FAMILIAR PATTERN · {label}"
    slides: list[dict[str, Any]] = [{
        "type": "cover",
        "text": hook,
        "support": source_title if source_title and source_title.lower() != hook.lower() else "",
        "kicker": label,
        "chapter": label,
        "voiceover": hook,
        "creative_strategy": effective_style,
        "promised_payoff_kind": "action" if payoff_is_action else "detail",
    }]

    for idx, atom in enumerate(story_atoms):
        kind = str(atom.get("kind") or "quote")
        final = idx == len(story_atoms) - 1
        slide_label = (
            "THE ANSWER" if kind == "faq_answer"
            else ("TRY THIS SMALL STEP" if payoff_is_action else "THE KEY DETAIL")
            if hook_style in ("anticipation", "number") and final
            else _KIND_LABELS.get(kind, "THE DETAIL")
        )
        text = str(atom.get("text") or "").strip()
        support = str(atom.get("support") or "").strip()
        slides.append({
            "type": "cta" if final else "body",
            "index": idx + 1,
            "label": slide_label,
            "text": text,
            "support": support[:220],
            # Keep the middle of a Reel visual: the text remains on screen,
            # while the narrator saves speech for the final payoff.
            "voiceover": text if final or (
                hook_style == "question" and kind == "faq_answer"
            ) else "",
            "source_kind": kind,
            "source_quality": _quality(atom),
            "creative_strategy": hook_style,
            "product": product if final else None,
            "keyword": keyword if final else "",
        })

    return slides
