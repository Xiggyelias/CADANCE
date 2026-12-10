"""Structured, continuous 4-beat storytelling Reels grounded in source atoms."""
from __future__ import annotations

import random
import re
from typing import Any

from . import hooks as psych_hooks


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
    "turns", "helps", "feels", "varies", "means", "depends", "restores", "restore",
    "supports", "support", "provides", "provide", "requires", "require", "contains",
    "contain", "involves", "involve", "includes", "include", "maintain", "prevent",
    "reduce", "improve", "consistent", "healthy", "essential", "effective",
    "proper", "specific", "excess", "chronic", "processed", "sudden", "gradual",
    "sharp", "mild", "severe", "moderate", "intense", "mental", "physical",
    "emotional", "overall", "adequate", "sufficient", "optimal",
})

_TRAILING_INCOMPLETE = re.compile(
    r"(?i)\b(?:and\s+(?:depends|varies|helps|supports|requires)|"
    r"can\s+(?:restore|support|help|improve|reduce|provide|prevent|build)|"
    r"to\s+(?:support|improve|maintain|prevent|reduce|build|restore|protect))\.?$"
)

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


def _short_clause(text: str, *, max_words: int = 12, punctuate: bool = True, grace: int = 3) -> str:
    """Trim source text cleanly at a complete clause boundary without half-finished verbs."""
    clean = " ".join(str(text or "").replace("\u00a0", " ").replace("…", " ").split())
    if not clean:
        return ""
    first_sent = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)[0].strip()
    candidate = first_sent or clean
    words = candidate.split()
    if len(words) > max_words + grace:
        found = False
        for sep in (", ", "; ", " — ", " - ", " so ", " because ", " while ", " when ", " without ", " unless ", " before ", " after "):
            idx = candidate.find(sep)
            if 0 < idx:
                head = candidate[:idx].strip()
                hw = head.split()
                if 4 <= len(hw) <= max_words + 1 and not _TRAILING_INCOMPLETE.search(head) and hw[-1].lower().strip(".,;:-—!?") not in _DANGLING_TAIL:
                    words = hw
                    found = True
                    break
        if not found:
            words = words[:max_words]
    while len(words) > 3 and (
        words[-1].lower().strip(".,;:-—!?") in _DANGLING_TAIL
        or _TRAILING_INCOMPLETE.search(" ".join(words))
    ):
        words.pop()
    out = " ".join(words).rstrip(" ,;:-—")
    if _TRAILING_INCOMPLETE.search(out):
        # Step back past trailing dangling prepositions/verbs if needed
        parts = out.split()
        while len(parts) > 4 and _TRAILING_INCOMPLETE.search(" ".join(parts)):
            parts.pop()
        out = " ".join(parts).rstrip(" ,;:-—")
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
            and not text.rstrip().endswith(("...", "…"))
            and not _FRAGMENT_START.search(text)
            and not _TRAILING_INCOMPLETE.search(text)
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


_DEFAULT_VISUAL_CUES: dict[str, list[str]] = {
    "nutrition": ["preparing healthy breakfast bowl", "chopping fresh vegetables", "pouring green smoothie", "plating fresh balanced dinner"],
    "fitness": ["running outdoors morning light", "home workout stretching mat", "kettlebell workout gym", "walking trail morning sun"],
    "energy": ["pouring morning coffee sunlight", "working desk tired lamp", "herbal tea steam window", "stretching sunlight bedroom"],
    "skincare": ["washing face water morning", "skincare serum dropper light", "hydrated skin mirror morning", "pouring water glass sunlight"],
    "weight_loss": ["walking park morning sun", "healthy meal wooden table", "pouring glass water kitchen", "home workout stretching mat"],
    "wellbeing": ["writing journal coffee window", "evening lamp reading calm", "herbal tea cozy morning", "deep breath nature trees"],
}


def _default_visual_queries(topic: str) -> list[str]:
    return list(_DEFAULT_VISUAL_CUES.get(topic, _DEFAULT_VISUAL_CUES["wellbeing"]))


def _short_book_label(product: dict[str, Any] | None) -> str:
    if not product:
        return ""
    raw = str(product.get("label") or "").strip()
    if not raw:
        return ""
    # Trim subtitles after colons cleanly and break only at whole-word boundaries
    head = raw.split(":", 1)[0].strip()
    if len(head) <= 52:
        return head
    clipped = head[:52].rsplit(" ", 1)[0].strip()
    return clipped or head[:52].strip()


def _loop_closing_vo(
    payoff_text: str,
    *,
    topic: str,
    product: dict[str, Any] | None,
    keyword: str,
    rng: random.Random,
) -> str:
    """Close on the concrete takeaway and weave in the book keyword bridge when available."""
    core = _short_clause(payoff_text, max_words=12, punctuate=True)
    kw = str(keyword or "").strip().upper()
    book = _short_book_label(product)
    if kw and book:
        bridges = (
            f"The whole system lives inside {book}. Comment {kw} and I will send it.",
            f"Grab the complete {topic.replace('_', ' ')} routine in {book} — just comment {kw}.",
            f"We mapped this entire habit inside {book}. Comment {kw} below to get your copy.",
        )
        bridge = rng.choice(bridges)
        return f"{core} [pause] {bridge}" if core else bridge
    if kw:
        return f"{core} [pause] Comment {kw} below and I will send the checklist."
    return core


_STORY_PSYCH_FRAMES: tuple[dict[str, str], ...] = (
    {
        "name": "Cinematic Metaphor & Contrast Effect",
        "transport": (
            "Open Beat 0 inside an imaginative, non-health physical or mechanical metaphor "
            "(e.g., racing a sports car fueled by firework sparklers, running twenty heavy apps "
            "at 4% battery, overfilling a leaky pitcher, revving a cold engine in reverse) that "
            "visually takes the viewer away for 3 seconds — WITHOUT mentioning food, workouts, or "
            "the health tip yet in Beat 0."
        ),
        "psychology": (
            "In Beat 1, name or vividly dramatize the psychology (Contrast Effect, Reward-Prediction "
            "Error, or Dopamine Rebound) and snap that metaphor directly back onto the viewer's "
            "everyday health habit from the source."
        ),
    },
    {
        "name": "Psychological Paradox & All-or-Nothing Rebellion",
        "transport": (
            "Open Beat 0 with a counter-intuitive psychological image or nature paradox (e.g., a pendulum "
            "swung too hard snapping backward, bamboo growing unseen for four years before shooting up, "
            "or squeezing sand harder only making it slip faster) that immediately pulls any man or woman "
            "into a deeper truth before revealing the health topic."
        ),
        "psychology": (
            "In Beat 1, unpack why their brain instinctively rebels (Ego Depletion, All-or-Nothing Bias, "
            "or Threat Avoidance) and connect it straight back to why extreme routines fail."
        ),
    },
    {
        "name": "Everyday Mind-Trap Micro-Scene & Decision Fatigue",
        "transport": (
            "Open Beat 0 in a sharp, vivid sensory micro-scene from life outside wellness (e.g., "
            "trying to shoot a crisp photo through a steam-fogged lens, locking the front door while "
            "leaving ten browsers blazing overnight, or trying to sprint uphill wearing winter boots) "
            "that makes the viewer feel the friction first."
        ),
        "psychology": (
            "In Beat 1, pull the curtain back on the hidden psychology (Decision Fatigue, Activation "
            "Friction, or Zeigarnik Mental Load) and snap cleanly onto the practical source fix."
        ),
    },
    {
        "name": "Hidden Leverage & Loss Aversion Snap-Back",
        "transport": (
            "Open Beat 0 with an unexpected movie-like parallel or timing twist (e.g., pouring molten heat "
            "into frozen glass, steering a massive ship by nudging one small rudder tab, or watching a room "
            "quiet down the moment one voice whispers) so the viewer stays to see where it lands."
        ),
        "psychology": (
            "In Beat 1, expose the behavioral trigger (Loss Aversion, Status-Quo Inertia, or "
            "Compounding Attention) and snap smoothly back onto the concrete habit + guide."
        ),
    },
)


_OVERUSED_TROPES = (
    "cold engine", "parking brake", "reverse gear", "paper dam", "raging river",
    "leaky bucket", "broken clock", "empty tank", "ripped soil", "rips the soil",
)
# The phrase list above only catches the exact wording, so "a frozen car engine
# at maximum RPM" sailed past a ban on "cold engine". These are the metaphor
# *heads* the model collapses onto; any of them in an opening line means it has
# reached for the same tired comparison in new clothes. Deliberately excludes
# words like "clock", which a sleep story may legitimately mean literally.
_OVERUSED_TROPE_NOUNS = (
    "engine", "dam", "bucket", "fuel tank", "gas tank", "parking brake",
    "handbrake", "flywheel", "carburettor", "carburetor",
)


def _is_overused_trope(hook: str) -> bool:
    """A hard quality floor: the mode-collapsed metaphors, in any phrasing."""
    low = " ".join(str(hook or "").lower().split())
    if any(t in low for t in _OVERUSED_TROPES):
        return True
    return any(re.search(rf"\b{re.escape(n)}s?\b", low) for n in _OVERUSED_TROPE_NOUNS)


def _metaphor_overlaps_avoid(hook: str, avoid: set[str] | None) -> bool:
    """Detect recycled metaphor nouns/clichés so consecutive Reels stay genuinely fresh."""
    low = (hook or "").lower()
    if _is_overused_trope(low):
        return True
    if not avoid:
        return False
    stop = {"about", "before", "after", "every", "never", "still", "where", "which", "their", "there", "while", "being", "through", "single", "small"}
    hook_words = {w for w in re.findall(r"[a-z]{5,}", low) if w not in stop}
    if not hook_words:
        return False
    opener = _opening_conceit(low)
    for prev in avoid:
        prev_low = str(prev).lower()
        prev_words = {w for w in re.findall(r"[a-z]{5,}", prev_low) if w not in stop}
        if len(hook_words & prev_words) >= 2:
            return True
        # One shared word is enough when it is the verb the image is built on.
        # "Squeezing a wet bar of hand soap..." and "Squeezing wet sand..." are
        # the same conceit with the noun swapped, and they share only
        # "squeezing" -- one word, so the pair rule above let it through.
        if opener and opener == _opening_conceit(prev_low):
            return True
    return False


def _opening_conceit(hook: str) -> str:
    """The verb a hook's image is built on, for spotting a recycled conceit."""
    for word in re.findall(r"[a-z]{4,}", str(hook or "").lower()):
        if word in _CONCEIT_SKIP:
            continue
        return word
    return ""


_CONCEIT_SKIP = frozenset({
    "that", "this", "your", "these", "those", "there", "when", "what",
    "with", "from", "they", "them", "then", "than", "into", "onto", "over",
    "under", "after", "before", "while", "every", "most", "some", "just",
    "like", "about", "being", "have", "here",
})


def _craft_story_llm(
    *,
    topic: str,
    hook_style: str,
    article_title: str,
    article_excerpt: str,
    atoms: list[dict[str, Any]],
    product: dict[str, Any] | None,
    keyword: str,
    avoid: set[str] | None,
    seed_idx: int = 0,
) -> dict[str, Any] | None:
    """Write a transportive, psychology-backed 4-beat Reel story arc via Verbalized Sampling."""
    from .. import llm
    from . import captions, virality

    if not llm.available():
        return None

    fact_lines: list[str] = []
    for a in atoms[:10]:
        txt = str(a.get("text") or "").strip()
        sup = str(a.get("support") or "").strip()
        if not txt:
            continue
        row = f"- [{a.get('kind', 'note')}] {txt}"
        if sup and sup.lower() not in txt.lower():
            row += f" (detail: {sup})"
        fact_lines.append(row[:260])
    if len(fact_lines) < 2:
        return None

    book_label = _short_book_label(product)
    kw = str(keyword or "").strip().upper()
    avoid_list = sorted(list(avoid or ()))[:10]
    frame = _STORY_PSYCH_FRAMES[(seed_idx + len(article_title)) % len(_STORY_PSYCH_FRAMES)]

    system = (
        "You are an elite documentary & behavioral-psychology storyteller crafting viral ~21-second "
        "Instagram Reels for a six-figure everyday health & habits channel watched equally by men and "
        "women. NEVER open with mode-collapsed clichés ('cold engine', 'parking brake', 'paper dam', "
        "'leaky bucket', 'broken clock', 'empty tank') or boring wellness tip cards ('Eat protein'). "
        "Apply Verbalized Sampling (Zhang et al.): first brainstorm 3 wildly distinct, low-probability "
        "(p <= 0.14) imaginative openings across completely different sensory worlds before selecting "
        "and writing the strongest 4-beat Reel. NEVER output medical diagnoses, miracle cures, fake "
        "stats, or spammy phrases like 'buy now', 'link in bio', 'chapter two', or 'follow for part 2'."
    )

    book_instruction = (
        f'Scene 3 snaps the psychological realization into an irresistible close naming "{book_label}" '
        f'and inviting viewers to comment "{kw}" to receive it via DM (confident & natural, zero hype).'
        if (book_label and kw)
        else (
            f'Scene 3 lands the final takeaway and invites viewers to comment "{kw}" for the checklist.'
            if kw else "Scene 3 finishes the story with an unforgettable closing realization."
        )
    )

    avoid_block = (
        f"Avoid repeating OR recycling the central metaphor/nouns from these recent hooks:\n"
        + "\n".join(f"  - {h}" for h in avoid_list)
        if avoid_list else ""
    )

    prompt = f"""Write ONE seamless, transportive 4-scene storytelling Reel script grounded strictly in the source facts below.

Topic: {topic}
Creative Angle: {frame['name']}
Transport Opening Rule: {frame['transport']}
Psychology Snap-Back Rule: {frame['psychology']}
Narrative Style: {hook_style}
Article title: {article_title}
Article context: {article_excerpt[:300]}
Verified source points:
{chr(10).join(fact_lines)}

{avoid_block}

STEP 1 — VERBALIZED SAMPLING ("candidates", 3 entries, low-probability creative tail):
Generate 3 radically different opening concepts (`probability` between 0.05 and 0.14):
- Candidate 1 (In Medias Res Sensory Scene): drop straight into an atmospheric everyday or cinematic moment unrelated to health.
- Candidate 2 (Craft / Nature / Acoustic Paradox): a surprising physical contrast from music, architecture, cooking, navigation, light, or nature.
- Candidate 3 (Human Perception / Social Illusion): a subtle quirk of how the mind misreads urgency, effort, or reward.
Each candidate has keys: `"angle"`, `"probability"`, `"hook"`, `"visual"`.

STEP 2 — SELECT & EXPAND THE SHARPEST WINNER ("selected"):
Choose the most visually magnetic, universally relatable (both men & women) candidate whose metaphor stays 100% pure on Beat 0, then expand ONLY that winner into `"selected"`:
1. BEAT 0 MUST TRANSPORT THE VIEWER AWAY FIRST: Stay 100% inside that world's own natural physics/verbs (zero wellness buzzwords like 'focus', 'protein', or 'workouts' inside Beat 0; grammatically complete).
2. BEAT 1 SNAPS THEM BACK WITH PSYCHOLOGY: Unpack why that exact mechanism mirrors their brain/body using real behavioral psychology (contrast effect, ego depletion, reward prediction error, decision fatigue, activation friction, loss aversion, or habit loops) tied straight to the article's mistake.
3. BEAT 2 DELIVERS THE PSYCHOLOGICAL REFRAME + CONCRETE SHIFT: Combine the mindset flip with the exact source-backed action step.
4. BEAT 3 CLOSES THE LOOP + BOOK BRIDGE: {book_instruction}
5. Beat lengths in `"selected"` (total Reel ~19-24 seconds):
   - "hook": Complete, vivid transportive opening line (5-11 words, <= 64 chars total, grammatically complete — NO "If..." fragments, NO greetings, NO "Chapter").
   - "hook_vo": Spoken imaginative opener setting up the visual world (7-11 words).
   - "twist_text": On-screen snap-back line connecting the metaphor to psychology & the topic (7-12 words).
   - "twist_vo": Spoken psychology reveal + snap-back onto the source problem (13-17 words, include one natural [pause] mid-beat).
   - "shift_text": Concrete practical brain/habit fix (7-12 words).
   - "shift_vo": Spoken actionable solution (12-16 words, include one natural [pause] mid-beat).
   - "cta_text": Memorable close naming the guide + comment keyword (7-12 words).
   - "cta_vo": Spoken close + natural book invite (11-16 words, include [pause] before the invite).
   - "visual_queries": Array of 4 short concrete stock-video search phrases (2-3 words each! E.g. ["rain hitting glass", "person staring laptop", "chopping fresh vegetables", "morning sunlight walk"] — query[0] visually films the imaginative opener cleanly!).

Return strictly valid JSON with top-level keys `"candidates"` and `"selected"`."""

    for _attempt in range(2):
        temp = 0.90 if _attempt == 0 else 0.72
        extra_note = (
            "" if _attempt == 0
            else "\n\nIMPORTANT: Pick a completely fresh metaphor (NEVER use engine, dam, bucket, clock, or soil), keep 'hook' <= 10 words and <= 60 characters, grammatically complete, zero medical claims."
        )
        data = llm.complete_json(prompt + extra_note, system=system, max_tokens=1150, temperature=temp)
        if not isinstance(data, dict):
            continue

        script = data.get("selected") if isinstance(data.get("selected"), dict) else data
        hook = " ".join(str(script.get("hook") or "").split()).strip()
        hook_vo = " ".join(str(script.get("hook_vo") or hook).split()).strip()
        twist_t = " ".join(str(script.get("twist_text") or "").split()).strip()
        twist_vo = " ".join(str(script.get("twist_vo") or "").split()).strip()
        shift_t = " ".join(str(script.get("shift_text") or "").split()).strip()
        shift_vo = " ".join(str(script.get("shift_vo") or "").split()).strip()
        cta_t = " ".join(str(script.get("cta_text") or "").split()).strip()
        cta_vo = " ".join(str(script.get("cta_vo") or "").split()).strip()

        if not all([hook, hook_vo, twist_t, twist_vo, shift_t, shift_vo, cta_t, cta_vo]):
            continue
        # The cliché floor applies on every attempt — a retry is no licence to
        # ship "a frozen car engine". Overlap with recent hooks stays soft, so
        # the last attempt prefers a slightly familiar hook over dropping back
        # to the template weaver.
        if _is_overused_trope(hook):
            continue
        if _attempt == 0 and _metaphor_overlaps_avoid(hook, avoid):
            continue

        # Scrub any overly strong phrasing cleanly before validation
        hook, _ = captions.scrub_claims(hook)
        hook_vo, _ = captions.scrub_claims(hook_vo)
        twist_t, _ = captions.scrub_claims(twist_t)
        twist_vo, _ = captions.scrub_claims(twist_vo)
        shift_t, _ = captions.scrub_claims(shift_t)
        shift_vo, _ = captions.scrub_claims(shift_vo)
        cta_t, _ = captions.scrub_claims(cta_t)
        cta_vo, _ = captions.scrub_claims(cta_vo)

        if any(t.rstrip().endswith(("...", "…")) or _TRAILING_INCOMPLETE.search(t) for t in (hook, twist_t, shift_t, cta_t)):
            continue
        if not psych_hooks.first_frame_ok(hook)[0]:
            continue
        if kw and kw not in cta_vo.upper():
            cta_vo = f"{cta_vo.rstrip('.')} — comment {kw} and I will send it."

        vq_raw = script.get("visual_queries")
        vqs = (
            [str(q).strip()[:50] for q in vq_raw if str(q).strip()][:4]
            if isinstance(vq_raw, list) else []
        )
        while len(vqs) < 4:
            defaults = _default_visual_queries(topic)
            vqs.append(defaults[len(vqs) % len(defaults)])

        topic_key = str(topic or "general").strip().lower()
        header_kicker = _TOPIC_TAGS.get(topic_key, topic_key.replace("_", " ").upper() or "HEALTH")
        stat_badge = _extract_stat_badge(atoms)
        visual_spec = {
            "arc_style": hook_style,
            "time_a": "01 · THE CATCH",
            "time_b": "02 · THE SHIFT",
            "bottle_note": _short_clause(twist_t, max_words=8, punctuate=True),
            "margin_quote": _short_clause(shift_t, max_words=11, punctuate=False),
            "chips": [_chip_phrase(twist_t, "THE HIDDEN CAUSE"), _chip_phrase(shift_t, "DAILY SHIFT")],
            "step_cards": [
                ("01", _short_clause(twist_t, max_words=9, punctuate=False), twist_t),
                ("02", _short_clause(shift_t, max_words=9, punctuate=False), shift_t),
                ("03", _short_clause(cta_t, max_words=9, punctuate=False), cta_t),
            ],
            "hero_stat": stat_badge or header_kicker,
            "visual_queries": vqs,
        }

        slides = [
            {
                "type": "cover",
                "text": hook,
                "support": _short_clause(twist_t, max_words=10, punctuate=False),
                "kicker": header_kicker,
                "chapter": header_kicker,
                "voiceover": hook_vo,
                "creative_strategy": hook_style,
                "promised_payoff_kind": "action",
                "visual_query": vqs[0],
                "visual_spec": visual_spec,
            },
            {
                "type": "body",
                "index": 1,
                "label": "THE CATCH",
                "text": twist_t,
                "support": _short_clause(twist_t, max_words=10, punctuate=False),
                "voiceover": twist_vo,
                "source_kind": "mistake",
                "source_quality": 0.9,
                "creative_strategy": hook_style,
                "visual_query": vqs[1],
                "product": None,
                "keyword": "",
            },
            {
                "type": "body",
                "index": 2,
                "label": "THE SHIFT",
                "text": shift_t,
                "support": _short_clause(shift_t, max_words=10, punctuate=False),
                "voiceover": shift_vo,
                "source_kind": "tip",
                "source_quality": 0.9,
                "creative_strategy": hook_style,
                "visual_query": vqs[2],
                "product": None,
                "keyword": "",
            },
            {
                "type": "cta",
                "index": 3,
                "label": "YOUR NEXT MOVE",
                "text": cta_t,
                "support": _short_clause(cta_t, max_words=10, punctuate=False),
                "voiceover": cta_vo,
                "source_kind": "tip",
                "source_quality": 0.9,
                "creative_strategy": hook_style,
                "visual_query": vqs[3],
                "product": product,
                "keyword": keyword,
            },
        ]

        full_txt = "\n".join(str(s.get(k) or "") for s in slides for k in ("text", "voiceover"))
        if captions.content_review_flags(full_txt):
            continue
        if virality.editorial_issues(slides, ""):
            continue
        return {"slides": slides}
    return None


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

    Prefers the live LLM storyline writer when configured for genuine narrative
    flow, visual scene cues, and natural book promotion; otherwise falls back to
    the hardened source-backed story weaver with zero chopped fragments.
    """
    del prefer_article_variation
    if hook_style not in psych_hooks.styles():
        hook_style = "specificity"

    llm_res = _craft_story_llm(
        topic=topic,
        hook_style=hook_style,
        article_title=article_title,
        article_excerpt=article_excerpt,
        atoms=atoms,
        product=product,
        keyword=keyword,
        avoid=avoid,
        seed_idx=seed_idx,
    )
    if llm_res and llm_res.get("slides"):
        return llm_res["slides"]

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

    b3_synthetic_cta = False
    if len(story_atoms) >= 3:
        b1_atom, b2_atom, b3_atom = story_atoms[0], story_atoms[1], story_atoms[2]
    else:
        b1_atom, b2_atom = story_atoms[0], story_atoms[1]
        b2_sents = re.split(r"(?<=[.!?])\s+", str(b2_atom.get("text") or "").strip())
        if (len(b2_sents) >= 2 and len(b2_sents[0].split()) >= 5
                and len(b2_sents[1].split()) >= 5):
            b2_atom = {**b2_atom, "text": b2_sents[0].strip()}
            b3_text_fallback = b2_sents[1].strip()
        else:
            b3_synthetic_cta = True
            kw_up = str(keyword or "").strip().upper()
            bk_lbl = _short_book_label(product)
            if kw_up and bk_lbl:
                b3_text_fallback = f"Grab {bk_lbl} when you comment {kw_up}."
            elif kw_up:
                b3_text_fallback = f"Comment {kw_up} below for the complete daily step guide."
            else:
                b3_text_fallback = f"Keep that simple {topic.replace('_', ' ')} shift steady every day."
        b3_atom = {**b2_atom, "kind": "step", "text": b3_text_fallback}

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
    if first_sent and len(first_sent) <= psych_hooks.MAX_HOOK_CHARS - 2 and len(first_sent.split()) <= 14 and not _TRAILING_INCOMPLETE.search(first_sent):
        hook_subject = first_sent
    else:
        for mw in (13, 12, 11, 10, 9, 8):
            cand = _short_clause(raw_subject, max_words=mw, punctuate=True, grace=0)
            if cand and len(cand) <= psych_hooks.MAX_HOOK_CHARS - 2 and not _TRAILING_INCOMPLETE.search(cand):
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

    topic_key = str(topic or "general").strip().lower()
    header_kicker = _TOPIC_TAGS.get(
        topic_key, topic_key.replace("_", " ").upper() or "HEALTH")

    b1_text = _short_clause(str(b1_atom.get("text") or "").strip(), max_words=18, punctuate=True)
    b2_text = _short_clause(str(b2_atom.get("text") or "").strip(), max_words=18, punctuate=True)
    b3_text = _short_clause(str(payoff_atom.get("text") or "").strip(), max_words=16, punctuate=True)
    if not all([b1_text, b2_text, b3_text]):
        return []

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
    vqs = _default_visual_queries(topic_key)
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
        "visual_queries": vqs,
    }

    hook_vo = _short_clause(hook, max_words=16, punctuate=True)
    beat1_lead = _BEAT1_LEADS.get(hook_style, "")
    beat2_lead = _BEAT2_LEADS.get(hook_style, "")
    vo_1 = _spoken_beat(b1_text, lead=beat1_lead if len(b1_text.split()) <= 11 else "", max_words=13)
    vo_2 = _spoken_beat(b2_text, lead=beat2_lead if len(b2_text.split()) <= 11 else "", max_words=13)
    vo_3 = _loop_closing_vo(
        "" if b3_synthetic_cta else b3_text,
        topic=topic, product=product, keyword=keyword, rng=rng,
    )
    if not vo_3:
        vo_3 = _short_clause(b3_text, max_words=13, punctuate=True)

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
            "visual_query": vqs[0],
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
            "visual_query": vqs[1],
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
            "visual_query": vqs[2],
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
            "support": b3_head,
            "voiceover": vo_3,
            "source_kind": str(payoff_atom.get("kind") or "tip"),
            "source_quality": _quality(payoff_atom),
            "creative_strategy": hook_style,
            "visual_query": vqs[3],
            "product": product,
            "keyword": keyword,
        },
    ]
    return slides
