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



# Hook/opening repair helpers. _complete_hook repairs a first frame that stops
# mid-sentence, which the model still does often enough to matter; the rest are
# its small, self-contained dependencies.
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

_SUBORDINATOR = re.compile(
    r"(?i)^(?:when|if|while|because|although|though|unless|after|before|since|"
    r"whenever|whereas|whether|once|despite|rather\s+than|in\s+case|"
    r"so\s+that|as)(?![A-Za-z])")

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

# A Reddit post opens a loop and closes it. The hook withholds the reason, and
# the last thing said returns to it -- that return is what makes the ending
# feel earned rather than an advert bolted onto a story. Checked by content
# words rather than by phrasing, so the writer is free to say it its own way.
_LOOP_STOPWORDS = frozenset({
    "about", "after", "again", "always", "another", "anything", "because",
    "been", "before", "being", "could", "every", "everyone", "finally",
    "first", "going", "have", "here", "into", "just", "keep", "kept",
    "knew", "know", "more", "most", "much", "myself", "never", "nobody",
    "nothing", "only", "other", "over", "really", "right", "same", "should",
    "since", "some", "still", "take", "than", "that", "their", "them", "then",
    "there", "these", "they", "thing", "things", "think", "this", "those",
    "time", "told", "took", "very", "want", "wanted", "were", "what", "when",
    "where", "which", "while", "with", "would", "your", "years", "year",
})


def _loop_stem(word: str) -> str:
    """Enough of a stem to match a callback that reuses a word loosely.

    "mornings" against "morning" and "sleeping" against "sleep" are the same
    callback; comparing the surface forms would miss both and drop a line that
    closes the loop perfectly well.
    """
    w = word.strip("'")
    # Strip until it settles. One pass is not enough and quietly breaks the
    # match it is here to make: "mornings" loses only its "s" and stops at
    # "morning", while "morning" goes straight to "morn", so the two forms
    # end up looking like different words.
    for _ in range(3):
        for suffix in ("ing", "ies", "ed", "es", "s"):
            if len(w) - len(suffix) >= 4 and w.endswith(suffix):
                w = (w[:-3] + "y") if suffix == "ies" else w[: -len(suffix)]
                break
        else:
            break
    return w


def _loop_words(text: str) -> set[str]:
    """The content words a callback could reach back to."""
    words = re.findall(r"[A-Za-z']{4,}", str(text or "").lower())
    return {_loop_stem(w) for w in words
            if w.strip("'") not in _LOOP_STOPWORDS}


def _closes_the_loop(hook: str, close: str) -> bool:
    """Does the closing line return to what the opening line opened?"""
    opened = _loop_words(hook)
    if not opened:
        return True
    return bool(opened & _loop_words(close))


def _loop_closing_vo(
    payoff_text: str,
    *,
    topic: str,
    product: dict[str, Any] | None,
    keyword: str,
    rng: random.Random,
    hook: str = "",
) -> str:
    """Close on the concrete takeaway and weave in the book keyword bridge when available.

    When the hook asked a question, the close answers it. Handing a viewer an
    unrelated keyword after posing a question they were never answered reads
    as a non-sequitur, and the ask is the one line that has to land.
    """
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
        if str(hook or "").strip().endswith("?"):
            return f"{core} [pause] Comment {kw} below and I will send you the answer."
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
# A run of three or more capitalised words reads, in a sales beat, as the name
# of a thing being sold.
_TITLE_RUN = re.compile(r"\b([A-Z][\w'&-]*(?:\s+(?:of|the|and|for|to|a|an|&)\s+|\s+)){2,}[A-Z][\w'&-]*")
# Only words that cannot begin a product name. "Understanding" very much can
# -- it began the invented title this guard exists to catch -- so it is absent.
_TITLE_RUN_SKIP = frozenset({
    "i", "it", "this", "that", "your", "you", "we", "our", "he", "she", "they",
    "but", "and", "the",
})


def _names_real_book(text: str, book_label: str) -> bool:
    """Does this beat name the actual product rather than an invented one?"""
    if not book_label:
        return True
    low = " ".join(str(text or "").lower().split())
    full = " ".join(book_label.lower().split())
    if full and full in low:
        return True
    # Enough of the distinctive words, in any order: a beat may name "the Clean
    # Eating & Meal Prep Playbook" without the "Busy Professional's" prefix and
    # still plainly be naming the real product.
    words = {w for w in re.findall(r"[a-z']{3,}", full) if w not in _TITLE_RUN_SKIP}
    if not words:
        return True
    seen = set(re.findall(r"[a-z']{3,}", low))
    hits = len(words & seen)
    return hits >= min(3, len(words)) and hits >= len(words) * 0.4


def _strip_invented_titles(text: str, book_label: str) -> str:
    """Replace any invented product name in a beat with the real one.

    The model happily announces "Understanding Blood Sugar and Daily Energy"
    as the guide when the actual product is the Clean Eating & Meal Prep
    Playbook. Inventing a title is the one thing this engine must never do, so
    any other title-shaped run in a book beat is rewritten to the real name.
    """
    if not book_label or not text:
        return text
    out = str(text)
    for match in list(_TITLE_RUN.finditer(out)):
        phrase = match.group(0).strip()
        if len(phrase.split()) < 3:
            continue
        if _names_real_book(phrase, book_label):
            continue
        if phrase.split()[0].lower() in _TITLE_RUN_SKIP and len(phrase.split()) < 4:
            continue
        out = out.replace(phrase, book_label, 1)
    return out


# Phrases that turn a first-person story into a testimonial for the product.
_RESULT_CLAIM = re.compile(
    r"(?i)\s*(?:and\s+)?(?:it|this|the (?:book|guide|plan))?\s*"
    r"(?:completely\s+|totally\s+|finally\s+)?"
    r"(?:changed my life|fixed (?:me|my|everything)|cured|healed me|"
    r"transformed my (?:life|body|skin)|melted away|"
    r"i lost \d+[^.]*|i dropped \d+[^.]*|my (?:skin cleared|acne cleared)[^.]*|"
    r"\d+\s*(?:weeks?|months?|days?|pounds?|kilos?|kg|lbs?)\s+later[^.]*)"
    r"[^.]*\.?",
)

# "your favourite local bookstore" slipped past a version of this that did not
# allow an adjective in the middle. These are digital guides from one Selar
# storefront; no high street sells them.
# Every route that sends a viewer somewhere the book is not. These are digital
# guides sold from one Selar storefront: there is no shelf to find them on and
# no other retailer carrying them, so "your local bookshop", "wherever you get
# your books" and "anywhere books are sold" are all false purchase information,
# not loose phrasing. Rewritten to the one route that works.
_LOCAL_STORE = re.compile(
    r"\b(?:your|a|the|any)\s+(?:\w+\s+){0,2}"
    r"local\s+(?:book\s?store|book\s?shop)\b"
    r"|\blocal\s+book\s?(?:store|shop)\b"
    r"|\byour\s+(?:\w+\s+){0,2}book\s?store\b"
    r"|\b(?:wherever|anywhere|where\s?ever)\s+(?:you\s+)?"
    r"(?:can\s+)?(?:get|buy|find|shop\s+for)\s+(?:your\s+|good\s+)?books?\b"
    r"|\b(?:wherever|anywhere)\s+books?\s+(?:are|is)\s+sold\b"
    r"|\bany\s+good\s+book\s?(?:store|shop)\b",
    re.IGNORECASE,
)


def _route_to_store(text: str) -> str:
    """Point a false purchase route at the one storefront that has the book.

    "at your local bookshop" swaps straight for "at our bookstore", but
    "wherever you get your books" is adverbial, so the noun phrase needs its
    own preposition or the line comes out as "look for it our bookstore".
    """
    def _swap(m: "re.Match[str]") -> str:
        head = m.group(0).lstrip().lower()
        if head.startswith(("wherever", "anywhere", "whereever")):
            return "in our bookstore"
        return "our bookstore"
    return _LOCAL_STORE.sub(_swap, str(text or ""))


_MENTIONS_PURCHASE_ROUTE = re.compile(
    r"(?i)\b(bookstore|book store|bio|profile|selar|shop|store)\b"
)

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
        "You are a storyteller writing first-person Reddit-style confessional posts, read aloud "
        "as ~90-second Instagram Reels for a health and habits channel. The voice is one ordinary "
        "person telling you what happened to them: plain, specific, a little self-deprecating, "
        "present-tense where it helps. Think r/getdisciplined or r/decidingtobebetter -- the texture "
        "of a real post, with small concrete details (the time on the clock, the third coffee, the "
        "excuse they used). NEVER open with mode-collapsed metaphor clichés ('cold engine', 'paper "
        "dam', 'leaky bucket') -- a Reddit post opens with a situation, not a metaphor. "
        "HARD RULES, no exceptions. The narrator may own the PROBLEM and the REALISATION. The "
        "narrator must NEVER claim a result from the book or from any change: no weight lost, no "
        "skin cleared, no energy fixed, no 'three weeks later', no before/after, no numbers of "
        "pounds or weeks, no diagnosis, no cure, no 'it changed my life'. The story ends at the "
        "point of deciding to learn more, NOT at an outcome. The book is a guide the narrator is "
        "turning to, never a thing that has already worked for them. Describe only what a guide of "
        "that title plainly covers. No 'buy now', no 'link in bio' inside the narration."
    )

    book_instruction = (
        f'Beats 3-4 bring in "{book_label}" as the practical guide this exact character needs, '
        f'and Beat 5 invites the purchase. Name the book in full once, say plainly what kind of '
        f'help it gives for THIS problem, and never promise an outcome.'
        if book_label
        else "Beats 3-5 land the practical resource and close the story."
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
Generate 3 radically different FIRST-PERSON opening lines, the kind that opens a Reddit post (`probability` between 0.05 and 0.14). Every one must be something a real person says about themselves. NO metaphors, NO similes, NO "like a ...", NO scene-setting about ships, towels, clay, engines or weather:
- Candidate 1 (The Admission): something slightly embarrassing they finally admit. e.g. "I told everyone I was a morning person. I was lying."
- Candidate 2 (The Thing I Blamed): the wrong thing they blamed for years. e.g. "For two years I blamed my job for how tired I was."
- Candidate 3 (The Small Humiliating Moment): one concrete moment that gave it away. e.g. "I fell asleep in a meeting I had called."
Each candidate has keys: `"angle"`, `"probability"`, `"hook"`, `"visual"`.
The `"hook"` MUST start with "I", "My", "We", "For", "Everyone", "Nobody" or a similar personal opening, and MUST NOT contain "like a", "as if", or any comparison to an object.

STEP 2 — SELECT & EXPAND THE SHARPEST WINNER ("selected"):
Pick the candidate that reads most like a real post someone would actually write, then expand ONLY that winner into `"selected"` as a SEVEN-BEAT first-person story of roughly 90 seconds:
1. BEAT 0 — THE LINE THAT STOPS THE SCROLL (0-6s): the post's opening confession, and it must OPEN A LOOP. State the admission and withhold the reason, so the viewer is left holding one specific unanswered question. First person, no metaphor, no greeting. e.g. "I told everyone I was a morning person. I was lying." (unanswered: why was she pretending?) or "I set twelve alarms and ignored every one. It was not laziness." (unanswered: then what was it?)
2. BEAT 1 — WHO I AM AND WHAT MY DAYS LOOK LIKE (6-22s): the ordinary setup, in concrete daily detail drawn from the source facts.
3. BEAT 2 — HOW IT GOT WORSE (22-40s): the spiral. What I kept doing, the excuses I made, what it started costing me. Specific, not abstract.
4. BEAT 3 — THE MOMENT IT BECAME UNDENIABLE (40-55s): the small embarrassing moment that made me stop pretending. One scene, concrete.
5. BEAT 4 — WHAT I ACTUALLY LEARNED (55-70s): the misconception I had, corrected by the source facts, and {book_instruction}
6. BEAT 5 — WHAT THE GUIDE COVERS (70-82s): what kind of practical help it lays out for THIS problem. Only what a guide of that title plainly covers. No promises.
7. BEAT 6 — CLOSE THE LOOP, THEN INVITE (82-95s): FIRST answer the exact question BEAT 0 left hanging, in one plain sentence that reuses the hook's own words, so the post lands where it started. THEN the warm, direct, honest invitation to get the guide from the bookstore. Not hypey. A story that never returns to its opening line reads as an advert stapled to an anecdote.
CRITICAL: the story ends at deciding to learn, NOT at a result. Never say the book worked, fixed, cured or changed anything for the narrator.
8. Beat lengths in `"selected"` (total narration 215-250 spoken words, ~90 seconds):
   - "hook": the opening confession, first person (6-14 words, <= 76 chars, grammatically complete).
   - "hook_vo": the same line spoken (7-15 words).
   - "character_text": on-screen line for the setup (5-12 words).
   - "character_vo": spoken setup, concrete daily detail (34-44 words, two [pause] marks).
   - "struggle_text": on-screen line for the spiral (5-12 words).
   - "struggle_vo": spoken spiral, what I kept doing and what it cost (38-48 words, two [pause] marks).
   - "breaking_text": on-screen line for the undeniable moment (5-12 words).
   - "breaking_vo": spoken breaking point, one concrete scene (32-42 words, one [pause]).
   - "book_text": on-screen line for what I learned (5-12 words).
   - "book_vo": spoken realisation plus the guide I turned to (34-44 words, one [pause]).
   - "value_text": on-screen line on what the guide covers (5-12 words).
   - "value_vo": spoken description of the practical help (26-34 words, one [pause]).
   - "cta_text": on-screen purchase invitation (5-12 words).
   - "close_loop": the spoken answer to the question BEAT 0 left open, reusing the hook's own words (8-16 words, first person, no claim about a result).
   - "cta_vo": spoken invitation (14-20 words, [pause] before the invite).
   - "visual_queries": Array of 7 short concrete stock-video search phrases (2-3 words each) matching each beat in order.

Return strictly valid JSON with top-level keys `"candidates"` and `"selected"`."""

    for _attempt in range(2):
        temp = 0.90 if _attempt == 0 else 0.72
        extra_note = (
            "" if _attempt == 0
            else "\n\nIMPORTANT: Pick a completely fresh metaphor (NEVER use engine, dam, bucket, clock, or soil), keep 'hook' <= 10 words and <= 60 characters, grammatically complete, zero medical claims."
        )
        data = llm.complete_json(prompt + extra_note, system=system, max_tokens=3000, temperature=temp)
        if not isinstance(data, dict):
            continue

        script = data.get("selected") if isinstance(data.get("selected"), dict) else data
        hook = " ".join(str(script.get("hook") or "").split()).strip()
        hook_vo = " ".join(str(script.get("hook_vo") or hook).split()).strip()
        def _beat(key: str, *fallbacks: str) -> str:
            for k in (key, *fallbacks):
                val = " ".join(str(script.get(k) or "").split()).strip()
                if val:
                    return val
            return ""

        # The older 4-beat key names stay as fallbacks: a model that answers in
        # the previous shape still yields a usable Reel instead of nothing.
        char_t = _beat("character_text", "twist_text")
        char_vo = _beat("character_vo", "twist_vo")
        strug_t = _beat("struggle_text", "shift_text")
        strug_vo = _beat("struggle_vo", "shift_vo")
        break_t = _beat("breaking_text")
        break_vo = _beat("breaking_vo")
        book_t = _beat("book_text")
        book_vo = _beat("book_vo")
        value_t = _beat("value_text")
        value_vo = _beat("value_vo")
        cta_t = _beat("cta_text")
        cta_vo = _beat("cta_vo")
        close_loop = _beat("close_loop", "loop_close", "callback")

        if not all([hook, hook_vo, char_t, char_vo, strug_t, strug_vo, cta_t, cta_vo]):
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
        _scrubbed = []
        for _part in (hook, hook_vo, char_t, char_vo, strug_t, strug_vo,
                      break_t, break_vo, book_t, book_vo, value_t, value_vo,
                      cta_t, cta_vo):
            _clean, _ = captions.scrub_claims(_part)
            _scrubbed.append(_clean)
        (hook, hook_vo, char_t, char_vo, strug_t, strug_vo,
         break_t, break_vo, book_t, book_vo, value_t, value_vo,
         cta_t, cta_vo) = _scrubbed

        # Never let a fabricated product name reach a Reel.
        if book_label:
            book_t = _strip_invented_titles(book_t, book_label)
            book_vo = _strip_invented_titles(book_vo, book_label)
            value_t = _strip_invented_titles(value_t, book_label)
            value_vo = _strip_invented_titles(value_vo, book_label)
            cta_t = _strip_invented_titles(cta_t, book_label)
            cta_vo = _strip_invented_titles(cta_vo, book_label)
            if book_vo and not _names_real_book(book_vo, book_label):
                book_vo = f"{book_vo.rstrip('.')}. That guide is {book_label}."
            if book_t and not _names_real_book(book_t, book_label):
                book_t = book_label

        # A first-person story must never become a testimonial: the narrator
        # owns the problem, never a result from the guide.
        for _name, _val in (("book_vo", book_vo), ("value_vo", value_vo),
                            ("cta_vo", cta_vo), ("break_vo", break_vo),
                            ("close_loop", close_loop)):
            if _RESULT_CLAIM.search(_val or ""):
                _val = _RESULT_CLAIM.sub("", _val)
                _val = " ".join(_val.split())
            if _name == "book_vo":
                book_vo = _val
            elif _name == "value_vo":
                value_vo = _val
            elif _name == "cta_vo":
                cta_vo = _val
            elif _name == "close_loop":
                close_loop = _val
            else:
                break_vo = _val

        _beats = (hook, char_t, strug_t, break_t, book_t, value_t, cta_t)
        if any(b.rstrip().endswith(("...", "…")) or _TRAILING_INCOMPLETE.search(b)
               for b in _beats if b):
            continue
        if not psych_hooks.first_frame_ok(hook)[0]:
            continue
        # The close is a purchase invitation now, not a DM keyword. A Reel
        # caption link is not clickable, so the spoken CTA points at the one
        # destination that works from a Reel: the bookstore link in the bio.
        if book_label and not _names_real_book(cta_vo, book_label):
            cta_vo = f"{cta_vo.rstrip('.')} — it is {book_label}."
        # "your local bookstore" is wrong: these are digital guides sold from
        # one Selar storefront. Keep the route honest and say it once.
        cta_vo = _route_to_store(cta_vo)
        cta_t = _route_to_store(cta_t)
        value_vo = _route_to_store(value_vo)
        if not _MENTIONS_PURCHASE_ROUTE.search(cta_vo):
            cta_vo = f"{cta_vo.rstrip('.')}. Tap the bookstore link in our bio."
        # Close the loop the hook opened, then invite. A callback that reaches
        # back to nothing in the opening line is not a callback, so it is
        # dropped rather than read out: a non-sequitur before the invitation
        # is worse than going straight to it.
        if close_loop and _closes_the_loop(hook, close_loop):
            if not _closes_the_loop(hook, cta_vo):
                cta_vo = f"{close_loop.rstrip('.')}. [pause] {cta_vo}"
        cta_vo = " ".join(cta_vo.split())

        vq_raw = script.get("visual_queries")
        vqs = (
            [str(q).strip()[:50] for q in vq_raw if str(q).strip()][:4]
            if isinstance(vq_raw, list) else []
        )
        while len(vqs) < 7:
            defaults = _default_visual_queries(topic)
            vqs.append(defaults[len(vqs) % len(defaults)])

        topic_key = str(topic or "general").strip().lower()
        header_kicker = _TOPIC_TAGS.get(topic_key, topic_key.replace("_", " ").upper() or "HEALTH")
        stat_badge = _extract_stat_badge(atoms)
        visual_spec = {
            "arc_style": hook_style,
            "time_a": "01 · THE CATCH",
            "time_b": "02 · THE SHIFT",
            "bottle_note": _short_clause(char_t, max_words=8, punctuate=True),
            "margin_quote": _short_clause(strug_t, max_words=11, punctuate=False),
            "chips": [_chip_phrase(char_t, "THE HIDDEN CAUSE"), _chip_phrase(strug_t, "DAILY SHIFT")],
            "step_cards": [
                ("01", _short_clause(char_t, max_words=9, punctuate=False), char_t),
                ("02", _short_clause(strug_t, max_words=9, punctuate=False), strug_t),
                ("03", _short_clause(cta_t, max_words=9, punctuate=False), cta_t),
            ],
            "hero_stat": stat_badge or header_kicker,
            "visual_queries": vqs,
        }

        def _body(idx, label, text, vo, vq, kind, prod=None):
            return {
                "type": "body",
                "index": idx,
                "label": label,
                "text": text,
                "support": _short_clause(text, max_words=10, punctuate=False),
                "voiceover": vo,
                "source_kind": kind,
                "source_quality": 0.9,
                "creative_strategy": hook_style,
                "visual_query": vq,
                "product": prod,
                "keyword": "",
            }

        slides = [
            {
                "type": "cover",
                "text": hook,
                "support": _short_clause(char_t, max_words=10, punctuate=False),
                "kicker": header_kicker,
                "chapter": header_kicker,
                "voiceover": hook_vo,
                "creative_strategy": hook_style,
                "promised_payoff_kind": "action",
                "visual_query": vqs[0],
                "visual_spec": visual_spec,
            },
            _body(1, "THE PERSON", char_t, char_vo, vqs[1], "mistake"),
            _body(2, "THE STRUGGLE", strug_t, strug_vo, vqs[2], "mistake"),
        ]
        if break_t and break_vo:
            slides.append(_body(3, "THE MOMENT", break_t, break_vo, vqs[3], "mistake"))
        # Beats 3 and 4 are the guide. They only exist when the model answered
        # in the six-beat shape; a 4-beat answer still renders, one beat shorter.
        if book_t and book_vo:
            slides.append(_body(len(slides), "WHAT I LEARNED", book_t, book_vo,
                                vqs[min(4, len(vqs) - 1)], "tip", product))
        if value_t and value_vo:
            slides.append(_body(len(slides), "WHAT IT COVERS", value_t, value_vo,
                                vqs[min(5, len(vqs) - 1)], "tip", product))
        slides.append({
            "type": "cta",
            "index": len(slides),
            "label": "GET THE GUIDE",
            "text": cta_t,
            "support": _short_clause(cta_t, max_words=10, punctuate=False),
            "voiceover": cta_vo,
            "source_kind": "tip",
            "source_quality": 0.9,
            "creative_strategy": hook_style,
            "visual_query": vqs[min(6, len(vqs) - 1)],
            "product": product,
            "keyword": keyword,
        })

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
        # Mark them as authored. Three things downstream ask this question
        # and two were answering it wrongly: _daily_targets skips its "best
        # point last" reshuffle for a written arc, because moving a beat to
        # the end of a story puts the closing ask in the middle; run.py
        # rewrite-queue uses it to tell a Reel the model wrote from one that
        # predates it; and the planner records it on the row so the dashboard
        # can say which posts the offline templates wrote. Untagged, the
        # reshuffle ran on authored stories and rewrite-queue could never
        # accept a replacement.
        return [{**slide, "written_by": "llm"} for slide in llm_res["slides"]]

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
    # A subject that is a finished instruction fails first_frame_ok, rightly:
    # "Start small, stay consistent" can be acted on without watching, so
    # there is nothing to stay for. But the whole story was then thrown away,
    # and with the model unavailable that meant any article whose strongest
    # atoms are imperative tips produced no Reel at all -- the offline path
    # returned nothing for two of every three posts tried.
    #
    # Repairing beats rejecting: a held post is one less post. Try the other
    # lines this article already gave us before giving up. Every candidate is
    # real article text or its title, so none of this invents a claim.
    if not hook or not psych_hooks.first_frame_ok(hook)[0]:
        seen_subjects = {str(hook_subject or "").strip().lower()}
        for cand_raw in [str(a.get("text") or "") for a in ordered] + [str(article_title or "")]:
            # Stopping at a word budget can cut "If you find yourself
            # constantly hungry, try protein first" down to its dependent
            # clause, and a first frame that is only an "If..." has no main
            # clause to land on. Take enough of the sentence to carry one:
            # a subordinate opener needs the comma and what follows it.
            cand_subject = ""
            for budget in (13, 17, 22, 28):
                attempt_subject = _short_clause(
                    cand_raw.strip(), max_words=budget, punctuate=True, grace=0)
                if not attempt_subject:
                    continue
                cand_subject = attempt_subject
                if not (_SUBORDINATOR.search(attempt_subject)
                        and "," not in attempt_subject):
                    break
            if _SUBORDINATOR.search(cand_subject) and "," not in cand_subject:
                continue
            key = cand_subject.strip().lower()
            if not cand_subject or key in seen_subjects:
                continue
            seen_subjects.add(key)
            for attempt in (
                psych_hooks.build(
                    effective_style,
                    topic=topic,
                    subject=cand_subject,
                    n_points=3,
                    payoff_word=payoff_word,
                    payoff_text=str(payoff_atom.get("text") or ""),
                    rng=rng,
                    avoid=avoid,
                ),
                psych_hooks._source_line(cand_subject),
            ):
                if attempt and psych_hooks.first_frame_ok(attempt)[0]:
                    hook = attempt
                    break
            else:
                continue
            break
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
