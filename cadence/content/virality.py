"""Score a post before it goes out, and say what is weak about it.

Why this exists in an autonomous system. Everything upstream optimises for
*making* a post; nothing was deciding whether a particular post deserved a
slot. On an account posting several times a day, that matters more than it
sounds: Instagram learns what your account is from what it shows, and a run of
posts that open badly teaches it to show you to fewer people. A weak post is
not neutral — it is a withdrawal.

Hosted tools exist that score an uploaded clip (Higgsfield's Virality
Predictor is the best known; it reports a hook score, a hold rate and an
overall figure for a clip of up to 15 seconds). None of them is something an
unattended system can call on every post, so this does the same job locally:
it reads the post Cadence is about to publish, and the file it actually
rendered, and returns three numbers plus the specific reason for each one.

What it measures, and why each is in here:

  HOOK   — survives the first three seconds. Length you can read at a glance,
           an unresolved thought, a concrete number, second person, and a
           first frame with enough contrast and movement to stop a thumb.
  HOLD   — earns the rest of the watch. Time to the first useful thing, how
           densely the points are packed, whether the end loops back to the
           start, and whether a promise made in the hook is actually kept.
  SPREAD — gives a reason to send, save or come back. A payload worth keeping,
           a call to action, and a series that makes the next post wanted.

Two honesties the module keeps:

  * A score is a prediction, not a promise. No feature here is causal on its
    own; they are the things that correlate with watch time and that we can
    measure without a human. Treat a low score as "this one needs work", never
    as a guarantee about a high one.
  * It calibrates. Once the account has results of its own, the heuristic is
    blended with what that account's own audience actually rewarded for this
    kind of post, so the opinion in this file matters less over time. That is
    the point: it should be a scaffold, not a ceiling.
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

# Markers of an unresolved thought — the thing that makes a viewer stay to find
# out. Matched on the hook only.
OPEN_LOOP = re.compile(
    r"(?i)\b(one (?:of|thing|step)|until|but|except|nobody|no one|"
    r"the (?:last|real|only|actual)|what (?:nobody|no one|they)|"
    r"here'?s why|that'?s why|almost)\b|\.\.\.$")

PATTERN_BREAK = re.compile(
    r"(?i)\b(isn'?t|aren'?t|won'?t|doesn'?t|don'?t|never|not|wrong|backwards|"
    r"stop|forget|opposite)\b")

SECOND_PERSON = re.compile(r"(?i)\b(you|your|you'?re|you'?ve)\b")
NUMERAL = re.compile(r"\d")

# Words that promise a payoff. If the hook uses one, the body has to contain
# something that looks like the payoff, or the post is bait.
PROMISE = re.compile(
    r"(?i)\b(last one|the last|stay (?:for|to)|at the end|number \d|"
    r"the (?:third|fourth|fifth)|save this)\b")

CTA = re.compile(
    r"(?i)\b(comment|dm|save|share|send this|link in bio|follow|tap|try it)\b")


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

    if OPEN_LOOP.search(text):
        score += 14
    else:
        out.append(Weakness("hook", "nothing is left unresolved, so there is "
                                    "no reason to stay",
                            "withhold the what: 'one of these is undoing the "
                            "rest'", 14))

    if NUMERAL.search(text):
        score += 8
    else:
        out.append(Weakness("hook", "no concrete number",
                            "'twice a week' holds where 'regularly' does not", 8))

    if SECOND_PERSON.search(text):
        score += 8
    else:
        out.append(Weakness("hook", "it is not addressed to anyone",
                            "make the viewer the subject: 'if you've ever…'", 8))

    if PATTERN_BREAK.search(text):
        score += 6

    if re.match(r"(?i)^(hi|hey|hello|so|ok|okay|today|in this video|welcome)\b", text):
        score -= 20
        out.append(Weakness("hook", "opens on throat-clearing",
                            "delete the first few words and start on the claim", 20))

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
    if NUMERAL.search(first) or len(first.split()) >= 5:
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

    numeric = sum(1 for b in bodies if NUMERAL.search(b))
    if numeric >= max(1, n // 2):
        score += 8
    else:
        out.append(Weakness("hold", "the points are general rather than "
                                    "measurable",
                            "give at least half of them a number", 8))

    # A promise made in the hook has to be kept at the end.
    hook_text = str(slides[0].get("body") or slides[0].get("text") or "") if slides else ""
    if PROMISE.search(hook_text) or hook_style == "anticipation":
        last = bodies[-1]
        strongest = max(bodies, key=lambda b: len(b.split()) + 3 * bool(NUMERAL.search(b)))
        if last is strongest or NUMERAL.search(last):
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

    if CTA.search(cap):
        score += 14
    else:
        out.append(Weakness("spread", "the caption asks for nothing",
                            "one clear ask: comment a word, or save it", 14))

    if cta_keyword:
        score += 12
    else:
        out.append(Weakness("spread", "no comment-to-DM keyword, so comments "
                                      "cannot become conversations",
                            "attach a keyword so a comment opens a DM", 12))

    # Something worth keeping. A list of numbers is saveable; an opinion is not.
    bodies = [str(s.get("body") or s.get("text") or "") for s in slides[1:]]
    if sum(1 for b in bodies if NUMERAL.search(b)) >= 2:
        score += 10
    else:
        out.append(Weakness("spread", "nothing here is worth saving",
                            "make it specific enough to come back to", 10))

    if series:
        # The only mechanic that compounds: it turns one view into a reason to
        # follow, and a follow into the next view at no cost.
        score += 14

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

    # Ink: how much of the frame is far from the background level. Text on a
    # backdrop reads as a small, high-deviation minority of pixels.
    px = list(frames[0].getdata())
    bg = stat.median[0] if stat.median else 0
    out["ink"] = sum(1 for v in px if abs(v - bg) > 60) / max(1, len(px))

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
