"""Narrative story synthesizer for captivating, illusion-led Instagram Reels.

Writes visceral, cinematic first/second-person micro-stories designed to pull a
scrolling viewer immediately into a felt contradiction, reveal the unseen detail,
dissolve guilt into a crisp human shift, and direct curiosity straight into
Chapter Two of Balance Body Blueprint's companion guides:
  - Beat 0 (The Illusion):   Pulls the listener inside a believable false comfort
  - Beat 1 (The Crack):      Exposes the tiny unseen trigger + felt consequence
  - Beat 2 (The Release):    Moves from self-blame into clear, effortless relief
  - Beat 3 (Into Chapter 2): Opens a high-curiosity loop pointing to the book
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .. import llm
from .render_hyperframes import clean_phrase as _clean_phrase

_DANGLING_LEAD = re.compile(
    r"^(however|but|also|and|so|then|instead|meanwhile|therefore|furthermore|"
    r"additionally|otherwise|they|them|their|these|those|this|that|it|its|"
    r"such|which|where|when|while)\b[,:\s]+",
    re.I,
)

# Captivating illusion -> turn -> emotional shift arcs across all 6 pillars
_STORY_ARCS: dict[str, list[dict[str, Any]]] = {
    "nutrition": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Looks so clean.", "Everything believes", "you won the day."),
            "promise": "The cleanest bowl on the menu hides why three o'clock crashes.",
            "moment": "Look closely at this bowl — everything tells you lunch won the afternoon.",
            "vo_moment": "Look closely at this bowl. [pause] Crisp greens, ripe avocado, clean grain — everything in you believes you just bought back your afternoon.",
            "bottle_note": "Hidden sweetness finishes the bowl.",
            "twist_label": "03:05 PM",
            "twist": "Then one glossy pour hides on line four — until three o'clock steals your focus.",
            "vo_twist": "Then one glossy pour hides in plain sight on line four. [pause] By three o'clock, the room slows down — and your focus quietly vanishes.",
            "shift_label": "THE QUIET SWAP",
            "shift": "You never lacked willpower — trade sweet glaze for savory flavor once.",
            "vo_shift": "You never lacked willpower. [pause] Drop that sweet disguise for savory flavor once — and feel the whole afternoon come back alive.",
            "payoff": "Fifty sneaky sugar aliases hide in pantry bottles — all mapped in Chapter Two.",
            "margin_quote": "It was never discipline. Just what sat underneath the greens.",
            "time_a": "12:30 PM",
            "time_b": "3:05 PM",
        },
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Fast start.", "Vanishes", "before noon."),
            "promise": "That innocent morning bar borrows energy from eleven o'clock.",
            "moment": "One hurried sweet bite feels light at eight — and empty by eleven.",
            "vo_moment": "It looks harmless rushing out the door. [pause] One light bar that feels like clean fuel for the entire morning.",
            "bottle_note": "Fast sweetness fades quietly.",
            "twist_label": "10:45 AM",
            "twist": "An hour later the lift drains out — leaving restless cravings before lunch.",
            "vo_twist": "Until fast syrup runs out an hour later. [pause] Suddenly eleven o'clock feels foggy before work has even started.",
            "shift_label": "STEADY START",
            "shift": "Anchor protein beside whole fats once — and carry quiet focus past noon.",
            "vo_shift": "You do not need stricter mornings. [pause] Lead with real savory protein once — and feel calm energy hold right through noon.",
            "payoff": "Five-minute steady morning swaps wait inside Chapter Two.",
            "margin_quote": "Calm mornings start with what holds past noon.",
            "time_a": "8:15 AM",
            "time_b": "10:45 AM",
        },
    ],
    "skincare": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Seven bottles.", "You think more care", "buys calm."),
            "promise": "Layering stronger actives keeps delicate skin stuck at day zero.",
            "moment": "Seven bottles along the sink — believing one more serum brings relief.",
            "vo_moment": "Every night looks like deep care. [pause] Seven bottles lined along the sink, trusting the very next drop will calm everything down.",
            "bottle_note": "More actives keep skin restless.",
            "twist_label": "DAY ZERO LOOP",
            "twist": "Skin needs twenty-eight calm days — constant peels pull recovery back to zero.",
            "vo_twist": "What nobody tells you sits underneath the surface. [pause] Skin takes twenty-eight quiet days to rebuild — so nightly acids secretly erase last week's healing.",
            "shift_label": "TWO QUIET STEPS",
            "shift": "Lock five jars away for one month — let barrier lipids settle.",
            "vo_shift": "Your skin is not stubborn. [pause] Pack five bottles out of sight once — and watch irritation settle under mild wash and moisture.",
            "payoff": "Our exact four-week sensitive barrier map sits inside Chapter Two.",
            "margin_quote": "Less noise on the shelf gave skin room to settle.",
            "time_a": "WEEK 01",
            "time_b": "DAY 28",
        },
    ],
    "weight_loss": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Five runs.", "Sweat looks like", "progress."),
            "promise": "Exhausting workouts erase themselves through quiet eight-PM hunger.",
            "moment": "Five exhausting runs each week — mistaking pure tiredness for fat loss.",
            "vo_moment": "Notice the trap hiding inside high effort. [pause] Five exhausting runs a week that make you feel unstoppable — right up until Friday night.",
            "bottle_note": "Fatigue erases calm willpower.",
            "twist_label": "08:30 PM",
            "twist": "Severe fatigue catches up at dusk — turning dinner restraint into late cravings.",
            "vo_twist": "Because deep exhaustion keeps an unpaid bill. [pause] By eight o'clock at night, fatigue overwhelms every promise you made at sunrise.",
            "shift_label": "CALM RHYTHM",
            "shift": "Trade brutal sessions for eight thousand easy steps — and hold for months.",
            "vo_shift": "Drop the punishment mindset. [pause] Trade drained runs for steady walks and filling plates — and watch change hold without dread.",
            "payoff": "Our complete high-satiety plate & step blueprint opens Chapter Two.",
            "margin_quote": "Sustainable change feels ordinary while you live it.",
            "time_a": "MON–THU",
            "time_b": "8:30 PM",
        },
    ],
    "fitness": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Day one fire.", "Feels like", "commitment."),
            "promise": "Chasing sore muscles on Monday teaches your brain to quit by Thursday.",
            "moment": "Going all-out on Monday feels heroic — yet wires resistance by day four.",
            "vo_moment": "Going all-out on Monday feels addictive. [pause] Leaving everything on the floor tricks you into believing discipline finally arrived.",
            "bottle_note": "Pain teaches avoidance fast.",
            "twist_label": "THURSDAY NIGHT",
            "twist": "Stiff soreness quietly convinces tomorrow's mind to skip until next month.",
            "vo_twist": "Then stairs hurt on Wednesday morning. [pause] Without noticing it, your mind ties movement to dread — and Thursday's shoes stay untouched.",
            "shift_label": "TWENTY MINUTES",
            "shift": "Stop cleanly two good reps early — and lock a six-month streak.",
            "vo_shift": "Strength comes from what invites you back. [pause] Train twenty calm minutes ending while energy still feels good — and build six unbroken months.",
            "payoff": "Every zero-burnout living-room circuit sits inside Chapter Two.",
            "margin_quote": "Show up lightly enough to want to return tomorrow.",
            "time_a": "MONDAY",
            "time_b": "MONTH 06",
        },
    ],
    "energy": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Early coffee.", "Feels like", "waking up."),
            "promise": "Drinking coffee in dim rooms sends an afternoon exhaustion bill by noon.",
            "moment": "Reaching straight for espresso feels sharp — yet dims your real wake signal.",
            "vo_moment": "Six-thirty in a quiet kitchen. [pause] That first warm cup makes you believe morning momentum is finally handled.",
            "bottle_note": "Caffeine masks empty sleep debt.",
            "twist_label": "12:15 PM",
            "twist": "By noon, borrowed energy runs out — dragging focus into slow motion.",
            "vo_twist": "Yet coffee never creates alertness — it only delays the bill. [pause] By midday, natural wake chemistry stalls and heavy fog settles in.",
            "shift_label": "MORNING LIGHT",
            "shift": "Give eyes ten minutes outdoors first — and hold focus clear past four.",
            "vo_shift": "Flip the morning sequence once. [pause] Step into real daylight for ten minutes before espresso — and keep clarity sharp into evening.",
            "payoff": "Our exact sunrise-to-night energy timeline opens Chapter Two.",
            "margin_quote": "Work with your natural tide instead of forcing it.",
            "time_a": "6:30 AM",
            "time_b": "4:00 PM",
        },
    ],
    "wellbeing": [
        {
            "moment_label": "THE ILLUSION",
            "slam": ("Twelve rules.", "Looks like", "control."),
            "promise": "Color-coded perfection snaps the moment a real weekday gets loud.",
            "moment": "A neat Sunday habit chart creates a comforting illusion of total control.",
            "vo_moment": "Sunday evening carries a quiet magic. [pause] Twelve spotless checkboxes convince you this will finally be your most disciplined month.",
            "bottle_note": "Perfection folds on busy days.",
            "twist_label": "WEDNESDAY NOON",
            "twist": "Missing a single square makes the whole page feel spoiled until next Monday.",
            "vo_twist": "Then one chaotic Wednesday hits before lunch. [pause] Slip a single rule — and all-or-nothing thinking throws away the entire week.",
            "shift_label": "THREE ANCHORS",
            "shift": "Keep three unbreakable daily anchors — and carry calm past day ninety.",
            "vo_shift": "Trade fragile rules for resilience. [pause] Anchor three effortless habits built for busy Tuesdays — and let ninety calm days compound.",
            "payoff": "The three-anchor busy-week scorecard waits inside Chapter Two.",
            "margin_quote": "Small enough for hard days, steady for whole seasons.",
            "time_a": "SUNDAY",
            "time_b": "DAY 90",
        },
    ],
}


def _short_clause(raw: str, max_words: int = 11) -> str:
    t = re.sub(r"\s+", " ", (raw or "").replace("…", " ")).strip()
    t = _DANGLING_LEAD.sub("", t).strip()
    if len(t.split()) > max_words:
        for sep in (", ", "; ", " — ", " - "):
            if sep in t:
                head = t.split(sep, 1)[0].strip()
                if 4 <= len(head.split()) <= max_words:
                    t = head
                    break
    out = _clean_phrase(t, max_words=max_words).rstrip(".")
    out = re.sub(r"\bi\b", "I", out).replace("?.", "?")
    return out


def _pick_concise(items: list[dict[str, Any]], fallback: str, max_words: int = 12) -> str:
    """Pick the most self-contained vivid clause from extracted article atoms."""
    for item in items:
        raw = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        if not raw:
            continue
        cleaned = _DANGLING_LEAD.sub("", raw).strip()
        if 4 <= len(cleaned.split()) <= max_words:
            return re.sub(r"\bi\b", "I", cleaned).rstrip(".")
    if items:
        return _short_clause(str(items[0].get("text") or fallback), max_words=max_words)
    return _short_clause(fallback, max_words=max_words)


def _build_dynamic_visual_spec(
    *,
    topic: str,
    article_title: str,
    atoms: list[dict[str, Any]],
    arc: dict[str, Any],
    seed_idx: int,
) -> dict[str, Any] | None:
    """Derive unique, illusion-led story visuals directly from each article's atoms."""
    hooks = [a for a in atoms if a.get("kind") == "hook" and a.get("text")]
    tips = [a for a in atoms if a.get("kind") in ("tip", "step", "quote") and a.get("text")]
    traps = [a for a in atoms if a.get("kind") in ("mistake", "myth", "faq", "stat") and a.get("text")]
    if len(tips) + len(traps) < 1 and not hooks:
        return None

    clean_title = re.sub(
        r"^(how to|the everyday guide to|understanding|building|simple|why)\s+",
        "", article_title, flags=re.I,
    ).split(":")[0].strip()
    words = [w for w in re.sub(r"[^a-zA-Z0-9\s\-&']", "", clean_title).split() if len(w) > 1]
    if len(words) < 2 and hooks:
        words = [w for w in re.sub(r"[^a-zA-Z0-9\s\-&']", "", hooks[0]["text"]).split() if len(w) > 1]
    if len(words) < 2:
        return None

    l1 = " ".join(words[:2]).capitalize() + "."
    l2 = " ".join(words[2:4]).capitalize() if len(words) > 2 else str(arc["slam"][1])
    l3 = (" ".join(words[4:6]).lower() + ".") if len(words) > 4 else str(arc["slam"][2])

    hook_raw = hooks[0]["text"] if hooks else clean_title
    hook_clause = _short_clause(hook_raw, 10)
    promise_variants = (
        hook_clause + ("." if hook_clause and not hook_clause.endswith((".", "!", "?")) else ""),
        _clean_phrase(f"What nobody notices about {clean_title.lower()}.", max_words=10),
        _clean_phrase(f"The quiet trap inside {clean_title.lower()}.", max_words=10),
    )
    promise = promise_variants[seed_idx % len(promise_variants)]

    trap_line = _short_clause(traps[0]["text"], 8) if traps else _short_clause(clean_title, 8)
    tip_line = _short_clause(tips[0]["text"], 9) if tips else _short_clause(arc["shift"], 8)

    return {
        "slam": (l1, l2, l3),
        "promise": promise,
        "bottle_note": _clean_phrase(trap_line, max_words=8),
        "margin_quote": _clean_phrase(tip_line, max_words=10),
        "time_a": arc.get("time_a", "BEFORE"),
        "time_b": arc.get("time_b", "LATER"),
        "book_ch": f"CHAPTER 02 · {topic.replace('_', ' ').upper()}",
    }


def _pick_arc_variant(topic: str, article_title: str, seed_idx: int = 0) -> dict[str, Any]:
    arcs = _STORY_ARCS.get(topic, _STORY_ARCS["wellbeing"])
    low = (article_title or "").lower()
    if topic == "nutrition":
        if "added sugar" in low or "sugar" in low or "meal prep" in low:
            return arcs[0]
        if ("breakfast" in low or "blood sugar" in low) and len(arcs) > 1:
            return arcs[-1]
    return arcs[seed_idx % len(arcs)]


def _story_beats_from_atoms(
    *,
    topic: str,
    clean_title: str,
    traps: list[dict[str, Any]],
    tips: list[dict[str, Any]],
    arc: dict[str, Any],
    seed: int,
) -> tuple[str, str, str]:
    """Compose gripping illusion-led story beats grounded in real article atoms."""
    trap_raw = _pick_concise(traps, arc["twist"], max_words=11)
    tip_raw = _pick_concise(tips, arc["shift"], max_words=11)

    openers = (
        f"Look closely at {clean_title.lower()}. [pause] Everything convinces you the usual routine should feel effortless.",
        f"At first, you trust the surface story. [pause] Everyone repeats the same advice about {clean_title.lower()} — without seeing what breaks.",
        f"Picture following every rule by the book. [pause] Then one hidden habit around {trap_raw.lower()} shifts everything quietly.",
        f"Everything looks completely healthy from the outside. [pause] Yet beneath {clean_title.lower()}, a quiet trap steals your energy.",
        f"You keep telling yourself tomorrow will feel easier. [pause] Right inside {clean_title.lower()} sits the real reason things drag.",
        f"Most routines look balanced on day one. [pause] What quietly unravels them hides around {clean_title.lower()}.",
    )
    twists = (
        f"On paper nothing seems wrong. [pause] Yet hours later, {trap_raw.lower()} leaves you wondering what drained the day.",
        f"Here is the unseen crack. [pause] Because of {trap_raw.lower()}, effort gets spent without moving the needle.",
        f"Notice what happens underneath. [pause] Once {trap_raw.lower()} slips in unnoticed, the whole rhythm loses steadiness.",
        f"Look one layer deeper. [pause] Every time {trap_raw.lower()} repeats, your baseline resets quietly back to zero.",
        f"What feels harmless in the moment has a cost. [pause] Hours later, {trap_raw.lower()} catches up when discipline runs thin.",
    )
    shifts = (
        f"You never needed extremes. [pause] Once you make one quiet shift — {tip_raw.lower()} — everything begins to hold naturally.",
        f"Keep the whole plan surprisingly light. [pause] Simply anchor {tip_raw.lower()} and let momentum return on its own.",
        f"The calmer alternative takes almost no friction. [pause] Start with {tip_raw.lower()} and watch the slump disappear.",
        f"Real balance stops fighting your clock. [pause] Put {tip_raw.lower()} first once, and the rest of the day follows.",
        f"Relief lives in the smallest adjustment. [pause] Swap in {tip_raw.lower()} cleanly — no strict rules required.",
    )
    vo_m = openers[seed % len(openers)]
    vo_t = twists[(seed * 3 + 1) % len(twists)]
    vo_s = shifts[(seed * 5 + 2) % len(shifts)]
    return vo_m, vo_t, vo_s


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
) -> list[dict[str, Any]]:
    """Build a gripping 4-beat illusion-led narrative directing viewers to Chapter Two."""
    arc = _pick_arc_variant(topic, article_title, seed_idx=seed_idx)

    if llm.available():
        try:
            facts = "\n".join(
                f"- [{a.get('kind')}] {a.get('text')} | {a.get('support', '')}"
                for a in atoms[:5]
                if a.get("kind") != "hook"
            )
            prod_name = (product or {}).get("label", "our companion book")
            prompt = (
                "Turn this blog article into a magnetic, emotionally gripping 4-beat Reel story.\n"
                "Open by creating an ILLUSION the listener recognizes ('Look closely at...', 'Picture...') — pull them in psychologically rather than lecturing.\n"
                "Place `[pause]` ONLY between Sentence 1 and Sentence 2 at a natural period/dash break (never split a noun phrase mid-sentence).\n"
                "Keep language warm, observational, evocative — never cheesy guru clickbait.\n"
                "Return strict JSON list of 3 beat objects:\n"
                '[{"chapter":"THE ILLUSION","headline":"<=6 words","sub":"<=9 words","voiceover":"<=18 immersive words with [pause]"},'
                '{"chapter":"THE CRACK","headline":"<=6 words","sub":"<=9 words","voiceover":"<=20 immersive words with [pause] before turn"},'
                '{"chapter":"THE RELEASE","headline":"<=6 words","sub":"<=9 words","voiceover":"<=18 immersive words with [pause]"}]\n\n'
                f"Article: {article_title}\nExcerpt: {article_excerpt[:240]}\nFacts:\n{facts}\nBook: {prod_name}"
            )
            beats = llm.complete_json(prompt, max_tokens=900)
            if isinstance(beats, list) and len(beats) >= 3:
                kw_spoken = keyword.upper().strip()
                vo_cta = (
                    f"And that quiet mistake is only piece one. [pause] I mapped every hidden swap inside Chapter Two — comment {kw_spoken}, and I'll send the page."
                    if kw_spoken else
                    "See the rest of the hidden traps and quiet swaps on Balance Body Blueprint via the link in bio."
                )
                return [
                    {
                        "type": "cover",
                        "chapter": str(beats[0].get("chapter") or arc["moment_label"]),
                        "kicker": str(beats[0].get("chapter") or arc["moment_label"]),
                        "text": _clean_phrase(str(beats[0].get("headline", "")), max_words=8),
                        "support": _clean_phrase(str(beats[0].get("sub", "")), max_words=10),
                        "voiceover": str(beats[0].get("voiceover") or arc["vo_moment"]),
                    },
                    {
                        "type": "body",
                        "index": 2,
                        "label": str(beats[1].get("chapter") or arc["twist_label"]),
                        "text": _clean_phrase(str(beats[1].get("headline", "")), max_words=8),
                        "support": _clean_phrase(str(beats[1].get("sub", "")), max_words=10),
                        "voiceover": str(beats[1].get("voiceover") or arc["vo_twist"]),
                    },
                    {
                        "type": "body",
                        "index": 3,
                        "label": str(beats[2].get("chapter") or arc["shift_label"]),
                        "text": _clean_phrase(str(beats[2].get("headline", "")), max_words=8),
                        "support": _clean_phrase(str(beats[2].get("sub", "")), max_words=10),
                        "voiceover": str(beats[2].get("voiceover") or arc["vo_shift"]),
                    },
                    {
                        "type": "cta",
                        "chapter": "CHAPTER TWO",
                        "text": "The fuller blueprint lives inside Chapter Two.",
                        "voiceover": vo_cta,
                        "keyword": keyword,
                        "product": product,
                    },
                ]
        except Exception:
            pass

    h_hash = int(hashlib.md5(f"{article_title}:{seed_idx}".encode()).hexdigest()[:6], 16)
    dyn_spec = (
        _build_dynamic_visual_spec(
            topic=topic, article_title=article_title, atoms=atoms, arc=arc, seed_idx=h_hash,
        )
        if (prefer_article_variation and atoms and len(atoms) >= 3)
        else None
    )

    if dyn_spec:
        clean_title = re.sub(
            r"^(how to|the everyday guide to|understanding)\s+", "", article_title, flags=re.I
        ).split(":")[0].strip()
        tips = [a for a in atoms if a.get("kind") in ("tip", "step", "quote") and a.get("text")]
        traps = [a for a in atoms if a.get("kind") in ("mistake", "myth", "faq", "stat") and a.get("text")]
        trap_val = _short_clause(traps[0]["text"], 11) if traps else _short_clause(arc["twist"], 12)
        shift_val = _short_clause(tips[0]["text"], 11) if tips else _short_clause(arc["shift"], 12)
        vo_moment, vo_twist, vo_shift = _story_beats_from_atoms(
            topic=topic, clean_title=clean_title, traps=traps, tips=tips, arc=arc, seed=h_hash,
        )
        cover_headline = dyn_spec["promise"]
        cover_support = dyn_spec["margin_quote"]
        twist_headline = trap_val.capitalize()
        shift_headline = shift_val.capitalize()
    else:
        vo_moment = arc["vo_moment"]
        vo_twist = arc["vo_twist"]
        vo_shift = arc["vo_shift"]
        cover_headline = arc["moment"]
        cover_support = arc["promise"]
        twist_headline = arc["twist"]
        shift_headline = arc["shift"]

    kw_spoken = keyword.upper().strip()
    prod_label = _clean_phrase(str((product or {}).get("label") or "the guide"), max_words=5).rstrip(".")
    cta_payoff = arc["payoff"]
    if kw_spoken:
        cta_variants = (
            f"And that single shift is only where Chapter Two of {prod_label} begins. [pause] Comment {kw_spoken}, and I'll send you the exact pages.",
            f"The fuller step-by-step map sits inside Chapter Two of {prod_label}. [pause] Drop {kw_spoken} below, and I'll send it straight to you.",
            f"We laid out all these quiet swaps inside {prod_label}. [pause] Comment {kw_spoken} and check your DMs for the guide.",
            f"Stop guessing piece by piece — Chapter Two of {prod_label} connects the whole rhythm. [pause] Reply {kw_spoken} and I'll send the link.",
            f"Want the complete routine cleanly organized on one page? [pause] Comment {kw_spoken} for {prod_label} and I'll send it over.",
        )
        payoff_variants = (
            arc["payoff"],
            f"Every habit swap is mapped inside {prod_label}.",
            f"See the complete Chapter Two checklist in {prod_label}.",
            f"Full daily blueprint lives inside {prod_label}.",
        )
        if topic == "nutrition" and not dyn_spec:
            vo_cta = (
                f"That glaze uses fifty sneaky aliases across ordinary pantry jars. "
                f"[pause] I exposed every hidden name and simple swap inside Chapter Two — comment {kw_spoken}, and I'll send the page."
            )
        else:
            vo_cta = cta_variants[h_hash % len(cta_variants)]
            cta_payoff = payoff_variants[h_hash % len(payoff_variants)]
    else:
        vo_cta = "See the rest of the swaps and full guide on Balance Body Blueprint via the link in bio."

    cover_slide: dict[str, Any] = {
        "type": "cover",
        "chapter": arc["moment_label"],
        "kicker": arc["moment_label"],
        "text": cover_headline,
        "support": cover_support,
        "voiceover": vo_moment,
    }
    visual_payload = dyn_spec or {
        "slam": arc["slam"],
        "promise": arc["promise"],
        "bottle_note": arc.get("bottle_note", ""),
        "margin_quote": arc.get("margin_quote", ""),
        "time_a": arc.get("time_a", "12:30 PM"),
        "time_b": arc.get("time_b", "3:05 PM"),
    }
    cover_slide["visual_spec"] = visual_payload

    return [
        cover_slide,
        {
            "type": "body",
            "index": 2,
            "label": arc["twist_label"],
            "text": twist_headline,
            "support": arc.get("bottle_note", ""),
            "voiceover": vo_twist,
            "visual_spec": visual_payload,
        },
        {
            "type": "body",
            "index": 3,
            "label": arc["shift_label"],
            "text": shift_headline,
            "support": arc.get("margin_quote", ""),
            "voiceover": vo_shift,
            "visual_spec": visual_payload,
        },
        {
            "type": "cta",
            "chapter": "CHAPTER TWO",
            "text": cta_payoff,
            "voiceover": vo_cta,
            "keyword": keyword,
            "product": product,
            "visual_spec": visual_payload,
        },
    ]
