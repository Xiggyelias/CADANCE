"""Score whether a post is clear, concise, and delivers its promised payoff.

The score checks the first-frame text and rendered contrast, the speed of the
first useful detail, source-backed copy density, and whether an anticipation
hook's payoff is last. It is an editing aid, not a prediction of reach. Where
results are available, an account-level prior adds context without turning a
heuristic score into a guarantee.
"""
from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

from ..config import settings
from ..db import q1

# A reel that opens on the hook has about three seconds. These are the numbers
# that fall out of that: a line long enough to say something, short enough to
# finish reading before the thumb moves.
IDEAL_HOOK_CHARS = (28, 72)
IDEAL_HOOK_WORDS = (5, 12)

# Words that promise a payoff. If the hook uses one, the body has to contain
# something that looks like the payoff, or the post is bait.
PROMISE = re.compile(
    r"(?i)\b(last one|the last|stay (?:for|to)|at the end|number \d|"
    r"comes last|final beat|the (?:third|fourth|fifth)|save this)\b")

@dataclass
class Weakness:
    """One concrete problem, and the change that would fix it."""

    part: str          # hook | hold | spread
    issue: str
    fix: str
    cost: int          # points this is costing, 0-40


@dataclass
class Prediction:
    hook: int = 0
    hold: int = 0
    spread: int = 0
    score: int = 0                      # the blended 0-100 figure
    prior: float | None = None          # what this account's own results say
    weaknesses: list[Weakness] = field(default_factory=list)
    measured_frames: bool = False

    @property
    def weakest(self) -> Weakness | None:
        return max(self.weaknesses, key=lambda w: w.cost, default=None)

    def to_json(self) -> dict[str, Any]:
        return {
            "score": self.score, "hook": self.hook, "hold": self.hold,
            "spread": self.spread, "prior": self.prior,
            "measured_frames": self.measured_frames,
            "weaknesses": [w.__dict__ for w in self.weaknesses],
        }


_SERIAL_OR_BAIT = re.compile(
    r"(?i)(?:\b(?:part|episode|chapter)\s*#?\s*\d+\s*(?:of|/)\s*\d+\b|"
    r"(?:^|[:–—-])\s*\d+\s*(?:of|/)\s*\d+\b)|"
    r"follow for (?:the )?(?:next )?(?:part|episode)|follow so part|follow the series|"
    r"the price of getting this wrong|every week you keep this up costs|"
    r"get this wrong for a month|one thing cancels it out|"
    r"save this before the last one|you(?:'|’)ve been told the wrong thing|"
    r"the advice everyone repeats.{0,20}wrong"
)
_META_HOOK = re.compile(
    r"(?i)\b(source-backed|the source says|the useful detail comes last|"
    r"waiting at the end|one useful detail|the practical detail is waiting)\b"
)
_PROMO_ONLY = re.compile(
    r"(?i)\b(link in bio|fuller? blueprint|chapter\s+(?:one|two|three|\d+)|"
    r"follow for (?:the )?(?:next )?(?:part|episode)|buy now|shop now)\b"
)
_INCOMPLETE_CLAUSE = re.compile(
    r"(?i)(?:^(?:if|unless|although|though|while|when|because|since|after|before|whereas|whenever|whether|once|despite)\b[^,]+[.!?]?$|"
    r"^(?:finally|moreover|furthermore|additionally|secondly|thirdly|meanwhile|however|therefore|consequently),?\s+|"
    r"\b(?:of|with|for|to|and|or|but|consistent|regular|healthy|daily|sharp|proper|essential|effective|"
    r"and\s+depends|and\s+varies|can\s+(?:restore|support|help|improve|reduce|provide|prevent|build)|"
    r"to\s+(?:support|improve|maintain|prevent|reduce|build|restore|protect))\.?$)"
)


def editorial_issues(slides: list[dict[str, Any]], caption: str = "") -> list[str]:
    """Hard holds for serial teasers and Reels with no real payoff."""
    items = list(slides or [])
    if not items:
        return ["There is no Reel script to review."]

    def beat_copy(slide: dict[str, Any]) -> str:
        # The visible hook stays concise while the source-backed explanation
        # may live in support or voiceover. Include all viewer-facing copy so
        # a useful narrated Reel is not held as an empty payoff.
        return " ".join(
            str(slide.get(key) or "").strip()
            for key in ("text", "body", "support", "voiceover", "spoken")
            if str(slide.get(key) or "").strip()
        )

    hook = str(items[0].get("text") or items[0].get("body") or "").strip()
    all_copy = "\n".join([
        hook, str(caption or ""),
        *[beat_copy(s) for s in items[1:]],
    ])
    issues: list[str] = []
    if _SERIAL_OR_BAIT.search(all_copy):
        issues.append("The post uses a serial tease or engagement bait instead of delivering a complete idea now.")
    if _META_HOOK.search(hook):
        issues.append("The opening talks about the source instead of giving viewers a reason to watch.")
    if _INCOMPLETE_CLAUSE.search(hook):
        issues.append("The opening line ends mid-thought or lacks its main clause.")
    try:
        from .hooks import first_frame_ok
        ok, reason = first_frame_ok(hook)
        if not ok:
            issues.append(f"The first frame needs a clearer opening: {reason}.")
    except Exception:
        pass
    useful = [
        beat_copy(s)
        for s in items[1:]
        if len(beat_copy(s).split()) >= 6
        and not _PROMO_ONLY.search(beat_copy(s))
    ]
    if not useful:
        issues.append("The Reel has no concrete source point after the hook.")
    promised_action = items[0].get("promised_payoff_kind") == "action"
    final = items[-1] if len(items) > 1 else {}
    if promised_action and final.get("source_kind") not in ("tip", "step"):
        issues.append("The hook promises an action, but the last beat does not deliver one.")
    clash = _quantity_clash(items)
    if clash:
        issues.append(
            "The beats give different numbers for the same thing: "
            + clash + ".")
    return issues


# A quantity and the thing it measures, e.g. "20 minutes", "30 grams".
_QUANTITY = re.compile(
    r"(?i)\b(\d{1,3})\s*(minutes?|mins?|hours?|grams?|g|litres?|liters?|"
    r"glasses|cups|steps|reps|sets|days?|weeks?|times)\b")

# Units that are really the same measure, so 20 "mins" clashes with 30 "minutes".
_UNIT_ALIAS = {
    "min": "minutes", "mins": "minutes", "minute": "minutes",
    "hour": "hours", "gram": "grams", "g": "grams",
    "litre": "litres", "liter": "litres", "liters": "litres",
    "cup": "cups", "glass": "glasses", "step": "steps",
    "rep": "reps", "set": "sets", "day": "days", "week": "weeks",
}


def _quantity_clash(items: list[dict[str, Any]]) -> str:
    """Name a unit the Reel gives two different numbers for, or "".

    A script that says walk twenty minutes, then thirty, then fifteen has not
    given the viewer one instruction three times - it has given three, and the
    viewer leaves with none of them. This is the kind of thing a bandit can
    never learn its way out of, because every arm produces it equally, so it
    has to be caught before the Reel is built.

    Ranges are read as a range, not as two rival figures: "20 or 25 minutes"
    is one instruction, and only a *different* instruction elsewhere clashes
    with it.
    """
    seen: dict[str, set[int]] = {}
    for slide in items:
        copy = " ".join(
            str(slide.get(key) or "")
            for key in ("text", "body", "support", "voiceover", "spoken"))
        # Collapse "20 or 25 minutes" / "20-25 minutes" to its lower bound, so
        # a stated range counts once rather than as a disagreement with itself.
        copy = re.sub(r"(?i)\b(\d{1,3})\s*(?:or|to|-|–)\s*(\d{1,3})\s*(?=\w)",
                      r"\1 ", copy)
        for amount, unit in _QUANTITY.findall(copy):
            key = _UNIT_ALIAS.get(unit.lower(), unit.lower())
            seen.setdefault(key, set()).add(int(amount))
    for unit, amounts in seen.items():
        if len(amounts) > 1:
            figures = ", ".join(str(a) for a in sorted(amounts))
            return f"{figures} {unit}"
    return ""


# ── the hook: does it survive three seconds ─────────────────────────────────
def score_hook(hook: str, *, frames: dict[str, float] | None = None
               ) -> tuple[int, list[Weakness]]:
    text = " ".join(str(hook or "").split())
    out: list[Weakness] = []
    if not text:
        return 0, [Weakness("hook", "there is no opening line",
                            "give the first frame a complete sentence", 40)]

    score = 40          # a readable, complete line starts here and earns up
    n_chars, n_words = len(text), len(text.split())

    if n_chars > IDEAL_HOOK_CHARS[1]:
        over = n_chars - IDEAL_HOOK_CHARS[1]
        cost = min(18, 4 + over // 6)
        score -= cost
        out.append(Weakness("hook", f"{n_chars} characters is more than most "
                                    "people finish in three seconds",
                            f"cut about {over} characters", cost))
    elif n_chars < IDEAL_HOOK_CHARS[0]:
        score -= 6
        out.append(Weakness("hook", "too short to say anything specific",
                            "name the thing it is about", 6))

    if n_words > IDEAL_HOOK_WORDS[1]:
        score -= 6
        out.append(Weakness("hook", f"{n_words} words reads as a sentence, "
                                    "not a hook",
                            "say it in twelve words or fewer", 6))

    if re.match(r"(?i)^(hi|hey|hello|so|ok|okay|today|in this video|welcome)\b", text):
        score -= 20
        out.append(Weakness("hook", "opens on throat-clearing",
                            "delete the first few words and start on the claim", 20))

    if _SERIAL_OR_BAIT.search(text):
        score -= 28
        out.append(Weakness("hook", "the opening depends on a series or engagement prompt",
                            "make the post complete and useful on its own", 28))
    if _META_HOOK.search(text):
        score -= 20
        out.append(Weakness("hook", "the opening describes the source instead of the viewer's question",
                            "lead with the specific problem or useful point", 20))

    # What the rendered first frames actually look like.
    if frames:
        score, extra = _apply_frame_evidence(score, frames)
        out.extend(extra)

    return max(0, min(100, score)), out


def _apply_frame_evidence(score: int, f: dict[str, float]
                          ) -> tuple[int, list[Weakness]]:
    """Fold in what the opening frames measured.

    A hook can read perfectly and still be invisible: pale text on a pale
    background, or a first second with nothing moving in it. These are the two
    failures that the script alone cannot show.
    """
    out: list[Weakness] = []

    contrast = f.get("contrast", 0.0)          # 0-1, luminance spread
    motion = f.get("motion", 0.0)              # 0-1, change over the first 0.4s
    ink = f.get("ink", 0.0)                    # 0-1, share of frame carrying text

    legible = contrast >= 0.3 and ink >= 0.02

    if contrast < 0.18:
        score -= 12
        out.append(Weakness("hook", "the first frame is low contrast — the "
                                    "words are there but hard to read at speed",
                            "darken the backdrop behind the cover line", 12))
    elif contrast > 0.3:
        score += 5

    if ink < 0.01:
        score -= 14
        out.append(Weakness("hook", "the first frame is nearly empty — the "
                                    "hook arrives after the viewer has gone",
                            "put the full cover line on frame zero", 14))

    # Motion is worth points, but it is not the only way to stop a thumb and
    # it is the weaker one. A card whose whole hook is readable at frame zero
    # has already made its case; animating it adds polish, not comprehension.
    # So low motion is only a fault when the frame is ALSO not saying anything
    # — neither moving nor legible is the actual failure, and treating a
    # strong static card as a defect would push the renderer toward motion for
    # its own sake, which costs the thing that matters.
    if legible:
        score += 6
    elif motion < 0.015:
        score -= 8
        out.append(Weakness("hook", "the opening neither moves nor reads — "
                                    "there is nothing to stop on",
                            "put the whole cover line on frame zero, in high "
                            "contrast, or start the animation there", 8))

    if motion > 0.05:
        score += 4

    # The scroll-past pattern, and the one the other measures are blind to: a
    # frame that reads perfectly and shows nothing. High ink over flat fill is
    # a caption card, and a caption card announces itself as marketing before
    # a single word has been read — which is the decision the viewer is
    # actually making in that first quarter second. Only penalised when the
    # frame is carrying real type (ink), because an empty frame is already
    # caught above and should not be charged twice.
    texture = f.get("texture")
    if texture is not None:
        if texture < 0.35 and ink >= 0.02:
            # Flat for one of two opposite reasons, and saying the wrong one
            # sends the fix in the wrong direction. Measured across this
            # account's reels, the ones that fail here are almost all real
            # photographs shot at a mean luminance under 0.18 — not caption
            # cards at all. Telling the renderer to "use a photograph" when it
            # already is one is how a metric starts lying.
            if f.get("lum", 1.0) < 0.22:
                score -= 10
                out.append(Weakness("hook", "the opening is too dark to "
                                            "register — there is a real scene "
                                            "there and none of it reads on a "
                                            "phone held outdoors",
                                    "lift the scene exposure before the type "
                                    "goes on", 10))
            else:
                score -= 10
                out.append(Weakness("hook", "the opening is a caption card — "
                                            "it reads cleanly but there is "
                                            "nothing behind the words to look "
                                            "at",
                                    "open on the scene photograph, full bleed, "
                                    "and let the line arrive over it", 10))
        elif texture > 0.55:
            score += 7

    return score, out


# ── the hold: does the body earn the watch ──────────────────────────────────
def score_hold(slides: list[dict[str, Any]], *, hook_style: str = "",
               ) -> tuple[int, list[Weakness]]:
    out: list[Weakness] = []
    bodies = [str(s.get("body") or s.get("text") or "") for s in slides[1:]]
    bodies = [b for b in bodies if b.strip()]

    if not bodies:
        return 10, [Weakness("hold", "there is nothing after the hook",
                             "add at least two concrete points", 40)]

    score = 45

    # Time to the first useful thing. One slide of preamble is one slide too
    # many at this length.
    first = bodies[0]
    if len(first.split()) >= 5:
        score += 12
    else:
        out.append(Weakness("hold", "the second frame does not yet say "
                                    "anything useful",
                            "lead with the first real point", 12))

    n = len(bodies)
    if 3 <= n <= 6:
        score += 14
    elif n == 2:
        score += 6
        out.append(Weakness("hold", "only two points — thin for the length",
                            "three to five lands best", 8))
    elif n > 7:
        score -= 8
        out.append(Weakness("hold", f"{n} points is more than anyone retains",
                            "cut to the five that matter", 8))

    # Density: short, concrete lines hold; paragraphs do not.
    avg = sum(len(b.split()) for b in bodies) / max(1, n)
    if avg <= 14:
        score += 10
    elif avg > 22:
        score -= 10
        out.append(Weakness("hold", f"{avg:.0f} words per frame is reading, "
                                    "not watching",
                            "cut each line to about twelve words", 10))

    concrete = sum(1 for b in bodies if len(b.split()) >= 6)
    if concrete >= max(1, n // 2):
        score += 8
    else:
        out.append(Weakness("hold", "the points are too general",
                            "use concrete details supported by the source", 8))

    # A promise made in the hook has to be kept at the end.
    hook_text = str(slides[0].get("body") or slides[0].get("text") or "") if slides else ""
    if PROMISE.search(hook_text) or hook_style in ("anticipation", "number"):
        body_slides = [s for s in slides[1:] if str(s.get("body") or s.get("text") or "").strip()]

        def payoff_weight(slide: dict[str, Any]) -> tuple[float, int]:
            try:
                quality = float(slide.get("source_quality") or 0.0)
            except (TypeError, ValueError):
                quality = 0.0
            return quality, len(str(slide.get("body") or slide.get("text") or "").split())

        promised_action = bool(slides and slides[0].get("promised_payoff_kind") == "action")
        if promised_action:
            fulfilled = bool(body_slides and body_slides[-1].get("source_kind") in ("tip", "step"))
        else:
            strongest = max(body_slides, key=payoff_weight, default=None)
            fulfilled = bool(body_slides and body_slides[-1] is strongest)
        if fulfilled:
            score += 10
        else:
            out.append(Weakness("hold", "the hook promises the best point is "
                                        "last, and it is not",
                                "move the strongest point to the final frame", 16))
            score -= 16

    return max(0, min(100, score)), out


# ── the spread: is there a reason to send, save or return ───────────────────
def score_spread(slides: list[dict[str, Any]], caption: str, *,
                 cta_keyword: str = "", series: Any = None,
                 ) -> tuple[int, list[Weakness]]:
    out: list[Weakness] = []
    score = 40
    cap = str(caption or "")

    # Reward a grounded, useful detail without requiring an engagement prompt
    # or a numerically formatted list.
    bodies = [str(s.get("body") or s.get("text") or "") for s in slides[1:]]
    if any(len(b.split()) >= 8 for b in bodies):
        score += 10
    else:
        out.append(Weakness("spread", "the post needs a useful, specific detail",
                            "add a detail supported by the source", 10))

    if _SERIAL_OR_BAIT.search("\n".join([cap, *bodies])):
        score -= 18
        out.append(Weakness("spread", "the caption withholds the idea for a later part",
                            "deliver the complete point in this post", 18))

    if len(cap) < 60:
        score -= 6
        out.append(Weakness("spread", "the caption is too thin to rank for "
                                      "anything",
                            "two or three lines, in the words people search", 6))

    return max(0, min(100, score)), out


# ── the rendered file ───────────────────────────────────────────────────────
def measure_frames(video_path: str) -> dict[str, float]:
    """Look at what the first half second actually shows.

    Deliberately cheap: two frames through ffmpeg and a little arithmetic in
    Pillow. This runs on every reel on a small box, so it may not cost more
    than a render already does.
    """
    try:
        from PIL import Image, ImageStat
    except Exception:
        return {}

    out: dict[str, float] = {}
    frames = []
    for at in ("0.04", "0.45"):
        try:
            proc = subprocess.run(
                [settings().ffmpeg_bin, "-v", "error", "-ss", at, "-i", video_path,
                 "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, timeout=25,
            )
            if proc.returncode != 0 or not proc.stdout:
                continue
            import io
            frames.append(Image.open(io.BytesIO(proc.stdout)).convert("L")
                          .resize((160, 284)))
        except Exception:
            continue

    if not frames:
        return out

    stat = ImageStat.Stat(frames[0])
    # Luminance spread, normalised. A frame of flat mid-grey scores near zero.
    out["contrast"] = min(1.0, (stat.stddev[0] if stat.stddev else 0) / 80.0)

    # Overall brightness, which decides whether a flat frame is flat because it
    # carries no picture or because the picture is too dark to see. Those need
    # opposite fixes, so the two must not be reported as one fault.
    out["lum"] = (stat.mean[0] if stat.mean else 0) / 255.0

    # Ink: how much of the frame is far from the background level. Text on a
    # backdrop reads as a small, high-deviation minority of pixels.
    px = list(frames[0].getdata())
    bg = stat.median[0] if stat.median else 0
    out["ink"] = sum(1 for v in px if abs(v - bg) > 60) / max(1, len(px))

    # Photographic detail, which `ink` and `contrast` between them cannot see.
    # A caption card — flat fills, a dark panel, big type — is nearly identical
    # to a blurred copy of itself. A photograph is not. Both can score high ink
    # and good contrast, so by the existing measures a typography card looks
    # like a strong opening; on a phone it looks like an advert, and the thumb
    # keeps going.
    #
    # Calibrated on this account's own output: a synthetic flat caption card
    # measures 0.021 raw, rendered slides carrying a real scene 0.043-0.062,
    # and two of three sampled reels opened at or below the flat card — one at
    # 0.0013, which is a frame with essentially nothing in it. Scaled by 16 so
    # that a flat card lands near a third and a photographic frame near one.
    try:
        from PIL import ImageFilter
        blurred = frames[0].filter(ImageFilter.GaussianBlur(2))
        bp = list(blurred.getdata())
        raw = sum(abs(x - y) for x, y in zip(px, bp)) / (len(px) * 255.0)
        out["texture"] = min(1.0, raw * 16.0)
        blurred.close()
    except Exception:
        pass

    if len(frames) > 1:
        a, b = list(frames[0].getdata()), list(frames[1].getdata())
        diff = sum(abs(x - y) for x, y in zip(a, b)) / (len(a) * 255.0)
        out["motion"] = min(1.0, diff)

    return out


# ── what this account's own audience has said ───────────────────────────────
def account_prior(account_id: int, *, topic: str, fmt: str,
                  hook_style: str) -> float | None:
    """The observed reward rate for this kind of post, or None if untested.

    Returned as a 0-1 figure and only once the arm has been tried enough times
    to mean anything. Before that the heuristic stands alone — which is correct:
    a prior built on two posts is noise wearing a number.
    """
    row = q1(
        """SELECT alpha, beta, trials FROM arms
           WHERE account_id=? AND topic=? AND format=? AND hook_style=?
           ORDER BY trials DESC LIMIT 1""",
        (account_id, topic, fmt, hook_style),
    )
    if not row or int(row["trials"] or 0) < 4:
        return None
    a, b = float(row["alpha"]), float(row["beta"])
    return a / max(0.001, a + b)


def blend(heuristic: int, prior: float | None, trials_weight: float = 0.4) -> int:
    """Let evidence take over from opinion as evidence arrives."""
    if prior is None:
        return heuristic
    return int(round((1 - trials_weight) * heuristic + trials_weight * prior * 100))


# ── the whole judgement ─────────────────────────────────────────────────────
def predict(
    slides: list[dict[str, Any]],
    *,
    caption: str = "",
    hook_style: str = "",
    topic: str = "general",
    fmt: str = "reel",
    cta_keyword: str = "",
    series: Any = None,
    account_id: int | None = None,
    video_path: str = "",
) -> Prediction:
    slides = list(slides or [])
    hook_text = ""
    if slides:
        hook_text = str(slides[0].get("body") or slides[0].get("text")
                        or slides[0].get("title") or "")

    frames = measure_frames(video_path) if video_path else {}
    hook, w1 = score_hook(hook_text, frames=frames or None)
    hold, w2 = score_hold(slides, hook_style=hook_style)
    spread, w3 = score_spread(slides, caption, cta_keyword=cta_keyword,
                              series=series)

    # Weighted toward the hook because that is where the audience is lost:
    # roughly two thirds of viewers leave in the first three seconds, so a
    # perfect body behind a weak opening reaches almost nobody.
    raw = int(round(0.45 * hook + 0.35 * hold + 0.20 * spread))

    prior = (account_prior(account_id, topic=topic, fmt=fmt,
                           hook_style=hook_style)
             if account_id else None)

    p = Prediction(
        hook=hook, hold=hold, spread=spread,
        score=blend(raw, prior), prior=prior,
        weaknesses=sorted(w1 + w2 + w3, key=lambda w: -w.cost),
        measured_frames=bool(frames),
    )
    return p


def verdict(p: Prediction, floor: int = 55) -> str:
    """One line a human can act on."""
    if p.score >= 80:
        return f"{p.score}/100 — strong"
    if p.score >= floor:
        w = p.weakest
        return f"{p.score}/100 — fine" + (f"; weakest: {w.issue}" if w else "")
    w = p.weakest
    return (f"{p.score}/100 — below the floor"
            + (f"; {w.issue} → {w.fix}" if w else ""))
