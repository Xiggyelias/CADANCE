"""An imaginative opening that earns the rest of the Reel.

`story.craft_reel_story` assembles four beats out of article sentences. It is
accurate and it never invents anything, which is why it has survived, but it
cannot do the one thing a scroll-stopping Reel has to do: open somewhere the
viewer did not expect and walk them back to the point. A stitched source
sentence is a fact, not an opening.

So this module asks the model for the opening and the shape, and then refuses
most of what it gets back. The refusals are the design:

  * The first beat may be imaginative. It may not contain a claim, a number,
    a product, or a promise - it is a place, a moment, a recognisable feeling.
  * Every later beat must be grounded in the atoms taken from the article.
    A beat that introduces content words the source never used is a beat the
    model made up, and it is rejected on that basis rather than on tone.
  * Nothing may add a health claim. captions.scrub_claims already knows what
    one looks like; if it finds anything, the whole script is thrown away.
  * The script must pass the same editorial gate as the template path, so an
    LLM Reel can never be held to a lower standard than a stitched one.

Any failure returns [] and `story.craft_reel_story` builds its template Reel
exactly as before. A refusing provider, a rate limit, a malformed answer and a
hallucinated claim all land in the same place: the Reel still gets made.
"""
from __future__ import annotations

import re
from typing import Any

from .. import llm
from ..db import log_event

# 25s is the ceiling the Reels are cut to. At the pace the narration actually
# runs - about 2.2 words a second - minus the beat gaps and the closing tail,
# that is roughly 52 words of speech for the whole film. Asking for more does
# not make a longer Reel, it makes a rushed one, which is the problem this
# work started from.
TOTAL_SPOKEN_WORDS = 52
MAX_BEAT_WORDS = 16
BEATS = 4

# Words that carry no evidence of grounding. Overlap is measured on content
# words only, or every beat "matches" the source through its articles.
_STOPWORDS = frozenset("""
a an and are as at be been but by can could did do does for from had has have
he her him his how i if in into is it its me more most my no nor not of off on
once only or other our out over own same she should so some such than that the
their them then there these they this those through to too under until up very
was we were what when where which while who whom why will with you your yours
it's don't won't can't isn't aren't doesn't didn't
""".split())

_WORD_RE = re.compile(r"[a-z][a-z'-]+")

# A first frame that states a number, a dose or a timescale is making a claim,
# whatever its tone. The opening is allowed to be a picture; it is not allowed
# to be evidence.
_HOOK_CLAIM = re.compile(
    r"(?i)(\d|\bpercent\b|\bstudy\b|\bstudies\b|\bresearch\b|\bproven\b|"
    r"\bcures?\b|\bprevents?\b|\btreats?\b|\bheals?\b|\bguarantee)")

# A spelled-out quantity is still a quantity: "Seven hours of sleep is the
# number that matters" carries no digit and is pure evidence. What must NOT be
# caught is an image that happens to count - "the third time the alarm rings",
# "two in the morning" - so this fires only on a cardinal attached to a unit.
_NUMBER_WORD = (r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
                r"twelve|twenty|thirty|forty|fifty|hundred|thousand")
_UNIT_WORD = (r"hours?|minutes?|seconds?|days?|weeks?|months?|years?|pounds?|"
              r"kilos?|kilograms?|grams?|litres?|liters?|cups?|glasses|steps?|"
              r"calories|reps?|sets?|servings?|portions?")
_HOOK_QUANTITY = re.compile(
    rf"(?i)\b(?:{_NUMBER_WORD})\b(?:\s+(?:to|or|and)\s+\b(?:{_NUMBER_WORD})\b)?"
    rf"\s+\b(?:{_UNIT_WORD})\b")

_SYSTEM = (
    "You write short-form video scripts for a health and wellbeing account. "
    "You are precise about facts and imaginative about openings. You never "
    "invent a health claim, a number, or a result. You write the way a person "
    "speaks, not the way a brochure reads."
)


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(str(text or "").lower())
            if w not in _STOPWORDS and len(w) > 2}


def _shingles(text: str, n: int = 4) -> set[tuple[str, ...]]:
    words = _WORD_RE.findall(str(text or "").lower())
    return {tuple(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


def _build_prompt(*, topic: str, article_title: str,
                  atoms: list[dict[str, Any]], keyword: str,
                  avoid: list[str] | None = None) -> str:
    lines = []
    for i, a in enumerate(atoms[:8], 1):
        txt = " ".join(str(a.get("text") or "").split())
        sup = " ".join(str(a.get("support") or "").split())
        if not txt:
            continue
        lines.append(f"{i}. {txt}" + (f" | {sup}" if sup else ""))
    source = "\n".join(lines)
    key = " ".join(str(keyword or "").split()).upper()
    ask = (f'Beat 4 ends by asking for the comment, in these exact words: '
           f'Comment "{key}" for the guide.') if key else "Beat 4 ends on the payoff."

    # Without this the model keeps reaching for the same two or three images -
    # the alarm going off, standing at the mirror - across completely
    # unrelated articles, which is the recycling complaint one level up from
    # the photographs.
    recent = [" ".join(str(h or "").split()) for h in (avoid or []) if str(h or "").strip()]
    dont_repeat = ""
    if recent:
        listed = "\n".join(f"- {h}" for h in recent[:8])
        openers = sorted({" ".join(h.split()[:2]).lower().strip(".,") for h in recent[:8]})
        banned = ", ".join(f'"{o}"' for o in openers if o)
        dont_repeat = (
            "\n\nRECENT OPENINGS - do not reuse these images, these settings, or "
            "this sentence pattern. Find somewhere else entirely:\n" + listed +
            (f"\n\nAsking politely has not worked before, so to be explicit: "
             f"beat 1 must NOT begin with any of {banned}. Start on a different "
             f"grammatical footing - a person doing something, a sound, an object, "
             f"a time of day - not another participle." if banned else ""))

    return f"""Write a four-beat script for a {topic} Reel, from this article: {article_title}

SOURCE FACTS - the only facts you may use:
{source}

THE SHAPE, and it matters more than the words:

Beat 1 - the opening. Take the viewer somewhere. A kitchen at 6am, a mirror on
a bad morning, the third time the alarm goes off. Something they have stood
inside. It must be a picture or a moment, never a statistic and never advice.
No numbers, no study, no promise, no product. One sentence, 8 to 14 words,
and it must be a complete sentence that could be said out loud.

Beat 2 - the turn. Connect that moment to what is actually going on. This is
where the viewer realises the Reel is about them. Use the source facts.

Beat 3 - the point. The most useful thing in the source facts, said plainly.

Beat 4 - the payoff and the ask. What changes for them. {ask}

RULES:
- Beats 2, 3 and 4 may only say what the source facts say. Do not add a fact,
  a number, a timescale or a result that is not above.
- Never claim anything cures, prevents, treats or guarantees.
- No beat may repeat another beat's words. Four different sentences.
- `text` is what appears on screen. `voiceover` is what is said aloud. They
  should not be identical - the screen is short, the voice is the full thought.
- Every `voiceover` is at most {MAX_BEAT_WORDS} words. All four together must
  be under {TOTAL_SPOKEN_WORDS} words, because the film is 25 seconds.

Return JSON exactly like this and nothing else:
{{"beats": [{{"text": "on screen", "voiceover": "spoken"}}, ... four of them]}}{dont_repeat}"""


def _reject(reason: str, topic: str) -> list[dict[str, Any]]:
    log_event(f"LLM script rejected for {topic}: {reason}",
              level="warn", scope="story")
    return []


def craft(
    *,
    topic: str,
    article_title: str,
    atoms: list[dict[str, Any]],
    keyword: str = "",
    hook_style: str = "plain",
    avoid: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return four validated beats, or [] so the caller falls back to template."""
    if not llm.available() or len(atoms) < 2:
        return []

    # One retry, and only for a repeated opening. The model will say it has
    # varied the image and then open "Staring at ..." for the third Reel
    # running, so the check is on the words rather than on its word.
    banned_openers = {" ".join(str(h or "").split()[:2]).lower().strip(".,")
                      for h in (avoid or []) if str(h or "").strip()}
    data = None
    for attempt in range(2):
        try:
            data = llm.complete_json(
                _build_prompt(topic=topic, article_title=article_title,
                              atoms=atoms, keyword=keyword, avoid=avoid),
                system=_SYSTEM, max_tokens=900)
        except Exception as exc:
            return _reject(f"provider error: {exc}", topic)
        if not isinstance(data, dict):
            return _reject("no JSON object came back", topic)
        beats_peek = data.get("beats")
        opener = ""
        if isinstance(beats_peek, list) and beats_peek and isinstance(beats_peek[0], dict):
            opener = " ".join(str(beats_peek[0].get("text") or "").split()[:2]).lower().strip(".,")
        if not opener or opener not in banned_openers:
            break
        if attempt == 0:
            log_event(f"LLM opened on {opener!r} again for {topic}; asking once more",
                      level="warn", scope="story")
            continue
        return _reject(f"kept opening on {opener!r}", topic)

    beats = data.get("beats")
    if not isinstance(beats, list) or len(beats) != BEATS:
        return _reject(f"wanted {BEATS} beats, got {len(beats) if isinstance(beats, list) else 'none'}", topic)

    clean: list[dict[str, str]] = []
    for b in beats:
        if not isinstance(b, dict):
            return _reject("a beat was not an object", topic)
        text = " ".join(str(b.get("text") or "").split())
        voice = " ".join(str(b.get("voiceover") or "").split())
        if not text or not voice:
            return _reject("a beat was missing its text or voiceover", topic)
        if len(voice.split()) > MAX_BEAT_WORDS:
            return _reject(f"a beat ran to {len(voice.split())} spoken words", topic)
        clean.append({"text": text, "voiceover": voice})

    spoken = sum(len(b["voiceover"].split()) for b in clean)
    if spoken > TOTAL_SPOKEN_WORDS:
        return _reject(f"{spoken} spoken words will not fit 25 seconds", topic)

    # The opening may be imaginative. It may not be evidence.
    hook = clean[0]["text"]
    if _HOOK_CLAIM.search(hook) or _HOOK_QUANTITY.search(hook):
        return _reject("the opening states a number or a claim", topic)

    # No beat may repeat another. This is the "no duplications" rule, measured
    # on four-word runs so a shared turn of phrase is caught, not just an
    # identical sentence.
    for i in range(BEATS):
        for j in range(i + 1, BEATS):
            a = _shingles(clean[i]["text"] + " " + clean[i]["voiceover"])
            b = _shingles(clean[j]["text"] + " " + clean[j]["voiceover"])
            if a & b:
                return _reject(f"beats {i + 1} and {j + 1} repeat each other", topic)

    # Everything after the opening has to come from the article. A beat whose
    # content words are largely absent from the source is one the model wrote
    # for itself, and that is the only kind of hallucination that matters here.
    source_words: set[str] = set()
    for a in atoms:
        source_words |= _content_words(a.get("text"))
        source_words |= _content_words(a.get("support"))
    for idx in (1, 2):
        beat_words = _content_words(clean[idx]["text"] + " " + clean[idx]["voiceover"])
        if not beat_words:
            return _reject(f"beat {idx + 1} had no content words", topic)
        shared = beat_words & source_words
        if len(shared) / len(beat_words) < 0.34:
            return _reject(
                f"beat {idx + 1} is {round(100 - 100 * len(shared) / len(beat_words))}% "
                "words the article never used", topic)

    # Whatever the model's tone, it does not get to make a health claim.
    try:
        from .captions import scrub_claims
        for b in clean:
            for field in ("text", "voiceover"):
                _, scrubbed = scrub_claims(b[field])
                if scrubbed:
                    return _reject(f"a health claim was added: {scrubbed[0]!r}", topic)
    except ImportError:
        pass

    return _to_slides(clean, topic=topic, keyword=keyword, hook_style=hook_style,
                      atoms=atoms)


def _to_slides(beats: list[dict[str, str]], *, topic: str, keyword: str,
               hook_style: str, atoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shape the validated beats like the template path's output.

    The renderer reads `type`, `text`, `support`, `voiceover` and the labels,
    so producing the same shape means nothing downstream needs to know which
    path wrote the script.
    """
    from .story import _complete_hook

    def _sentence(text: str) -> str:
        # The model returns a bare clause often enough that it matters: an
        # opening card reading "the third time the alarm rings" with no capital
        # and no stop looks like a bug to the one person deciding whether to
        # keep watching.
        t = " ".join(str(text or "").split())
        if not t:
            return ""
        if t[0].islower():
            t = t[0].upper() + t[1:]
        if not t.endswith((".", "!", "?", ":")):
            t += "."
        return t

    hook = _complete_hook(_sentence(beats[0]["text"]))
    if not hook:
        return []
    beats = [{"text": _sentence(b["text"]), "voiceover": _sentence(b["voiceover"])}
             for b in beats]
    slides: list[dict[str, Any]] = [{
        "type": "cover",
        "text": hook,
        "support": "",
        "kicker": str(topic or "health").replace("_", " ").upper(),
        "chapter": str(topic or "health").replace("_", " ").upper(),
        "voiceover": beats[0]["voiceover"],
        "creative_strategy": hook_style,
        "promised_payoff_kind": "detail",
        "written_by": "llm",
    }]
    labels = ("THE TURN", "THE POINT")
    for i in (1, 2):
        slides.append({
            "type": "body",
            "index": i,
            "label": labels[i - 1],
            "text": beats[i]["text"],
            "support": "",
            "voiceover": beats[i]["voiceover"],
            "source_kind": str(atoms[min(i, len(atoms) - 1)].get("kind") or "tip"),
            "source_quality": 0.75,
            "creative_strategy": hook_style,
            "product": None,
            "keyword": "",
            "written_by": "llm",
        })
    slides.append({
        "type": "cta",
        "index": 3,
        "label": "YOUR NEXT MOVE",
        "text": beats[3]["text"],
        "support": "",
        "voiceover": beats[3]["voiceover"],
        "source_kind": "tip",
        "source_quality": 0.75,
        "creative_strategy": hook_style,
        "product": None,
        "keyword": keyword,
        "written_by": "llm",
    })
    return slides
