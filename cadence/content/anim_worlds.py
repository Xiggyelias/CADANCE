"""Creative visual worlds for story-driven HyperFrames Reels.

Primary style (`story_cinema`) pairs unhurried narrative voiceover with full-bleed
1080x1920 scene photography, subtle word-synchronized visual illustrations (in-bottle
ink, afternoon focus wave, clean savory shift markers, 3D opening hardcover book),
and zero duplicated caption blocks. Alternate editorial modes (`paper_journal` and
`split_story`) remain available cleanly when explicitly selected.
"""
from __future__ import annotations

import base64
import hashlib
import html as _html
import re
from functools import lru_cache
from typing import Any

from ..config import settings

# Default before/after photo pairs per pillar
SCENE_PHOTOS: dict[str, tuple[str, str]] = {
    "skincare":    ("skincare_chaos.jpg",      "skincare_calm.jpg"),
    "weight_loss": ("fatloss_burnout.jpg",     "fatloss_shift.jpg"),
    "nutrition":   ("nutrition_hook_bowl.jpg", "nutrition_prep_clean.jpg"),
    "fitness":     ("fitness_heavy.jpg",       "fitness_home.jpg"),
    "energy":      ("energy_dark.jpg",         "energy_sunrise.jpg"),
    "wellbeing":   ("wellbeing_overwhelm.jpg", "wellbeing_table.jpg"),
    "general":     ("wellbeing_overwhelm.jpg", "wellbeing_table.jpg"),
}

# Rich multi-shot curated pool per topic so back-to-back Reels never open on the
# same still or end on identical Scene 3 rooms.
_TOPIC_POOL: dict[str, list[str]] = {
    "fitness": [
        "fitness_kettlebell.jpg",
        "fitness_trail.jpg",
        "fitness_mat.jpg",
        "fitness_home.jpg",
        "fitness_heavy.jpg",
        "fatloss_shift.jpg",
        "energy_light.jpg",
    ],
    "energy": [
        "energy_desk.jpg",
        "energy_light.jpg",
        "energy_sunrise.jpg",
        "wellbeing_tea.jpg",
        "energy_dark.jpg",
        "fitness_trail.jpg",
        "nutrition_yogurt.jpg",
        "wellbeing_twilight.jpg",
    ],
    "nutrition": [
        "nutrition_yogurt.jpg",
        "nutrition_prep_clean.jpg",
        "nutrition_hook_bowl.jpg",
        "nutrition_plate.jpg",
        "nutrition_label_scan.jpg",
        "nutrition_slump.jpg",
        "energy_desk.jpg",
    ],
    "skincare": [
        "skincare_amber.jpg",
        "skincare_mist.jpg",
        "skincare_stone.jpg",
        "skincare_calm.jpg",
        "skincare_chaos.jpg",
        "wellbeing_twilight.jpg",
    ],
    "weight_loss": [
        "nutrition_prep_clean.jpg",
        "fatloss_shift.jpg",
        "fitness_kettlebell.jpg",
        "fitness_trail.jpg",
        "nutrition_yogurt.jpg",
        "fatloss_burnout.jpg",
        "fitness_mat.jpg",
    ],
    "wellbeing": [
        "wellbeing_twilight.jpg",
        "wellbeing_tea.jpg",
        "energy_desk.jpg",
        "wellbeing_table.jpg",
        "energy_light.jpg",
        "skincare_mist.jpg",
        "wellbeing_overwhelm.jpg",
        "fitness_trail.jpg",
    ],
    "general": [
        "wellbeing_tea.jpg",
        "energy_desk.jpg",
        "skincare_amber.jpg",
        "fitness_kettlebell.jpg",
        "nutrition_yogurt.jpg",
        "wellbeing_twilight.jpg",
        "energy_light.jpg",
        "fitness_trail.jpg",
    ],
}

_ACCENT_VARIANTS: tuple[tuple[str, str], ...] = (
    ("#F6C844", "#154039"),  # warm editorial gold / deep evergreen book
    ("#5CE0A0", "#1C442C"),  # crisp emerald mint / forest slate
    ("#FF987A", "#2B3245"),  # terracotta coral / midnight navy
    ("#7CC8FF", "#1B3B44"),  # ice sky blue / deep teal
    ("#F2AF63", "#3D2B24"),  # honey amber / espresso brown
)

def pick_visual_palette(topic: str, seed_key: str = "") -> dict[str, Any]:
    """Return base topic palette subtly varied with a per-Reel accent & book cover tone."""
    pal = dict(TOPIC_PALETTES.get(topic, TOPIC_PALETTES["nutrition"]))
    if seed_key:
        idx = int.from_bytes(hashlib.sha256(seed_key.encode("utf-8")).digest()[:4], "big")
        acc, book_bg = _ACCENT_VARIANTS[idx % len(_ACCENT_VARIANTS)]
        pal["accent"] = acc
        pal["book_bg"] = book_bg
    return pal


# Full 5-cut B-roll sequence per pillar: (open_a, detail_b, turn, shift, close)
SCENE_BROLL: dict[str, tuple[str, str, str, str, str]] = {
    "nutrition": (
        "nutrition_hook_bowl.jpg",
        "nutrition_label_scan.jpg",
        "nutrition_slump.jpg",
        "nutrition_prep_clean.jpg",
        "nutrition_plate.jpg",
    ),
}

TOPIC_PALETTES: dict[str, dict[str, Any]] = {
    "skincare": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#244F43", "ink_accent": "#8E331A",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F4EDE0", "sand": "#EFE7D8", "book_bg": "#154039",
    },
    "weight_loss": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#224D3A", "ink_accent": "#8E331A",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F4EDE0", "sand": "#EFE7D8", "book_bg": "#1C442C",
    },
    "nutrition": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#234F3F", "ink_accent": "#8E331A",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F3ECE0", "sand": "#EFE7D8", "book_bg": "#164036",
    },
    "fitness": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#204B45", "ink_accent": "#8E331A",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F4EDE0", "sand": "#EFE7D8", "book_bg": "#17423D",
    },
    "energy": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#234850", "ink_accent": "#8E331A",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F3EDE0", "sand": "#EFE7D8", "book_bg": "#1B3B44",
    },
    "wellbeing": {
        "accent": "#F6C844", "brand": "#26D07C", "sage": "#2A4738", "ink_accent": "#8A361D",
        "terra": "#FF6B5B", "dark": "#08090C", "paper": "#F4EDE0", "sand": "#EFE7D8", "book_bg": "#2B3245",
    },
}

# kicker0 is the tag on frame one. It used to read "THE ILLUSION" for every
# topic — a mystery label that tells a new viewer nothing about what the Reel
# is, on the one frame that decides whether they stay. A plain category does
# the job the tag was there to do.
_TOPIC_FALLBACKS: dict[str, dict[str, Any]] = {
    "nutrition": {
        "kicker0": "NUTRITION",
        "title0": ("Everything looks", "effortless."),
        "kicker1a": "LOOK AT LINE FOUR",
        "title1a": ("Hidden", "in plain sight."),
        "kicker1b": "03:05 PM",
        "title1b": ("Focus quietly", "vanishes."),
        "kicker2": "THE QUIET SWAP",
        "title2": ("Drop the disguise.", "Keep afternoon alive."),
        "chips2": ("Savory whole flavor", "Steady past dark"),
        "curve_pts": "M 45 140 L 160 128 L 260 66 L 390 198 L 540 164",
        "curve_cx": "390",
        "curve_cy": "198",
        "curve_lbl": "03:05 PM",
        "time_a": "12:30 PM",
        "time_b": "3:05 PM",
        "bottle_note": "Hidden sweetness finishes the bowl.",
        "bottle_rows": (
            ("Serving Size", "2 tbsp"),
            ("Flavoring", "Cane glaze"),
            ("Added Sugar", "Sweet finish"),
        ),
        "margin_quote": "It was never discipline. Just what sat underneath the greens.",
        "book_title": "Clean Eating & Meal Prep Playbook",
    },
    "skincare": {
        "kicker0": "SKINCARE",
        "title0": ("Seven bottles", "feel like care."),
        "kicker1a": "BENEATH THE SURFACE",
        "title1a": ("Day zero", "every night."),
        "kicker1b": "28-DAY CYCLE",
        "title1b": ("Calm skin", "needs space."),
        "kicker2": "THE QUIET SWAP",
        "title2": ("Pack five away.", "Let barrier heal."),
        "chips2": ("Mild wash once", "Barrier settled"),
        "curve_pts": "M 45 140 L 175 110 L 285 182 L 420 118 L 540 190",
        "curve_cx": "420",
        "curve_cy": "118",
        "curve_lbl": "28 DAYS",
        "time_a": "WEEK 01",
        "time_b": "DAY 28",
        "bottle_note": "More actives keep skin restless.",
        "bottle_rows": None,
        "margin_quote": "Less noise on the shelf gave skin room to settle.",
        "book_title": "The Clear Skin Reset Guide",
    },
    "weight_loss": {
        "kicker0": "WEIGHT LOSS",
        "title0": ("High effort", "feels unstoppable."),
        "kicker1a": "THE UNPAID BILL",
        "title1a": ("Exhaustion", "keeps score."),
        "kicker1b": "08:30 PM",
        "title1b": ("Fatigue wins", "at dusk."),
        "kicker2": "CALM RHYTHM",
        "title2": ("Easy daily steps.", "Zero dread."),
        "chips2": ("8,000 calm steps", "Holds effortlessly"),
        "curve_pts": "M 45 162 L 185 116 L 300 98 L 430 194 L 540 198",
        "curve_cx": "430",
        "curve_cy": "194",
        "curve_lbl": "8:30 PM",
        "time_a": "MON–THU",
        "time_b": "8:30 PM",
        "bottle_note": "Fatigue erases calm willpower.",
        "bottle_rows": None,
        "margin_quote": "Sustainable change feels ordinary while you live it.",
        "book_title": "Metabolism & Energy Balance Masterclass",
    },
    "fitness": {
        "kicker0": "FITNESS",
        "title0": ("Day one fire", "feels permanent."),
        "kicker1a": "THE SILENT TURN",
        "title1a": ("Pain wires", "avoidance."),
        "kicker1b": "THURSDAY NIGHT",
        "title1b": ("Shoes left", "untouched."),
        "kicker2": "TWENTY MINUTES",
        "title2": ("Leave energy.", "Return tomorrow."),
        "chips2": ("Two reps left", "Six unbroken months"),
        "curve_pts": "M 45 168 L 160 56 L 285 196 L 540 198",
        "curve_cx": "285",
        "curve_cy": "196",
        "curve_lbl": "DAY 04",
        "time_a": "MONDAY",
        "time_b": "MONTH 06",
        "bottle_note": "Pain teaches avoidance fast.",
        "bottle_rows": None,
        "margin_quote": "Show up lightly enough to want to return tomorrow.",
        "book_title": "30-Day Natural Fat Loss & Home Blueprint",
    },
    "energy": {
        "kicker0": "ENERGY",
        "title0": ("First espresso", "wakes you up."),
        "kicker1a": "BORROWED LIFT",
        "title1a": ("Only delays", "the bill."),
        "kicker1b": "12:15 PM",
        "title1b": ("Afternoon stalls", "in slow motion."),
        "kicker2": "FLIP THE ORDER",
        "title2": ("Daylight first.", "Clear into night."),
        "chips2": ("Ten min outdoors", "Sharp till evening"),
        "curve_pts": "M 45 170 L 180 76 L 310 192 L 450 94 L 540 196",
        "curve_cx": "310",
        "curve_cy": "192",
        "curve_lbl": "12:15 PM",
        "time_a": "6:30 AM",
        "time_b": "4:00 PM",
        "bottle_note": "Caffeine masks empty sleep debt.",
        "bottle_rows": None,
        "margin_quote": "Work with your natural tide instead of forcing it.",
        "book_title": "Daily Energy Architecture",
    },
    "wellbeing": {
        "kicker0": "WELLBEING",
        "title0": ("Twelve rules", "feel like control."),
        "kicker1a": "FRAGILE CHECKLIST",
        "title1a": ("One busy day", "spoils all."),
        "kicker1b": "WEDNESDAY NOON",
        "title1b": ("All-or-nothing", "takes the week."),
        "kicker2": "THREE ANCHORS",
        "title2": ("Built for hard days.", "Holds ninety days."),
        "chips2": ("Three tiny anchors", "Calm past day 90"),
        "curve_pts": "M 45 64 L 185 68 L 300 192 L 540 196",
        "curve_cx": "300",
        "curve_cy": "192",
        "curve_lbl": "DAY 03",
        "time_a": "SUNDAY",
        "time_b": "DAY 90",
        "bottle_note": "Perfection folds on busy days.",
        "bottle_rows": None,
        "margin_quote": "Small enough for hard days, steady for whole seasons.",
        "book_title": "Balance Body Blueprint",
    },
}


@lru_cache(maxsize=24)
def load_scene_data_uri(filename: str) -> str:
    """Embed a bundled 9:16 lifestyle scene JPEG directly into standalone HTML.

    Exposure is corrected on the way in. The library is inconsistent enough
    that the same renderer produces one reel opening on warm, legible food and
    another on a night kitchen at a mean luminance of 37 — a frame that is
    simply blank on a phone outdoors. Reels went through here without ever
    meeting the correction the stills get, which is why the two surfaces did
    not look like the same account.
    """
    p = settings().assets_path / "scenes" / filename
    if not p.exists():
        return ""
    try:
        import io

        from PIL import Image

        from .render_image import EXPOSURE_FLOOR, normalise_exposure

        with Image.open(p) as src:
            img = src.convert("RGB")
        lifted = normalise_exposure(img, EXPOSURE_FLOOR)
        if lifted is not img:
            buf = io.BytesIO()
            lifted.save(buf, format="JPEG", quality=88, optimize=True)
            raw = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{raw}"
    except Exception:
        # A photograph that will not open or lift is still better embedded as
        # it is than dropped — the reel keeps its scene.
        pass
    raw = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{raw}"


def _derived_cuts(topic: str) -> tuple[str, str, str, str, str] | None:
    """Five derived cuts for this topic, if they have been built."""
    from ..config import settings

    base = settings().assets_path / "scenes" / "derived"
    names = tuple(f"derived/{topic}_{s}.jpg"
                  for s in ("open", "detail", "turn", "shift", "close"))
    if all((base / n.split("/", 1)[1]).exists() for n in names):
        return names  # type: ignore[return-value]
    return None


def _visual_rotation_index(seed: int | str, pool_size: int) -> int:
    """Choose a stable scene slot, cycling sequential post IDs without repeats."""
    if pool_size <= 1:
        return 0
    # The built-in renderer passes an integer ID. HyperFrames passes its file
    # name (for example ``reel372``); treating that as an opaque hash brought
    # back random collisions and repeated opening photos. Normalize both forms.
    match = re.fullmatch(r"(?:reel|story[-_]?)?(\d+)(?:-[a-z0-9_]+)?", str(seed or "").strip(), re.IGNORECASE)
    post_id = int(match.group(1)) if match else 0
    if post_id > 0:
        is_story = str(seed or "").strip().lower().startswith("story")
        return (post_id - 1 + (3 if is_story else 0)) % pool_size
    key = str(seed or "")
    if not key:
        return 0
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:4], "big") % pool_size


def scene_broll_files(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
) -> tuple[str, str, str, str, str]:
    """Return a 5-cut photography tuple (open_a, detail_b, turn, shift, close).

    Uses word-boundary semantic refinement for broad wellbeing/general topics
    (never hijacking an explicit fitness/skincare post on substrings like 'asking')
    and deterministically rotates opening & resolve shots across unique topic assets
    so back-to-back Reels never display duplicate cover photos.
    """
    eff_topic = str(topic or "general").strip().lower()
    if slides and eff_topic in ("wellbeing", "general"):
        blob = " ".join(
            str(s.get(k) or "") for s in slides for k in ("text", "support", "voiceover")
        ).lower()
        if re.search(r"\b(protein|vegetable|meal|eating|breakfast|dinner|added sugar|nutrition|grocery|yogurt|legumes)\b", blob):
            eff_topic = "nutrition"
        elif re.search(r"\b(push-ups?|workouts?|squats?|strength|exercise|gym|cardio|dumbbell|kettlebell|brisk walk)\b", blob):
            eff_topic = "fitness"
        elif re.search(r"\b(skin|skincare|acne|cleanser|serum|barrier|moisturiz\w*|sunscreen|humectant)\b", blob):
            eff_topic = "skincare"

    base_pool = [
        f for f in _TOPIC_POOL.get(eff_topic, _TOPIC_POOL["general"])
        if (settings().assets_path / "scenes" / f).exists()
    ]
    if base_pool and len(base_pool) >= 2:
        effective_seed = seed_key or (str(slides[0].get("text") or "") if slides else "")
        # Render jobs pass post IDs, so adjacent posts rotate through unique
        # openings instead of colliding after a random hash.
        idx = _visual_rotation_index(effective_seed, len(base_pool))
        rotated = [base_pool[(idx + offset) % len(base_pool)] for offset in range(5)]
        return (rotated[0], rotated[1], rotated[2], rotated[3], rotated[4])

    if eff_topic in SCENE_BROLL:
        return SCENE_BROLL[eff_topic]

    derived = _derived_cuts(eff_topic)
    if derived:
        return derived

    t, c = SCENE_PHOTOS.get(eff_topic, SCENE_PHOTOS["general"])
    alt = "energy_sunrise.jpg" if c != "energy_sunrise.jpg" else "wellbeing_table.jpg"
    return (t, alt, c, c, alt)


def _two_line(text: str, *, max_chars: int = 44) -> tuple[str, str] | None:
    """Split a sentence into two display lines for the big on-screen titles.

    Breaks at a clause boundary where there is one — a full stop, dash or
    comma reads as a deliberate line break — otherwise at the word nearest the
    middle. Returns None when the text is too short or too long to carry the
    beat, so the caller keeps its template.
    """
    text = " ".join(str(text or "").split())
    if not (12 <= len(text) <= max_chars * 2):
        return None

    for sep in (". ", " — ", " – ", "; ", ", "):
        if sep in text:
            head, tail = text.split(sep, 1)
            head, tail = head.strip(" .,;—–"), tail.strip(" .,;—–")
            if 3 <= len(head) <= max_chars and 3 <= len(tail) <= max_chars:
                punct = "." if sep.startswith(".") else ""
                return (head + punct, tail if tail.endswith((".", "?", "!")) else tail + ".")

    words = text.split()
    if len(words) < 3:
        return None
    best, best_gap = 1, 10**6
    running = 0
    for i, w in enumerate(words[:-1]):
        running += len(w) + 1
        gap = abs(running - len(text) / 2)
        if gap < best_gap:
            best, best_gap = i + 1, gap
    head = " ".join(words[:best]).strip(" ,;")
    tail = " ".join(words[best:]).strip(" ,;")
    if not (3 <= len(head) <= max_chars and 3 <= len(tail) <= max_chars):
        return None
    return (head, tail if tail.endswith((".", "?", "!")) else tail + ".")


def _spec_for(topic: str, slides: list[dict[str, Any]]) -> dict[str, Any]:
    """Assemble concise visual illustration specs cleanly without full-sentence prose duplication."""
    # An unmapped topic used to inherit nutrition's template wholesale — its
    # bottle copy, its nutrition-label beats — so a wellbeing or general post
    # rendered as a nutrition film. Prefer a topic that at least shares the
    # subject matter.
    fb = dict(_TOPIC_FALLBACKS.get(
        topic, _TOPIC_FALLBACKS.get("wellbeing", _TOPIC_FALLBACKS["nutrition"])))

    # The big on-screen titles were taken from the template and never from the
    # post, so every Reel in a topic opened with the same two lines — the same
    # "Hidden / in plain sight." on every nutrition film. Derive them from this
    # post's own story and keep the template only as a last resort.
    _titles = (
        ("title0", 0, "text"),
        ("title1a", 1, "text"),
        ("title1b", 1, "support"),
        ("title2", 2 if len(slides) > 2 else max(0, len(slides) - 1), "text"),
    )
    for key, idx, field in _titles:
        src = slides[idx] if len(slides) > idx else {}
        val = str(src.get(field) or "")
        if not val and key == "title1b":
            val = str(src.get("text") or "")
        pair = _two_line(val)
        if pair:
            fb[key] = pair
    vs: dict[str, Any] = {}
    for s in slides:
        if isinstance(s.get("visual_spec"), dict):
            vs = s["visual_spec"]
            break

    s0 = slides[0] if slides else {}
    s1 = slides[1] if len(slides) > 1 else s0
    s2 = slides[2] if len(slides) > 2 else s1
    cta = slides[-1] if slides and slides[-1].get("type") == "cta" else {}
    prod = cta.get("product") or {}

    fb["chapter0"] = str(s0.get("chapter") or s0.get("kicker") or fb["kicker0"])
    fb["kicker0"] = str(s0.get("kicker") or fb["kicker0"])
    fb["kicker1a"] = str(s1.get("label") or fb["kicker1a"])
    fb["kicker1b"] = str(s2.get("label") or fb["kicker1b"])
    fb["kicker2"] = str(s2.get("label") or fb["kicker2"])
    fb["bottle_note"] = str(vs.get("bottle_note") or s1.get("support") or s1.get("text") or fb["bottle_note"])
    fb["margin_quote"] = str(vs.get("margin_quote") or s2.get("support") or s2.get("text") or fb["margin_quote"])
    fb["time_a"] = str(vs.get("time_a") or s1.get("label") or "THE CATCH")
    fb["time_b"] = str(vs.get("time_b") or s2.get("label") or "THE SHIFT")
    raw_chips = vs.get("chips")
    if isinstance(raw_chips, (list, tuple)) and len(raw_chips) >= 2:
        fb["chips2"] = (str(raw_chips[0]), str(raw_chips[1]))
    else:
        fb["chips2"] = (
            str(s1.get("label") or "SOURCE DETAIL"),
            str(s2.get("label") or "PRACTICAL TAKEAWAY"),
        )
    raw_steps = vs.get("step_cards")
    if isinstance(raw_steps, (list, tuple)) and len(raw_steps) >= 3:
        fb["step_cards"] = [
            (str(it[0]), str(it[1]), str(it[2])) for it in raw_steps[:3] if len(it) >= 3
        ]
    else:
        fb["step_cards"] = [
            ("01", str(s1.get("support") or s1.get("label") or "Spot the pattern"), str(s1.get("text") or "")[:90]),
            ("02", str(s2.get("support") or s2.get("label") or "Make the swap"), str(s2.get("text") or "")[:90]),
            ("03", str(cta.get("support") or "Keep it steady"), str(cta.get("text") or "")[:90]),
        ]
    fb["hero_stat"] = str(vs.get("hero_stat") or fb["topic"].replace("_", " ").upper() if "topic" in fb else topic.replace("_", " ").upper())
    # A nutrition-label close-up or result curve must come from actual source
    # data. Never reuse the demo values from a topic's visual fallback.
    fb["bottle_rows"] = vs.get("bottle_rows")
    fb["curve_lbl"] = str(vs.get("hero_stat") or s1.get("label") or "KEY SHIFT")
    fb["book_title"] = str(prod.get("label") or fb["book_title"])
    fb["cta_text"] = str(cta.get("text") or s2.get("text") or "The useful takeaway.")
    fb["keyword"] = str(cta.get("keyword") or "").strip().upper()
    fb["text0_full"] = str(s0.get("text") or "")
    fb["sub0_full"] = str(s0.get("support") or "")
    fb["text1_full"] = str(s1.get("text") or "")
    fb["text2_full"] = str(s2.get("text") or "")
    return fb


def _cta_footer_html(keyword: str, clean_url: str, cls: str = "story-cta-pill") -> str:
    if keyword:
        return (
            f'<div class="{cls}" id="cta-pill">'
            f'Reply <strong>"{_html.escape(keyword)}"</strong> for Chapter 2'
            f'</div>'
        )
    return f'<div class="{cls}" id="cta-pill">{_html.escape(clean_url)}</div>'


def _build_full_bleed_cinema(
    *,
    topic: str,
    pal: dict[str, Any],
    sp: dict[str, Any],
    uris: list[str],
    durs: list[float],
    clean_url: str,
) -> tuple[str, str]:
    """Full-bleed edge-to-edge illustrated film matched frame-for-frame to spoken audio."""
    b_rows = sp.get("bottle_rows")
    if b_rows:
        rows_html = "".join(
            f'<div class="bl-row{" bl-hot" if i == len(b_rows) - 1 else ""}">'
            f'<span>{_html.escape(k)}</span>'
            f'<span class="bl-val">{_html.escape(v)}</span>'
            + ('<span class="bl-hi" id="bl-hi"></span>' if i == len(b_rows) - 1 else '')
            + '</div>'
            for i, (k, v) in enumerate(b_rows)
        )
        bottle_ink_html = (
            f'<div class="bottle-label-ink" id="bottle-label-ink" data-layout-ignore>'
            f'  <div class="bl-hdr">NUTRITION FACTS</div>'
            f'  {rows_html}'
            f'</div>'
        )
    else:
        bottle_ink_html = (
            f'<div class="bottle-pen-oval" id="bottle-label-ink" data-layout-ignore>'
            f'  <svg viewBox="0 0 260 120" width="260" height="120" data-layout-ignore>'
            f'    <ellipse id="pen-oval" cx="130" cy="60" rx="108" ry="42" fill="none"'
            f'             stroke="{pal["accent"]}" stroke-width="3" stroke-dasharray="520" stroke-dashoffset="520"/>'
            f'  </svg>'
            f'</div>'
        )

    media_html = f"""
    <div id="bg-cut-0a" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[0]}" alt="">
      <div class="scrim-film"></div>
    </div>
    <div id="bg-cut-0b" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[1]}" alt="">
      <div class="scrim-film"></div>
      {bottle_ink_html}
    </div>
    <div id="bg-cut-1" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[2]}" alt="">
      <div class="scrim-desk"></div>
    </div>
    <div id="bg-cut-2" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[3]}" alt="">
      <div class="scrim-savory"></div>
    </div>
    <div id="bg-cut-3" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[4]}" alt="">
      <div class="scrim-book"></div>
    </div>"""

    t0_a, t0_b = sp["title0"]
    t1a_a, t1a_b = sp["title1a"]
    t1b_a, t1b_b = sp["title1b"]
    t2_a, t2_b = sp["title2"]
    ch0, ch1 = sp["chips2"]

    scenes_data = [
        # Scene 0: Opening moment — green salad bowl edge-to-edge (concise visual anchor, zero duplicate prose)
        (
            f'<div class="fb-hdr"><span class="fb-kicker">{_html.escape(sp["kicker0"])}</span></div>'
            f'<div class="fb-title-lock">'
            f'  <span class="fb-sans">{_html.escape(t0_a)}</span>'
            f'  <span class="fb-serif">{_html.escape(t0_b)}</span>'
            f'</div>'
        ),
        # Scene 1: First speaks about bottle dressing (1A), then cuts right on "three o'clock" to desk curve (1B)
        (
            f'<div id="sc1-part-a" class="fb-substage">'
            f'  <div class="fb-hdr"><span class="fb-kicker">{_html.escape(sp["kicker1a"])}</span></div>'
            f'  <div class="fb-title-lock">'
            f'    <span class="fb-sans">{_html.escape(t1a_a)}</span>'
            f'    <span class="fb-serif fb-amber">{_html.escape(t1a_b)}</span>'
            f'  </div>'
            f'</div>'
            f'<div id="sc1-part-b" class="fb-substage fb-part-b">'
            f'  <div class="fb-hdr"><span class="fb-kicker">{_html.escape(sp["kicker1b"])}</span></div>'
            f'  <div class="fb-title-lock">'
            f'    <span class="fb-sans">{_html.escape(t1b_a)}</span>'
            f'    <span class="fb-serif fb-coral">{_html.escape(t1b_b)}</span>'
            f'  </div>'
            f'  <div class="fb-curve-wrap" data-layout-ignore>'
            f'    <svg viewBox="0 0 580 230" width="580" height="230" data-layout-ignore>'
            f'      <line x1="45" y1="145" x2="545" y2="145" stroke="rgba(248,247,242,0.18)" stroke-width="2" stroke-dasharray="6 8"/>'
            f'      <path id="fb-wave" d="{sp["curve_pts"]}" fill="none" stroke="{pal["terra"]}" stroke-width="5"'
            f'            stroke-linecap="round" stroke-linejoin="round" stroke-dasharray="900" stroke-dashoffset="900"/>'
            f'      <circle id="fb-wave-dot" cx="{sp["curve_cx"]}" cy="{sp["curve_cy"]}" r="9" fill="{pal["terra"]}" opacity="0"/>'
            f'    </svg>'
            f'    <div class="fb-curve-pill" id="fb-curve-pill">{_html.escape(sp["curve_lbl"])}</div>'
            f'  </div>'
            f'</div>'
        ),
        # Scene 2: Sunlit savory salmon bowl + 2 clean timed story chips
        (
            f'<div class="fb-hdr"><span class="fb-kicker fb-emerald">{_html.escape(sp["kicker2"])}</span></div>'
            f'<div class="fb-title-lock">'
            f'  <span class="fb-sans">{_html.escape(t2_a)}</span>'
            f'  <span class="fb-serif fb-emerald">{_html.escape(t2_b)}</span>'
            f'</div>'
            f'<div class="fb-chips-row">'
            f'  <div class="fb-chip" id="fb-chip-0"><span class="chip-dot"></span>{_html.escape(ch0)}</div>'
            f'  <div class="fb-chip" id="fb-chip-1"><span class="chip-dot"></span>{_html.escape(ch1)}</div>'
            f'</div>'
        ),
        # Scene 3: Upright 3D Hardcover Book Swinging Smoothly Open + calm CTA (captions fade off cleanly!)
        (
            f'<div class="fb-hdr"><span class="fb-kicker">CHAPTER TWO</span></div>'
            f'<div class="book3d-stage" data-layout-allow-overlap>'
            f'  <div class="book3d-wrap" id="book3d-wrap" data-layout-allow-overlap>'
            f'    <div class="book3d-pages" data-layout-allow-overlap data-layout-allow-occlusion>'
            f'      <div class="book-pg book-left">'
            f'        <div class="bk-pg-kicker">NOTES</div>'
            f'        <div class="bk-pg-quote">“{_html.escape(sp["margin_quote"])}”</div>'
            f'      </div>'
            f'      <div class="book-pg book-right">'
            f'        <div class="bk-ch-tag">CHAPTER TWO</div>'
            f'        <div class="bk-title">{_html.escape(sp["book_title"])}</div>'
            f'        <div class="bk-foot">{_html.escape(sp["cta_text"])}</div>'
            f'      </div>'
            f'    </div>'
            f'    <div class="book3d-cover" id="book3d-cover" data-layout-allow-overflow>'
            f'      <div class="cov-face cov-front" style="background:{pal["book_bg"]};">'
            f'        <div class="cov-brand">BALANCE BODY BLUEPRINT</div>'
            f'        <div class="cov-title">{_html.escape(sp["book_title"])}</div>'
            f'        <div class="cov-sub">Chapter Two Inside</div>'
            f'      </div>'
            f'      <div class="cov-face cov-inside-left" style="border-left: 10px solid {pal["book_bg"]};">'
            f'        <div class="bk-pg-kicker">NOTES · CHAPTER 02</div>'
            f'        <div class="bk-pg-quote">“{_html.escape(sp["margin_quote"])}”</div>'
            f'        <div class="bk-pg-foot">Story-led everyday habits</div>'
            f'      </div>'
            f'    </div>'
            f'  </div>'
            f'</div>'
            f'<div class="fb-cta-wrap">'
            f'  {_cta_footer_html(sp["keyword"], clean_url, "fb-cta-pill")}'
            f'  <div class="fb-site">{_html.escape(clean_url)}</div>'
            f'</div>'
        ),
    ]

    cursor = 0.0
    sections = []
    for idx, (inner, dur) in enumerate(zip(scenes_data, durs[:4])):
        sections.append(
            f'<section class="scene clip" id="scene-{idx}" data-start="{cursor:.2f}" '
            f'data-duration="{dur:.2f}" data-track-index="{idx}">{inner}</section>'
        )
        cursor += dur
    return media_html, "\n    ".join(sections)


def build_story_scenes(
    family: str,
    *,
    topic: str,
    pal: dict[str, Any],
    slides: list[dict[str, Any]],
    durs: list[float],
    blog_url: str = "",
    visual_seed: str = "",
) -> tuple[str, str]:
    """Unified Full-Bleed 9:16 Cinema Storytelling across every creative variant.

    Every Reel shares the exact same cohesive full-bleed 1080x1920 cinematography,
    safe-zone typography hierarchy, dark vignettes, and 3D hardcover book resolve
    so quality is uniform across the entire feed — with subtle architectural
    overlays (`story_cinema`, `paper_journal`, `split_story`, `kinetic_poster`,
    `data_pulse`) adding visual freshness without broken templates.
    """
    from urllib.parse import urlsplit

    sp = _spec_for(topic, slides)
    raw_b = (blog_url or "balancebodyblueprint.blogspot.com").strip()
    if "://" not in raw_b:
        raw_b = "https://" + raw_b
    parsed_b = urlsplit(raw_b)
    clean_url = (parsed_b.netloc or raw_b.split("/")[0] or "balancebodyblueprint.blogspot.com").strip()
    seed_key = visual_seed or f"{topic}:{slides[0].get('text', '') if slides else ''}"
    pal = pick_visual_palette(topic, seed_key=seed_key)
    f0a, f0b, f1, f2, f3 = scene_broll_files(topic, slides, seed_key=seed_key)
    uris = [load_scene_data_uri(f) for f in (f0a, f0b, f1, f2, f3)]

    trimmed = list(durs[:4])
    while len(trimmed) < 4:
        trimmed.append(3.5)

    t0_a, t0_b = sp["title0"]
    t1a_a, t1a_b = sp["title1a"]
    t1b_a, t1b_b = sp["title1b"]
    t2_a, t2_b = sp["title2"]
    ch0, ch1 = sp["chips2"]
    steps = sp.get("step_cards") or []

    b_rows = sp.get("bottle_rows")
    if b_rows:
        rows_html = "".join(
            f'<div class="bl-row{" bl-hot" if i == len(b_rows) - 1 else ""}">'
            f'<span>{_html.escape(k)}</span>'
            f'<span class="bl-val">{_html.escape(v)}</span>'
            + ('<span class="bl-hi" id="bl-hi"></span>' if i == len(b_rows) - 1 else '')
            + '</div>'
            for i, (k, v) in enumerate(b_rows)
        )
        bottle_ink_html = (
            f'<div class="bottle-label-ink" id="bottle-label-ink" data-layout-ignore>'
            f'  <div class="bl-hdr">NUTRITION FACTS</div>'
            f'  {rows_html}'
            f'</div>'
        )
    else:
        bottle_ink_html = (
            f'<div class="bottle-pen-oval" id="bottle-label-ink" data-layout-ignore>'
            f'  <svg viewBox="0 0 260 120" width="260" height="120" data-layout-ignore>'
            f'    <ellipse id="pen-oval" cx="130" cy="60" rx="108" ry="42" fill="none"'
            f'             stroke="{pal["accent"]}" stroke-width="3" stroke-dasharray="520" stroke-dashoffset="520"/>'
            f'  </svg>'
            f'</div>'
        )

    if family == "split_story":
        media_html = f"""
    <div id="split-stage" class="split-stage split-fullbleed" data-layout-ignore>
      <div id="split-top" class="split-pane split-top">
        <img id="sp-top-0a" class="bg-img" src="{uris[0]}" alt="">
        <img id="sp-top-2"  class="bg-img sp-fade" src="{uris[3]}" alt="">
        <img id="sp-top-3"  class="bg-img sp-fade" src="{uris[4]}" alt="">
        <div class="scrim-film"></div>
      </div>
      <div id="split-rule" class="split-rule">
        <span class="sp-rule-badge" id="sp-rule-lbl">{_html.escape(sp['time_a'])}  →  {_html.escape(sp['time_b'])}</span>
      </div>
      <div id="split-bot" class="split-pane split-bot">
        <img id="sp-bot-0b" class="bg-img" src="{uris[1]}" alt="">
        <img id="sp-bot-1"  class="bg-img sp-fade" src="{uris[2]}" alt="">
        <div class="scrim-savory"></div>
      </div>
    </div>"""
    else:
        media_html = f"""
    <div id="bg-cut-0a" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[0]}" alt="">
      <div class="scrim-film"></div>
    </div>
    <div id="bg-cut-0b" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[1]}" alt="">
      <div class="scrim-film"></div>
      {bottle_ink_html}
    </div>
    <div id="bg-cut-1" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[2]}" alt="">
      <div class="scrim-desk"></div>
    </div>
    <div id="bg-cut-2" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[3]}" alt="">
      <div class="scrim-savory"></div>
    </div>
    <div id="bg-cut-3" class="bg-wrap bg-full" data-layout-ignore>
      <img class="bg-img" src="{uris[4]}" alt="">
      <div class="scrim-book"></div>
    </div>"""

    def _glass_steps(active_idx: int) -> str:
        items_html = []
        for idx_s in range(3):
            num, hd, _sub = steps[idx_s] if idx_s < len(steps) else (f"0{idx_s+1}", "Key shift", "")
            cls = "cin-step is-cur" if idx_s == active_idx else ("cin-step is-done" if idx_s < active_idx else "cin-step")
            items_html.append(
                f'<div class="{cls}"><span class="cin-snum">{_html.escape(num)}</span>'
                f'<span class="cin-stxt">{_html.escape(hd)}</span></div>'
            )
        return f'<div class="cin-step-rail">{"".join(items_html)}</div>'

    if family == "kinetic_poster":
        s1_extra = _glass_steps(0)
        s2_extra = _glass_steps(1)
    elif family == "data_pulse":
        s1_extra = (
            f'<div class="cin-glass-card">'
            f'  <span class="cin-stat-pill">{_html.escape(sp["hero_stat"])}</span>'
            f'  <p class="cin-glass-sub">{_html.escape(sp["bottle_note"])}</p>'
            f'</div>'
        )
        s2_extra = (
            f'<div class="cin-glass-card cin-glass-sage">'
            f'  <span class="cin-stat-pill cin-stat-sage">{_html.escape(sp["time_b"])}</span>'
            f'  <p class="cin-glass-sub">“{_html.escape(sp["margin_quote"])}”</p>'
            f'</div>'
        )
    elif family == "paper_journal":
        s1_extra = (
            f'<div class="cin-note-line">'
            f'  <svg class="cin-pen-svg" viewBox="0 0 420 20" preserveAspectRatio="none" data-layout-ignore>'
            f'    <path id="jr-ink-path" d="M 6 13 C 120 5, 290 16, 412 8" fill="none" stroke="{pal["accent"]}"'
            f'          stroke-width="4" stroke-linecap="round" stroke-dasharray="440" stroke-dashoffset="440"/>'
            f'  </svg>'
            f'  <p class="cin-glass-sub">“{_html.escape(sp["bottle_note"])}”</p>'
            f'</div>'
        )
        s2_extra = (
            f'<div class="fb-chips-row">'
            f'  <div class="fb-chip" id="fb-chip-0"><span class="chip-dot"></span>{_html.escape(ch0)}</div>'
            f'  <div class="fb-chip" id="fb-chip-1"><span class="chip-dot"></span>{_html.escape(ch1)}</div>'
            f'</div>'
        )
    elif family == "split_story":
        s1_extra = (
            f'<div class="cin-glass-card cin-glass-split">'
            f'  <span class="cin-stat-pill">{_html.escape(sp["time_a"])}</span>'
            f'  <p class="cin-glass-sub">{_html.escape(sp["bottle_note"])}</p>'
            f'</div>'
        )
        s2_extra = (
            f'<div class="cin-glass-card cin-glass-sage">'
            f'  <span class="cin-stat-pill cin-stat-sage">{_html.escape(sp["time_b"])}</span>'
            f'  <p class="cin-glass-sub">“{_html.escape(sp["margin_quote"])}”</p>'
            f'</div>'
        )
    else:
        s1_extra = (
            f'<div class="cin-note-line">'
            f'  <p class="cin-glass-sub">{_html.escape(sp["bottle_note"])}</p>'
            f'</div>'
        )
        s2_extra = (
            f'<div class="fb-chips-row">'
            f'  <div class="fb-chip" id="fb-chip-0"><span class="chip-dot"></span>{_html.escape(ch0)}</div>'
            f'  <div class="fb-chip" id="fb-chip-1"><span class="chip-dot"></span>{_html.escape(ch1)}</div>'
            f'</div>'
        )

    scenes_data = [
        # Scene 0: Unified Full-Bleed Cinema Opener (clean top safe-zone, crisp two-tone headline)
        (
            f'<div class="fb-hdr">'
            f'  <span class="fb-kicker-pill">{_html.escape(sp["kicker0"])}</span>'
            + (
                f'<span class="cin-stat-pill">{_html.escape(sp["hero_stat"])}</span>'
                if sp.get("hero_stat")
                and str(sp["hero_stat"]).upper() not in str(sp["kicker0"]).upper()
                and family in ("data_pulse", "kinetic_poster")
                else ""
            )
            + f'</div>'
            f'<div class="fb-title-lock">'
            f'  <span class="fb-sans">{_html.escape(t0_a)}</span>'
            f'  <span class="fb-serif">{_html.escape(t0_b)}</span>'
            f'</div>'
        ),
        # Scene 1: Cause / Pattern Beat
        (
            f'<div class="fb-hdr"><span class="fb-kicker-pill">{_html.escape(sp["kicker1a"])}</span></div>'
            f'<div class="fb-title-lock">'
            f'  <span class="fb-sans">{_html.escape(t1b_a)}</span>'
            f'  <span class="fb-serif fb-amber">{_html.escape(t1b_b)}</span>'
            f'</div>'
            f'{s1_extra}'
        ),
        # Scene 2: Practical Shift Beat
        (
            f'<div class="fb-hdr"><span class="fb-kicker-pill fb-kicker-emerald">{_html.escape(sp["kicker2"])}</span></div>'
            f'<div class="fb-title-lock">'
            f'  <span class="fb-sans">{_html.escape(t2_a)}</span>'
            f'  <span class="fb-serif fb-emerald">{_html.escape(t2_b)}</span>'
            f'</div>'
            f'{s2_extra}'
        ),
        # Scene 3: Signature Unified 3D Hardcover Book Opening & CTA
        (
            f'<div class="fb-hdr"><span class="fb-kicker-pill">BALANCE BODY BLUEPRINT</span></div>'
            f'<div class="book3d-stage" data-layout-allow-overlap>'
            f'  <div class="book3d-wrap" id="book3d-wrap" data-layout-allow-overlap>'
            f'    <div class="book3d-pages" data-layout-allow-overlap data-layout-allow-occlusion>'
            f'      <div class="book-pg book-left">'
            f'        <div class="bk-pg-kicker">NOTES</div>'
            f'        <div class="bk-pg-quote">“{_html.escape(sp["margin_quote"])}”</div>'
            f'      </div>'
            f'      <div class="book-pg book-right">'
            f'        <div class="bk-ch-tag">FULL GUIDE</div>'
            f'        <div class="bk-title">{_html.escape(sp["book_title"])}</div>'
            f'        <div class="bk-foot">{_html.escape(sp["cta_text"])}</div>'
            f'      </div>'
            f'    </div>'
            f'    <div class="book3d-cover" id="book3d-cover" data-layout-allow-overflow>'
            f'      <div class="cov-face cov-front" style="background:{pal["book_bg"]};">'
            f'        <div class="cov-brand">BALANCE BODY BLUEPRINT</div>'
            f'        <div class="cov-title">{_html.escape(sp["book_title"])}</div>'
            f'        <div class="cov-sub">Inside This Guide</div>'
            f'      </div>'
            f'      <div class="cov-face cov-inside-left" style="border-left: 10px solid {pal["book_bg"]};">'
            f'        <div class="bk-pg-kicker">KEY TAKEAWAY</div>'
            f'        <div class="bk-pg-quote">“{_html.escape(sp["margin_quote"])}”</div>'
            f'        <div class="bk-pg-foot">Story-led everyday habits</div>'
            f'      </div>'
            f'    </div>'
            f'  </div>'
            f'</div>'
            f'<div class="fb-cta-wrap">'
            f'  {_cta_footer_html(sp["keyword"], clean_url, "fb-cta-pill")}'
            f'  <div class="fb-site">{_html.escape(clean_url)}</div>'
            f'</div>'
        ),
    ]

    cursor = 0.0
    sec_html: list[str] = []
    for idx, (inner, dur) in enumerate(zip(scenes_data, trimmed)):
        sec_html.append(
            f'<section class="scene clip" id="scene-{idx}" data-start="{cursor:.2f}" '
            f'data-duration="{dur:.2f}" data-track-index="{idx}">{inner}</section>'
        )
        cursor += dur
    return media_html, "\n    ".join(sec_html)
