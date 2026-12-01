"""Opening hooks built on why people actually stop scrolling.

Instagram measures skip rate over the first three seconds, and the benchmark
for business Reels is a 60-65% skip. Two thirds of the audience leave before
the content starts, so the opening line is not a title — it is the entire
negotiation for their attention.

The styles below are named for the mechanism they use, because the mechanism
is what makes them work:

  open_loop        Zeigarnik effect: an unfinished thought is intrusive. State
                   that something is wrong and withhold what, and the mind
                   stays to close the loop.
  cost_reveal      Loss aversion: a loss is felt roughly twice as strongly as
                   an equivalent gain. Name what the habit is costing, not
                   what fixing it would earn.
  pattern_break    Expectation violation. The viewer has pre-written the next
                   line of generic health advice; contradict it and the
                   automatic scroll stalls.
  identity         Self-reference effect: information about *me* is encoded
                   far more strongly. "If you're the person who…" makes the
                   viewer the subject.
  specificity      Concrete beats abstract. "Twice a week" is checkable;
                   "regularly" is noise. Precision also signals expertise.
  false_belief     Corrects something the viewer believes they already know.
                   Being wrong about a familiar thing is uncomfortable enough
                   to hold attention.
  time_anchor      Episodic recall: a timestamp pulls up a specific memory
                   ("3pm at your desk") instead of an abstract category.
  anticipation     Names a payoff and puts it at the END. Watch time is the
                   single biggest input to Reels distribution, and a viewer
                   who knows the best part is coming stays for it. The cost of
                   lying here is total, so the payoff must really be last.
  stakes           Raises what is on the line rather than what is on offer.
                   Close cousin of cost_reveal, but forward-looking: not what
                   this already cost you, but what it is about to.
  serial           Episode n of a named run. A viewer who watches one episode
                   has a reason to come back for the next, which is the only
                   hook here that compounds: it converts a view into a follow,
                   and a follow into the next view for free.

A note on "viral". There is no hook that makes a post travel; there is
only a hook that survives the first three seconds, and a post whose body
earns the share. Everything here works on the first problem. The predictor in
virality.py works on the second, and it is the one that refuses a post whose
body does not deserve the hook it was given.

Two rules the whole module obeys:

  * The first line must be a complete thought. A hook that depends on the
    second line has already lost the viewers who left in three seconds.
  * No manufactured outrage, no fake scarcity, no body shaming, no health
    claim the article does not support. These convert once and cost the
    audience you were building.
"""
from __future__ import annotations

import random
import re
from typing import Any

# Each style maps to templates that take the subject and produce a line that
# stands alone. {subject} is the article's own claim, already scrubbed.
PSYCH_HOOKS: dict[str, tuple[str, ...]] = {
    "open_loop": (
        "You're doing almost everything right. Almost.",
        "One step in your {topic_word} routine is undoing the rest.",
        "The problem isn't effort. It's the order.",
        "Everything in this routine works. One thing cancels it out.",
    ),
    "cost_reveal": (
        "This habit is costing you {cost}.",
        "Every week you keep this up costs you {cost}.",
        "You're paying for this mistake in {cost}.",
        "The price of getting this wrong: {cost}.",
    ),
    "pattern_break": (
        "Drink more water isn't the answer here.",
        "More discipline won't fix this one.",
        "This is the advice everyone repeats. It's also wrong.",
        "Doing more is exactly what's keeping you stuck.",
    ),
    "identity": (
        "If you've ever {behaviour}, this is for you.",
        "For anyone who {behaviour} and wonders why nothing changes.",
        "You're not lazy. You've been told the wrong thing.",
        "If this sounds like your week, it isn't a discipline problem.",
    ),
    "specificity": (
        "{number} changes. That's the whole routine.",
        "It takes {duration}, not a new lifestyle.",
        "{number} things matter here. The rest is noise.",
        "The fix is {duration} long.",
    ),
    "false_belief": (
        "Most people believe this. The evidence doesn't.",
        "This one's repeated everywhere — and it's backwards.",
        "What you've been told about {topic_word} is half the story.",
        "The common advice here makes it worse.",
    ),
    "time_anchor": (
        "{time_cue}. You know the feeling.",
        "It always hits at {time_cue}.",
        "{time_cue} — and the same thing happens every time.",
    ),
    # The payoff is deliberately placed last. render_* and the caption builder
    # both read this style and move the strongest point to the final frame, so
    # the promise is kept rather than merely made.
    "anticipation": (
        "{number} of these work. The last one is the one that changed it.",
        "Stay for the last one — it's the only one nobody does.",
        "The {ordinal} one is the one people get wrong.",
        "{number} fixes, in order of how much they matter.",
        "Save this before the last one.",
    ),
    "stakes": (
        "Get this wrong for a month and you start from zero.",
        "This is the one that decides whether the rest works.",
        "Skip this and the other {number} stop mattering.",
        "One of these is quietly undoing the other {number}.",
    ),
    "serial": (
        "{series}: {episode} of {episodes}.",
        "Day {episode} of {episodes} — {topic_word}.",
        "{series}, part {episode}. Start here if you missed it.",
        "{episode} of {episodes}. This is the one that does the work.",
    ),
}

ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh")

# Concrete costs per topic, so cost_reveal names something real rather than
# an abstraction. Each must be defensible from ordinary wellness writing.
COSTS: dict[str, tuple[str, ...]] = {
    "skincare": ("weeks of redness", "a damaged barrier", "months of progress"),
    "weight_loss": ("the energy to get through the afternoon",
                    "months of effort", "the results you already earned"),
    "nutrition": ("your afternoon focus", "a 3pm crash every day",
                  "the energy you need after work"),
    "fitness": ("four weeks of recovery", "the consistency you built",
                "the progress from last month"),
    "energy": ("your whole afternoon", "the evening you wanted",
               "tomorrow morning too"),
    "wellbeing": ("the habit you were building", "another restart on Monday"),
    "general": ("more time than the fix would take",),
}

BEHAVIOURS: dict[str, tuple[str, ...]] = {
    "skincare": ("bought a new serum hoping it was the one",
                 "scrubbed your face until it stung"),
    "weight_loss": ("eaten less and trained more and stalled anyway",
                    "started again on a Monday"),
    "nutrition": ("skipped lunch and regretted it by three",
                  "called a coffee a meal"),
    "fitness": ("gone too hard on day one and quit by day four",
                "trained through a niggle"),
    "energy": ("needed a second coffee to function",
               "woken up tired after eight hours"),
    "wellbeing": ("built a perfect routine on Sunday and dropped it by Wednesday",),
    "general": ("tried to change everything at once",),
}

TIME_CUES: dict[str, tuple[str, ...]] = {
    "skincare": ("10pm, too tired to do the routine", "Morning, skin tight again"),
    "weight_loss": ("Monday morning, starting over", "Sunday night, planning the week"),
    "nutrition": ("3pm at your desk", "6pm, nothing planned for dinner"),
    "fitness": ("Day four, and the motivation's gone", "6am, alarm going off"),
    "energy": ("2:30pm", "3pm, second coffee"),
    "wellbeing": ("Wednesday, the plan already slipping",),
    "general": ("Halfway through the week",),
}

TOPIC_WORDS = {
    "skincare": "skincare", "weight_loss": "weight loss", "nutrition": "eating",
    "fitness": "training", "energy": "energy", "wellbeing": "wellbeing",
    "general": "health",
}

# Hooks that promise something the post cannot deliver, or that trade on
# shame. Refused outright rather than softened.
BANNED = re.compile(
    r"(?i)\b(doctors hate|one weird trick|shocking|you won't believe|"
    r"disgusting|fat and lazy|guaranteed|miracle|secret they)\b"
)

MAX_HOOK_CHARS = 90          # must be readable in a glance at arm's length
MAX_HOOK_WORDS = 14


def _duration_for(n_points: int) -> str:
    return {1: "one change", 2: "two minutes", 3: "three minutes"}.get(
        n_points, f"{max(2, n_points)} minutes")


def build(
    style: str,
    *,
    topic: str,
    subject: str = "",
    n_points: int = 3,
    rng: random.Random | None = None,
    avoid: set[str] | None = None,
    series: dict[str, Any] | None = None,
) -> str | None:
    """Produce a standalone opening line, or None if this style cannot fit.

    Returning None matters: a hook forced into a style it does not suit reads
    worse than the plain article title, so the caller falls back rather than
    shipping something bent out of shape.
    """
    rng = rng or random.Random()
    templates = PSYCH_HOOKS.get(style)
    if not templates:
        return None

    # The template pool is finite, so without this two posts can open with
    # the identical line — which a viewer reads as the same post twice, even
    # though the bodies differ and the story fingerprints do not collide.
    # Try every template in the style before giving up.
    blocked = {_norm(a) for a in (avoid or set())}
    order = list(templates)
    rng.shuffle(order)
    for template in order:
        candidate = _render(template, style, topic, subject, n_points, rng,
                            series=series)
        if candidate and _norm(candidate) not in blocked:
            return candidate
    return None


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", str(text or "").lower()).strip()


def _render(template: str, style: str, topic: str, subject: str,
            n_points: int, rng: random.Random,
            series: Any = None) -> str | None:
    # A serial hook without a series is a lie about a run that does not exist,
    # so refuse rather than invent one.
    if "{series}" in template or "{episode}" in template:
        if not series:
            return None
    s = series or {}
    try:
        line = template.format(
            topic_word=TOPIC_WORDS.get(topic, "health"),
            cost=rng.choice(COSTS.get(topic, COSTS["general"])),
            behaviour=rng.choice(BEHAVIOURS.get(topic, BEHAVIOURS["general"])),
            time_cue=rng.choice(TIME_CUES.get(topic, TIME_CUES["general"])),
            number=n_points,
            ordinal=ORDINALS[min(max(n_points, 1), len(ORDINALS)) - 1],
            duration=_duration_for(n_points),
            subject=subject.rstrip("?.! "),
            series=str(s.get("name") or ""),
            episode=int(s.get("episode") or 1),
            episodes=int(s.get("episodes") or 1),
        )
    except (KeyError, IndexError, ValueError):
        return None
    line = re.sub(r"\s{2,}", " ", line).strip()

    if BANNED.search(line):
        return None
    if len(line) > MAX_HOOK_CHARS or len(line.split()) > MAX_HOOK_WORDS:
        return None
    # A hook that is only a fragment has not made a complete point.
    if not line.endswith((".", "?", "!")):
        line += "."
    return line


def styles() -> tuple[str, ...]:
    return tuple(PSYCH_HOOKS)


def first_frame_ok(text: str) -> tuple[bool, str]:
    """Would this survive three seconds on a phone?

    Checks the things that actually lose viewers: too long to read, needing
    the next line to make sense, or opening on throat-clearing.
    """
    t = " ".join(str(text or "").split())
    if not t:
        return False, "empty"
    if len(t) > MAX_HOOK_CHARS:
        return False, f"too long to read in 3s ({len(t)} chars)"
    if len(t.split()) > MAX_HOOK_WORDS:
        return False, f"too many words ({len(t.split())})"
    if re.match(r"(?i)^(hi|hey|hello|so|ok|okay|today i|in this video|welcome)\b", t):
        return False, "opens on throat-clearing"
    if t.rstrip().endswith((",", "and", "or", "but", "-", "—")):
        return False, "depends on the next line"
    return True, ""


# Styles whose promise is structural: the post has to be ORDERED a certain way
# or the hook is a lie. The planner reads this rather than hard-coding names.
PAYOFF_LAST = frozenset({"anticipation"})
NEEDS_SERIES = frozenset({"serial"})


def promises_payoff_last(style: str) -> bool:
    """Does this style promise that the best point comes at the end?"""
    return style in PAYOFF_LAST


def needs_series(style: str) -> bool:
    """Does this style only make sense inside a numbered run of posts?"""
    return style in NEEDS_SERIES
