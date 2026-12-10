"""Viewer-first openings grounded in the actual source points."""
from __future__ import annotations

import random
import re
from typing import Any


PSYCH_HOOKS: dict[str, tuple[str, ...]] = {
    # These styles change which source point leads and how the story unfolds.
    # The words on frame one still come from the selected source fact.
    "anticipation": ("question", "payoff"),
    "number": ("list",),
    "myth": ("myth",),
    "question": ("question",),
    "specificity": ("fact",),
    "identity": ("relatable", "fact"),
    "pov": ("relatable", "fact"),
    "plain": ("fact",),
}

# POV only earns its framing on a point the viewer is already standing inside.
_SECOND_PERSON = re.compile(r"(?i)\b(you|your|you're|youre|yours|yourself)\b")

TOPIC_WORDS = {
    "skincare": "skincare", "weight_loss": "weight loss", "nutrition": "eating",
    "fitness": "training", "energy": "energy", "wellbeing": "wellbeing",
    "general": "health",
}

# Empty bait only. This list used to carry five of our own generated hook
# templates - "one thing cancels it out", "the price of getting this wrong"
# and friends - so the writer produced them and the gate threw them away.
# They were banned for being repetitive, but repetition is already caught
# upstream: _post_fingerprint hashes the rendered on-screen copy and
# _text_shingles catches near-duplicates. Outlawing the device to stop the
# repeat threw out the open loop, the stakes line and the cost reveal, which
# are the three strongest things frame one can do.
#
# What stays banned is bait that promises without naming anything. The test
# is whether the line commits to something the viewer can check. "One thing
# cancels it out" does. "You won't believe what happens next" never will.
BANNED = re.compile(
    r"(?i)\b(doctors hate|one weird trick|shocking|you won't believe|"
    r"disgusting|fat and lazy|guaranteed|miracle|secret they|"
    r"source-backed detail|the useful detail comes last|waiting at the end|"
    r"follow for part|follow so part|part\s+\d+\s+of\s+\d+|"
    r"you(?:'|’)ve been told the wrong thing|"
    r"the advice everyone repeats.{0,20}wrong|by looking past common myths|"
    r"this guide explains|this article explains|in conclusion)\b"
)

# Frame one has one job: make not-watching feel like a loss. A complete piece
# of advice does the opposite - it hands over the whole thing and frees the
# viewer to scroll. "Eat slowly and chew your food thoroughly to aid
# digestion" is sound advice and a dead opening, and the gate waved it
# through while rejecting every line that actually withheld something.
# The list was short enough to leak. "Extend your daily walk to 20 or 25
# minutes." opened a real Reel: a finished instruction a viewer can act on
# without watching, which is exactly what this is here to stop, waved through
# because `extend` was not written down. Verbs that tell someone to do a thing
# are a closed enough class to enumerate properly, so enumerate them.
_IMPERATIVE = re.compile(
    r"(?i)^(eat|drink|limit|avoid|try|add|keep|start|stop|use|take|make|"
    r"choose|focus|reduce|increase|include|practice|practise|swap|cut|"
    r"remember|ensure|aim|consider|maintain|follow|save|read|"
    # Added after "Extend your daily walk..." shipped. Only verbs that would
    # be odd as the first word of a noun phrase belong here: `sleep`, `rest`,
    # `walk`, `balance`, `set` and the like open a subject at least as often
    # as a command - "Sleep debt is the thing nobody counts" is a statement,
    # and banning it would cost more good hooks than it saves bad ones.
    r"extend|shorten|lengthen|schedule|replace|swap|prioritise|prioritize|"
    r"apply|rinse|soak|moisturise|moisturize|hydrate|stretch|prep)\b")

# An imperative may open a hook as long as the line still withholds: a stake,
# a contradiction, a question, something named but unexplained.
_WITHHOLDS = re.compile(
    r"(?i)(\?|\bone thing\b|\balmost\b|\bbut\b|\buntil\b|\bnobody\b|"
    r"\bmost people\b|\bhere(?:'|’)s why\b|\bthis is why\b|\bwrong\b|"
    r"\bcosts?\b|\band you\b|\bor you\b|\bexcept\b|\bstill\b|"
    r"\bno one\b|\bunless\b)")


def withholds(text: str) -> bool:
    """Does this line leave the viewer something to stay for?"""
    return bool(_WITHHOLDS.search(" ".join(str(text or "").split())))


def is_finished_advice(text: str) -> bool:
    """A complete instruction: true of a tip, false of a hook."""
    t = " ".join(str(text or "").split())
    return bool(_IMPERATIVE.match(t)) and not withholds(t)
_ABSTRACT_OPENER = re.compile(
    r"(?i)^(?:everything|nothing|life|success)\s+(?:looks?|seems?|is)\s+"
    r"(?:effortless|easy|simple|perfect)\b"
)
SERIES_MARKER = re.compile(
    r"(?i)(?:\b(?:part|episode|chapter)\s*#?\s*\d+\s*(?:of|/)\s*\d+\b|"
    r"(?:^|[:–—-])\s*\d+\s*(?:of|/)\s*\d+\b)"
)
MAX_HOOK_CHARS = 82
MAX_HOOK_WORDS = 13
PAYOFF_LAST = frozenset({"anticipation", "number"})
NEEDS_SERIES = frozenset()


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", str(text or "").lower()).strip()


def is_source_question(text: str) -> bool:
    """Accept only a complete, readable question that came from a source atom."""
    line = _source_line(text)
    return len(line.split()) >= 4 and line.endswith("?")


def _source_line(text: str) -> str:
    """Clean one source point for the cover; never promote a series label."""
    line = " ".join(str(text or "").replace("\u00a0", " ").split())
    if SERIES_MARKER.search(line):
        return ""
    line = re.sub(r"(?i)^\s*(?:hook|headline|myth|tip|step|fact)\s*:\s*", "", line)
    line = re.sub(r"\s+", " ", line).strip(" \t\r\n:;–—-\"'“”")
    if not line:
        return ""
    # Use a complete sentence when one is available.
    first = re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0].strip()
    if first:
        line = first
    if len(line) > MAX_HOOK_CHARS:
        return ""
    return line


def build(
    style: str,
    *,
    topic: str,
    subject: str = "",
    n_points: int = 3,
    payoff_word: str = "detail",
    payoff_text: str = "",
    rng: random.Random | None = None,
    avoid: set[str] | None = None,
    series: dict[str, Any] | None = None,
) -> str | None:
    """Return a compact, source-grounded opening or None if it does not fit.

    `subject` must be a useful source point, not the article or series title.
    Anticipation asks one specific question and the final beat answers it.
    """
    del series
    if style not in PSYCH_HOOKS:
        return None
    rng = rng or random.Random()
    blocked = {_norm(a) for a in (avoid or set())}
    fact = _source_line(subject)
    payoff = _source_line(payoff_text)
    if not fact:
        return None

    # Variation is expressed through story order/treatment. The cover stays
    # anchored to a concrete fact so the viewer knows what the Reel is about.
    if style in ("anticipation", "question"):
        # Never manufacture a question to simulate a curiosity gap. The source
        # question must be paired with its answer in the story builder.
        if not is_source_question(fact):
            return None
        line = fact
    elif style == "myth":
        if re.match(r"(?i)^(?:aim\s+to|drink|try|start|keep|add|eat|sleep|walk|avoid|choose|pair)\b", fact):
            return None
        line = f"Myth check: {fact}"
    elif style == "number":
        # The Reel builder places the exact number of source beats in the
        # visible kicker and orders the practical payoff last. Keep the cover
        # itself specific and short instead of squeezing a count into a claim.
        line = fact
    elif style == "pov":
        # POV puts the viewer inside the moment, which is why it stops a thumb:
        # it is recognition before it is information. But that only works if the
        # source already describes something happening to *them*. Turning a
        # third-person claim — "retinol takes twelve weeks" — into "POV: you..."
        # means writing a scene the source never described, and inventing the
        # viewer's experience is the one thing this module will not do. So the
        # second person has to be there already; otherwise this style declines
        # the point and the planner picks another, exactly as anticipation
        # declines a fact that is not a question.
        if not _SECOND_PERSON.search(fact):
            return None
        body = fact[0].lower() + fact[1:] if fact[:1].isupper() else fact
        line = f"POV: {body}"
    elif style == "identity":
        # The builder chooses a concrete mistake atom and labels it as a
        # familiar pattern. Avoid the generic "if this is you" preamble.
        line = fact
    else:
        line = fact

    line = re.sub(r"\s{2,}", " ", line).strip()
    line = re.sub(r"(?i)\bsource\b", "", line).strip()
    line = re.sub(r"\s+", " ", line)
    if not line.endswith((".", "?", "!")):
        line += "."
    if len(line.split()) > MAX_HOOK_WORDS:
        # For anticipation, use the source fact alone rather than truncate the
        # question into nonsense. The story itself still places its answer last.
        line = fact
    if (_norm(line) not in blocked and not BANNED.search(line)
            and not SERIES_MARKER.search(line)
            and first_frame_ok(line)[0]):
        return line
    return None


def fallback(style: str, topic: str, payoff_word: str = "detail") -> str:
    """There is no safe generic fallback: require a better source point."""
    del style, topic, payoff_word
    return ""


def styles() -> tuple[str, ...]:
    # "plain" is already a key, so appending it returned it twice and any
    # caller picking at random drew the least interesting treatment twice as
    # often as the rest.
    return tuple(dict.fromkeys((*PSYCH_HOOKS, "plain")))


def first_frame_ok(text: str) -> tuple[bool, str]:
    t = " ".join(str(text or "").split())
    if not t:
        return False, "empty"
    if SERIES_MARKER.search(t):
        return False, "series numbering does not make a useful opening"
    if BANNED.search(t):
        return False, "generic teaser or engagement bait"
    if is_finished_advice(t):
        return False, ("a finished instruction - it can be acted on without "
                       "watching, so there is nothing to stay for")
    if _ABSTRACT_OPENER.search(t):
        return False, "too abstract to tell a new viewer what they will get"
    if len(t) > MAX_HOOK_CHARS:
        return False, f"too long to read in 3s ({len(t)} chars)"
    if len(t.split()) < 4:
        return False, "too vague to tell a viewer what this is about"
    if len(t.split()) > MAX_HOOK_WORDS:
        return False, f"too many words ({len(t.split())})"
    if re.match(r"(?i)^(hi|hey|hello|so|ok|okay|today i|in this video|welcome)\b", t):
        return False, "opens on throat-clearing"
    if t.rstrip().endswith((",", "and", "or", "but", "-", "—")):
        return False, "depends on the next line"
    if re.search(
        r"(?i)\b(?:and\s+(?:depends|varies|helps|supports|requires)|"
        r"can\s+(?:restore|support|help|improve|reduce|provide|prevent|build)|"
        r"to\s+(?:support|improve|maintain|prevent|reduce|build|restore|protect))\.?$",
        t,
    ):
        return False, "ends mid-predicate"
    return True, ""


# The bandit picks a hook style, the writer then writes against the source it
# has, and nobody ever checked that the line delivered the style. "The
# marathon myth" is filed as `number` and holds no number. That costs twice:
# the learner credits or blames an arm for a line that was never that style,
# and choose_archetype reads the same label to pick the visual world - a
# `number` hook is sent to checklist_card or data_pulse, which are built to
# show a figure that is not there.
#
# A style is only claimed when its signature is actually on the frame.
_SIGNATURE = {
    # A clock time is not a quantity. "It always hits at 3pm" is a time
    # anchor; counting its 3 as a number sends it to a stat template.
    "number": re.compile(
        r"(?i)(\d+(?!\s?(?:am|pm)\b)|"
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten)\b)"),
    "question": re.compile(r"\?"),
    "myth": re.compile(
        r"(?i)\b(myth|everyone (?:says|thinks)|told|supposed to|actually|"
        r"isn(?:'|’)t|not true|wrong)\b"),
    "time_anchor": re.compile(
        r"(?i)(\b\d{1,2}\s?(?:am|pm)\b|\b(morning|afternoon|evening|night|"
        r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)"),
    # Identity is a stance - "this is about people like you" - not merely the
    # word "your". "Eat slowly and chew your food" addresses nobody in
    # particular, and counting it as identity hands the arm a credit it never
    # earned.
    "identity": re.compile(
        r"(?i)(\bif you\b|\byou(?:'|’)(?:ve|re)\b|\byou have ever\b|"
        r"\bever (?:called|felt|told|tried|been)\b|\bthis is for you\b|"
        r"\bpeople like (?:you|us)\b)"),
    "pov": re.compile(r"(?i)(\byou\b|\byour\b)"),
}


# A moment you could set a watch by, as opposed to a time of day in general.
_STRONG_TIME = re.compile(
    r"(?i)(\b\d{1,2}\s?(?:am|pm)\b|\b\d{1,2}:\d{2}\b|"
    r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b)")


def style_matches(style: str, text: str) -> bool:
    """Is this line actually the style it is filed under?

    Styles with no checkable signature always match: there is nothing to be
    wrong about.
    """
    sig = _SIGNATURE.get(str(style or "").strip().lower())
    return True if sig is None else bool(sig.search(str(text or "")))


def detect_style(text: str, fallback: str = "plain") -> str:
    """The style this line really is, for when the claimed one does not fit."""
    t = " ".join(str(text or "").split())
    if not t:
        return fallback
    # Order matters, and so does strength of evidence. A clock time or a named
    # weekday pins a line to a moment; "morning" merely tints it, and letting
    # that outrank a count turns "Three things cancel out your morning
    # routine" into a time anchor. Strong time first, then the count, then the
    # ambient signals.
    if _SIGNATURE["question"].search(t):
        return "question"
    if _STRONG_TIME.search(t):
        return "time_anchor"
    for style in ("number", "time_anchor", "myth", "identity"):
        if _SIGNATURE[style].search(t):
            return style
    return "plain"


def honest_style(style: str, text: str) -> str:
    """The style to record: the claimed one if earned, else what it really is."""
    claimed = str(style or "").strip().lower() or "plain"
    return claimed if style_matches(claimed, text) else detect_style(text, claimed)


def promises_payoff_last(style: str) -> bool:
    return style in PAYOFF_LAST


def needs_series(style: str) -> bool:
    return style in NEEDS_SERIES
