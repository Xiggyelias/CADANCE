"""Structured, continuous 4-beat storytelling Reels grounded in source atoms."""
from __future__ import annotations

import random
import re
from typing import Any

from . import hooks as psych_hooks
from ..db import log_event


# What goes on frame one is a category the viewer recognises, never this
# codebase's name for a template. "PAYOFF REVEAL · WELLBEING" was shipping on
# finished Reels: the left half is internal jargon that means nothing to anyone
# outside this repository, and it reads as a machine talking to itself.
#
# "THREE KEY SHIFTS" was worse than jargon. It promised a count on frame one
# that the body had no obligation to deliver, so a Reel could open by claiming
# three shifts and then give two and a filler line. A viewer who was told to
# wait for the third thing and never gets it does not forgive it — that is the
# break that turns a watch into a swipe.
_TOPIC_TAGS = {
    "skincare": "SKINCARE",
    "weight_loss": "WEIGHT LOSS",
    "nutrition": "NUTRITION",
    "fitness": "FITNESS",
    "energy": "ENERGY",
    "wellbeing": "WELLBEING",
    "general": "HEALTH",
}

_PROMO_ONLY = re.compile(
    r"(?i)\b(link in bio|fuller? blueprint|full guide|chapter\s+(?:one|two|three|\d+)|"
    r"follow for (?:part|episode|the next)|comment [\"'“]?\w+|buy now|shop now)\b"
)
_SERIES_MARKER = re.compile(
    r"(?i)(?:\b(?:part|episode|chapter)\s*#?\s*\d+\s*(?:of|/)\s*\d+\b|"
    r"(?:^|[:–—-])\s*\d+\s*(?:of|/)\s*\d+\b)"
)
_FRAGMENT_START = re.compile(
    r"(?i)(?:^(?:activities|examples|options|things|foods|items)\s+like\b|"
    r"^(?:if|unless|although|though)\b[^,]+[.!?]?$|"
    r"^(?:finally|moreover|furthermore|additionally|secondly|thirdly|meanwhile|however|therefore|consequently),?\s+)"
)
_FINITE_VERB = re.compile(
    r"(?i)\b(is|are|was|were|be|been|being|do|does|did|can|could|will|would|"
    r"should|may|might|must|have|has|had|helps?|keeps?|makes?|builds?|triggers?|"
    r"stops?|starts?|lowers?|raises?|improves?|reduces?|protects?|supports?|"
    r"burns?|gives?|takes?|needs?|feels?|works?|shows?|means?|matters?|holds?|"
    r"restores?|absorbs?|clears?|avoids?|adds?|drinks?|eats?|sleeps?|walks?|moves?)\b"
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
    "turns", "helps", "feels", "consistent", "healthy", "essential", "effective",
    "proper", "specific", "excess", "chronic", "processed", "sudden", "gradual",
    "sharp", "mild", "severe", "moderate", "intense", "mental", "physical",
    "emotional", "overall", "adequate", "sufficient", "optimal",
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
    "anticipation": "Look closely at what shifts:",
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


_DANGLING_ANSWER = re.compile(
    r"(?i)^(?:yes|no|yep|nope|absolutely|definitely|not really|it depends)\s*[,:-]+\s*")


def _standalone(text: str) -> str:
    """Drop a bare Yes/No opener when the question is not on screen.

    FAQ atoms store some answers whole, so a beat can arrive reading "No,
    visual guidelines like using your hand to estimate portions...". The
    viewer never saw the question, so the line opens by answering nothing.
    Removing the affirmative leaves the sentence that was always the point.
    """
    clean = " ".join(str(text or "").split())
    stripped = _DANGLING_ANSWER.sub("", clean, count=1)
    if not stripped or stripped == clean:
        return clean
    return stripped[0].upper() + stripped[1:]


def _beat_support(atom: dict[str, Any], beat_text: str, *, max_words: int = 12) -> str:
    """The atom's own support line, or nothing.

    Every beat used to put `_short_clause(text)` here, which is a truncated
    prefix of the line already on screen: the viewer read the same sentence
    twice, once whole and once cut off, and the Reel went flat. Atoms carry
    their own `support` - for an FAQ atom the text is the question and the
    support is the answer - so that is the second line, and when there is no
    distinct one the beat shows nothing rather than an echo.
    """
    extra = " ".join(str(atom.get("support") or "").split())
    if not extra:
        return ""
    body = psych_hooks._norm(beat_text)
    cand = psych_hooks._norm(extra)
    if not cand or cand == body or cand in body or body.startswith(cand):
        return ""
    return _short_clause(extra, max_words=max_words, punctuate=True)


def _beat_voice(atom: dict[str, Any], beat_text: str, *, max_words: int = 13) -> str:
    """What the beat says out loud.

    A question read aloud over the same question on screen answers nothing, so
    when the atom holds the answer in its support the narration speaks that and
    lets the screen keep the question. Otherwise it narrates the text as before.
    """
    extra = " ".join(str(atom.get("support") or "").split())
    if extra and beat_text.rstrip().endswith("?"):
        return _spoken_beat(extra, max_words=max_words)
    return _spoken_beat(beat_text, max_words=max_words)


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


_SUBORDINATOR = re.compile(
    r"(?i)^(?:when|if|while|because|although|though|unless|after|before|since|"
    r"whenever|whereas|whether|once|despite|rather\s+than|in\s+case|"
    r"so\s+that|as)(?![A-Za-z])")


# A hook that trails off into a bare auxiliary says nothing: "...too
# drastically or do not." is what is left when a trim lands mid-comparison.
_TRAILING_STUB = re.compile(
    r"(?i)[,;]?\s+(?:or|and|but)\s+(?:do|does|did|is|are|was|were|can|will|"
    r"would|should|may|might|have|has|had)\s+not[.!?]?$")


def _complete_hook(hook: str) -> str:
    """Make the first frame a finished thought, or leave it alone.

    Two shapes reach the screen broken, and both were visible on the dashboard:
    "While reducing caloric intake is a necessary component of weight loss." is
    a subordinate clause with nothing attached, and "Increased hunger often
    happens if you cut calories too drastically or do not." trails off into a
    bare auxiliary. Repairing beats rejecting - a held post is one less post -
    so take the main clause where there is one and drop the stub where there
    is not.
    """
    text = " ".join(str(hook or "").split())
    if not text:
        return ""
    text = _standalone(text)
    stubbed = _TRAILING_STUB.sub("", text).strip()
    if stubbed and len(stubbed.split()) >= 4 and stubbed != text:
        text = stubbed if stubbed.endswith((".", "!", "?")) else stubbed + "."
    if _SUBORDINATOR.match(text) and "," in text:
        head, _, tail = text.partition(",")
        tail = tail.strip()
        if tail and len(tail.split()) >= 4 and not _SUBORDINATOR.match(tail):
            text = tail[0].upper() + tail[1:]
    return text


def _spoken_beat(text: str, lead: str = "", *, max_words: int = 14) -> str:
    """Build crisp spoken voiceover for a scene (never blank silence)."""
    core = _short_clause(text, max_words=max_words, punctuate=True)
    if not core:
        return ""
    # _short_clause breaks at the first comma, which on a sentence that opens
    # with a subordinate clause hands back the setup and throws away the point:
    # "When your skin barrier is severely damaged or cracked." is a condition
    # with nothing attached to it, and it was being spoken aloud as a whole
    # beat. Where the main clause follows the comma, say that instead.
    if _SUBORDINATOR.match(core):
        rest = str(text or "").split(",", 1)
        if len(rest) == 2 and rest[1].strip():
            main = _short_clause(rest[1], max_words=max_words, punctuate=True)
            if main and len(main.split()) >= 4 and not _SUBORDINATOR.match(main):
                core = main[0].upper() + main[1:]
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
            and not text.rstrip().endswith(("...", "…"))
            and not _FRAGMENT_START.search(text)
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
    hook: str = "",
) -> str:
    """End on the source payoff, then ask for the comment.

    The closing pill has always been on screen and has never been said. A
    viewer watching with the sound on and their eyes half elsewhere - which is
    most of them - got no prompt at all, and the comment-to-DM funnel is the
    only thing in this system that turns a view into a reader. Saying it costs
    four words.

    What it does not do is make a claim. The ask is worded exactly as the pill
    reads, so the spoken line and the frame agree, and neither says the guide
    is free or promises a result: the books are paid, and the DM that follows
    tells the whole truth about that. No new health claim is added here, which
    is the rule this function was written to keep.
    """
    del topic, product, rng
    ending = _short_clause(payoff_text, max_words=13, punctuate=True)
    key = " ".join(str(keyword or "").split()).upper()
    if not ending or not key or len(key.split()) > 1:
        return ending
    # The ask used to be "Comment X for the guide" whatever the Reel had just
    # done. After a question that reads as a non-sequitur - the viewer was
    # asked something, never told the answer, and then handed an unrelated
    # word. Name what the comment gets them, so the close answers the open.
    if str(hook or "").strip().endswith("?"):
        return f'{ending} Comment "{key}" and I will send you the answer.'
    return f'{ending} Comment "{key}" for the guide.'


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

    # Ask the model for the script first. It is the only path that can open
    # somewhere the article did not - a kitchen at six, cold tiles underfoot -
    # and walk back to the point, which is what a stranger stays for. It
    # validates its own output hard and returns nothing when it cannot, so
    # everything below is still the answer whenever the model is off, rate
    # limited, hallucinating or simply worse than the template.
    try:
        from . import story_llm
        written = story_llm.craft(
            topic=topic, article_title=article_title, atoms=atoms,
            keyword=keyword, hook_style=hook_style,
            avoid=sorted(avoid) if avoid else None,
        )
        if written:
            return written
    except Exception as exc:
        log_event(f"LLM scriptwriter unavailable, using the template: {exc}",
                  level="warn", scope="story")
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
        q_tokens = {
            w for w in re.findall(r"[a-z]{4,}", f"{faq.get('text') or ''} {answer}".lower())
            if w not in {"that", "this", "with", "from", "your", "when", "what", "have", "more", "most", "make"}
        }
        supporting = [
            a for a in ordered
            if a is not faq and a.get("kind") != "faq"
            and psych_hooks._norm(str(a.get("text") or "")) not in answer_norm
            and answer_norm not in psych_hooks._norm(str(a.get("text") or ""))
        ]
        supporting.sort(
            key=lambda a: (
                len(q_tokens & set(re.findall(r"[a-z]{4,}", str(a.get("text") or "").lower()))),
                _quality(a),
            ),
            reverse=True,
        )
        supporting = supporting[:2]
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

    # Always emit a cohesive 4-beat arc (cover + 2 distinct body beats + CTA takeaway)
    # matching HyperFrames Scenes 0-3 without repeating Beat 2 verbatim on the Book scene.
    three_beat = False
    if len(story_atoms) >= 3:
        b1_atom, b2_atom, b3_atom = story_atoms[0], story_atoms[1], story_atoms[2]
    else:
        b1_atom, b2_atom = story_atoms[0], story_atoms[1]
        b2_sents = re.split(r"(?<=[.!?])\s+", str(b2_atom.get("text") or "").strip())
        if (len(b2_sents) >= 2 and len(b2_sents[0].split()) >= 5
                and len(b2_sents[1].split()) >= 5):
            b2_atom = {**b2_atom, "text": b2_sents[0].strip()}
            b3_text_fallback = b2_sents[1].strip()
            b3_atom = {**b2_atom, "kind": "step", "text": b3_text_fallback}
        else:
            # Nothing to split, so there is no honest third beat here: padding
            # one out of a topic-level line would make a thin article sound
            # like it promised a result it never explained.
            #
            # That is not a reason to throw the article away, which is what
            # this used to do. An `identity` or `myth` cover is the source
            # sentence itself - `build` returns the fact verbatim on purpose,
            # to avoid an "if this is you" preamble - so a three-atom article
            # spends one atom on the cover and has two left, and every one of
            # them was being discarded for want of a fourth. Three scenes is a
            # whole Reel: the catch, the fix, the takeaway. It is also easier
            # to hold than four, because there is less to read in the same
            # fifteen seconds. Emit it and let the second beat close the loop.
            three_beat = True
            b3_atom = b2_atom

    payoff_atom = b3_atom

    source_title = str(article_title or "").strip()
    if _SERIES_MARKER.search(source_title) or _PROMO_ONLY.search(source_title):
        source_title = ""

    rng = random.Random(f"{seed_idx}:{source_title}:{hook_style}")
    payoff_is_action = bool(payoff_atom.get("kind") in ("tip", "step"))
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
        payoff_text=str(payoff_atom.get("text") or ""),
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

    # The first frame has the same problem as the body beats when the atom it
    # came from stored a whole answer: "Yes, plant-based eating aligns with..."
    # opens the Reel by agreeing with nobody.
    hook = _complete_hook(hook)

    topic_key = str(topic or "general").strip().lower()
    header_kicker = _TOPIC_TAGS.get(
        topic_key, topic_key.replace("_", " ").upper() or "HEALTH")

    b1_text = _standalone(b1_atom.get("text") or "")
    b2_text = _standalone(b2_atom.get("text") or "")
    b3_text = _standalone(payoff_atom.get("text") or "")

    b1_head = _short_clause(b1_text, max_words=10, punctuate=False)
    b2_head = _short_clause(b2_text, max_words=10, punctuate=False)
    b3_head = _short_clause(b3_text, max_words=10, punctuate=False)
    s1_head = b1_head or "Spot the hidden habit"
    s2_head = b2_head or "Make this simple swap"
    if not b3_head or psych_hooks._norm(b3_head) == psych_hooks._norm(s2_head):
        s3_head = "Key takeaway"
        s3_body = _short_clause(b3_text, max_words=10, punctuate=False)
    else:
        s3_head = b3_head
        s3_body = _short_clause(b3_text, max_words=10, punctuate=False)

    stat_badge = _extract_stat_badge([primary, b1_atom, b2_atom, payoff_atom])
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
        "hero_stat": stat_badge or header_kicker,
    }

    hook_vo = _short_clause(hook, max_words=16, punctuate=True)

    vo_1 = _beat_voice(b1_atom, b1_text)
    vo_2 = _beat_voice(b2_atom, b2_text)
    vo_3 = _loop_closing_vo(b3_text, topic=topic, product=product,
                            keyword=keyword, rng=rng, hook=hook)

    slides: list[dict[str, Any]] = [
        {
            "type": "cover",
            "text": hook,
            # Never b1_head: that is the next beat's opening words, and showing
            # them under the hook spends the first point before the hook lands.
            "support": source_title if source_title.lower() != hook.lower() else "",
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
            "support": _beat_support(b1_atom, b1_text),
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
            "support": _beat_support(b2_atom, b2_text),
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
                "THE ANSWER" if str(payoff_atom.get("kind") or "") == "faq_answer"
                else ("YOUR NEXT MOVE" if payoff_is_action else "KEY TAKEAWAY")
            ),
            "text": _short_clause(b3_text, max_words=13, punctuate=True) or b3_head,
            "support": _beat_support(payoff_atom, b3_text),
            "voiceover": vo_3,
            "source_kind": str(payoff_atom.get("kind") or "tip"),
            "source_quality": _quality(payoff_atom),
            "creative_strategy": hook_style,
            "product": product,
            "keyword": keyword,
        },
    ]
    if three_beat:
        # Beat two and the takeaway are the same atom here, and a scene that
        # repeats the one before it is read as padding. Drop the duplicate and
        # let the takeaway land second.
        slides = [s for s in slides
                  if not (s.get("type") == "body" and s.get("index") == 2)]
        slides[-1]["index"] = 2
    return slides
