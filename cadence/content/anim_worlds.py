"""Creative visual worlds for story-driven HyperFrames Reels.

Primary style (`story_cinema`) pairs unhurried narrative voiceover with full-bleed
1080x1920 scene photography, subtle word-synchronized visual illustrations (in-bottle
ink, afternoon focus wave, clean savory shift markers, 3D opening hardcover book),
and zero duplicated caption blocks. Alternate editorial modes (`paper_journal` and
`split_story`) remain available cleanly when explicitly selected.
"""
from __future__ import annotations

import os as _os
import base64
import hashlib
import html as _html
import random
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


# Bundled stills nothing may select, whatever pool they are listed in.
# nutrition_label_scan.jpg is named for reading a nutrition label, and the
# picture is a wine bottle held up in a wine shop with more wine on the
# shelves behind it. It reached a finished clean-eating Reel. The fetched-clip
# filter cannot catch this: it matches provider titles, and a bundled still
# has only a filename, which here describes the intent rather than the image.
_OFF_BRAND_SCENES = frozenset({"nutrition_label_scan.jpg"})


def scene_broll_cuts(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
    count: int = 8,
) -> list[str]:
    """Return *count* unique full-bleed topic photography cuts without adjacent repeats."""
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

    scenes_dir = settings().assets_path / "scenes"
    # The built-in list first, then anything `run.py fetch-scenes` has brought
    # in for this topic. The fetched ones carry a recorded licence in
    # scenes.json; the built-in 27 carry nothing, which is its own problem but
    # not one to fix by deleting the only images the pools have.
    from . import scene_library

    # Top the pool up before reading it. Clips carry the motion now, but these
    # photographs are still what a Reel falls back to, and on their own they
    # are the built-in 27 - six to eight per topic, so an eight-cut Reel repeats
    # itself and consecutive Reels on a topic draw from the same handful. Left
    # to `run.py fetch-scenes`, the pool only grows when someone remembers to
    # run it. This is quiet and cheap: it returns immediately once the pool is
    # deep enough, when no key is set, or while a provider is rate limiting.
    try:
        scene_library.ensure_topic_pool(eff_topic, want=max(14, count * 2))
    except Exception:
        pass
    try:
        fetched = scene_library.topic_pool(eff_topic)
    except Exception:
        fetched = []
    base_pool = [
        f for f in list(_TOPIC_POOL.get(eff_topic, _TOPIC_POOL["general"])) + fetched
        if (scenes_dir / f).exists() and f not in _OFF_BRAND_SCENES
    ]
    base_pool = list(dict.fromkeys(base_pool))
    # Supplement from clean complementary lifestyle pools when an 8-cut Reel exceeds 6-7 images
    if len(base_pool) < count:
        for alt_topic in ("wellbeing", "nutrition", "energy", "fitness"):
            if alt_topic == eff_topic:
                continue
            alt_pool = list(_TOPIC_POOL.get(alt_topic, ()))
            try:
                alt_pool += scene_library.topic_pool(alt_topic)
            except Exception:
                pass
            for f in alt_pool:
                if f not in base_pool and (scenes_dir / f).exists():
                    base_pool.append(f)
                if len(base_pool) >= count:
                    break
            if len(base_pool) >= count:
                break

    if base_pool and len(base_pool) >= 2:
        effective_seed = seed_key or (str(slides[0].get("text") or "") if slides else "")
        # Taking `count` consecutive images from a rotating start meant every
        # Reel in a topic showed the same photographs in the same cyclic order —
        # only the entry point moved. With a pool of eight and eight cuts to
        # fill, that is the same film every time. A seeded shuffle draws a
        # genuinely different order, and a different subset as soon as the pool
        # is larger than the cut count.
        rng = random.Random(f"{effective_seed}|{eff_topic}|{len(base_pool)}")
        shuffled = list(base_pool)
        rng.shuffle(shuffled)
        out: list[str] = []
        while len(out) < max(1, count):
            for name in shuffled:
                # Never the same photograph twice in a row across a wrap.
                if out and name == out[-1]:
                    continue
                out.append(name)
                if len(out) >= max(1, count):
                    break
            rng.shuffle(shuffled)
        return out

    fallback = [
        SCENE_PHOTOS.get(eff_topic, SCENE_PHOTOS["general"])[0],
        "energy_sunrise.jpg",
        SCENE_PHOTOS.get(eff_topic, SCENE_PHOTOS["general"])[1],
        "wellbeing_table.jpg",
    ]
    return [fallback[i % len(fallback)] for i in range(max(1, count))]


def scene_broll_files(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
) -> tuple[str, str, str, str, str]:
    """Return a 5-cut photography tuple (open_a, detail_b, turn, shift, close)."""
    cuts = scene_broll_cuts(topic, slides, seed_key=seed_key, count=5)
    return (cuts[0], cuts[1], cuts[2], cuts[3], cuts[4])


def scene_assets_for(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
) -> list[str]:
    """Every scene-library file a render with these inputs could put on screen.

    Selection is deterministic in (topic, slides, seed), so this answers the
    question after the fact without the renderer having to report back. It
    returns what the cuts could draw on rather than the exact set one
    archetype used: crediting a file that did not make the cut costs a line,
    missing one that did is a licence breach.

    Scope note: this covers the scene library only. Motion clips now come from
    `video_library`, which keeps each clip's licence in its own clips.json and
    is not represented here, so a Coverr clip's attribution is not produced by
    this path.
    """
    return sorted(set(scene_broll_cuts(topic, slides, seed_key=seed_key, count=8)))


def _two_line(text: str, *, max_chars: int = 44) -> tuple[str, str] | None:
    """Split a sentence into two display lines cleanly without returning None on long clauses."""
    text = " ".join(str(text or "").replace("…", " ").split()).strip(" .")
    if not text:
        return None

    candidates: list[str] = []
    if len(text) <= max_chars * 2:
        candidates.append(text)
    else:
        first_sent = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
        if 12 <= len(first_sent) <= max_chars * 2:
            candidates.append(first_sent)
        words = text.split()
        for limit in (12, 10, 8, 7, 6):
            snippet = " ".join(words[:limit]).rstrip(" ,;:-—")
            if 12 <= len(snippet) <= max_chars * 2 and snippet not in candidates:
                candidates.append(snippet)

    for cand in candidates:
        if not (12 <= len(cand) <= max_chars * 2):
            continue
        for sep in (". ", " — ", " – ", "; ", ", "):
            if sep in cand:
                head, tail = cand.split(sep, 1)
                head, tail = head.strip(" .,;—–"), tail.strip(" .,;—–")
                if 3 <= len(head) <= max_chars and 3 <= len(tail) <= max_chars:
                    punct = "." if sep.startswith(".") else ""
                    return (head + punct, tail if tail.endswith((".", "?", "!")) else tail + ".")

        words = cand.split()
        if len(words) < 3:
            continue
        best, best_gap = 1, 10**6
        running = 0
        for i, w in enumerate(words[:-1]):
            running += len(w) + 1
            gap = abs(running - len(cand) / 2)
            if gap < best_gap:
                best, best_gap = i + 1, gap
        head = " ".join(words[:best]).strip(" ,;")
        tail = " ".join(words[best:]).strip(" ,;")
        if 3 <= len(head) <= max_chars and 3 <= len(tail) <= max_chars:
            return (head, tail if tail.endswith((".", "?", "!")) else tail + ".")
    return None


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
        if key == "title1b" and not val:
            val = str(src.get("text") or "")
        pair = _two_line(val)
        if not pair and field == "text" and src.get("support"):
            pair = _two_line(str(src.get("support") or ""))
        if not pair and idx > 0 and slides and slides[0].get("support"):
            pair = _two_line(str(slides[0].get("support") or ""))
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
    # The real cover art, cached locally by the catalog sync. The closing frame
    # names a specific book, so it should show that book rather than a generic
    # graphic. Staged into the render work dir as assets/covers/<file>.
    _cover = str(prod.get("cover_path") or "")
    fb["book_cover"] = _os.path.basename(_cover) if _cover and _os.path.exists(_cover) else ""
    fb["cta_text"] = str(cta.get("text") or s2.get("text") or "The useful takeaway.")
    fb["keyword"] = str(cta.get("keyword") or "").strip().upper()
    fb["text0_full"] = str(s0.get("text") or "")
    fb["sub0_full"] = str(s0.get("support") or "")
    fb["text1_full"] = str(s1.get("text") or "")
    fb["text2_full"] = str(s2.get("text") or "")
    return fb


_LEADING_FILLER = {"the", "a", "an", "and", "&", "of", "for", "your", "my",
                   "to", "in", "on", "with"}


def _book_label(title: str, *, max_chars: int = 42) -> str:
    """The book's name, short enough to sit on one line in the closing pill.

    Catalogue titles run long - "The Busy Professional's Clean Eating & Meal
    Prep Playbook" - and three wrapped rows of type turn the closing frame
    into a block of advertising.

    Trim from the front, not the back. A catalogue title carries its name at
    the end, so cutting the tail leaves "The Busy Professional's Clean
    Eating...", which names no book at all. Dropping leading words instead
    lands on "Clean Eating & Meal Prep Playbook", which is what it is called.
    """
    name = " ".join(str(title or "").split())
    if len(name) <= max_chars:
        return name
    words = name.split()
    while len(words) > 3 and len(" ".join(words)) > max_chars:
        words.pop(0)
    while len(words) > 3 and words[0].lower().strip(".,") in _LEADING_FILLER:
        words.pop(0)
    label = " ".join(words)
    if len(label) <= max_chars:
        return label
    cut = label[:max_chars].rsplit(" ", 1)[0].rstrip(" ,&-")
    return f"{cut}…" if cut else label[:max_chars]


def _cta_footer_html(
    keyword: str,
    clean_url: str,
    cls: str = "story-cta-pill",
    *,
    book_title: str = "",
    book_cover: str = "",
) -> str:
    label = _book_label(book_title)
    book_line = (
        f'<span class="cta-book-name">{_html.escape(label)}</span>'
        if label else ""
    )
    # Real cover artwork, animated in so the closing frame presents the book
    # rather than only naming it.
    cover_html = (
        f'<img class="cta-book-cover" id="cta-cover" '
        f'src="assets/covers/{_html.escape(book_cover)}" alt="" />'
        if book_cover else ""
    )
    # A Reel sells the book now, so the closing pill is a purchase invitation.
    # It used to read "Comment KEYWORD for the Guide", which asks for a DM
    # rather than a sale and contradicts the spoken close.
    if book_title:
        return (
            f'<div class="{cls}{" has-cover" if cover_html else ""}" id="cta-pill" data-layout-ignore>'
            f'{cover_html}'
            f'<span class="cta-copy">{book_line}'
            f'<span class="cta-action">Get it in our bookstore &middot; link in bio</span>'
            f'</span>'
            f'</div>'
        )
    if keyword:
        return (
            f'<div class="{cls}" id="cta-pill" data-layout-ignore>'
            f'{cover_html}'
            f'<span class="cta-copy"><span class="cta-action">'
            f'Comment <strong>"{_html.escape(keyword)}"</strong> for the Guide</span></span>'
            f'</div>'
        )
    return f'<div class="{cls}" id="cta-pill" data-layout-ignore>{cover_html}{_html.escape(clean_url)}</div>'


def _format_hook_line(text: str, *, accent_tail: bool = False) -> str:
    """Highlight the sharpest pivot phrase subtly while keeping clean typographic hierarchy."""
    escaped = _html.escape(text)
    if not accent_tail:
        return escaped
    words = text.split()
    if len(words) < 2:
        return escaped
    split_at = max(1, len(words) - 2) if len(words) >= 4 else max(1, len(words) - 1)
    head = _html.escape(" ".join(words[:split_at]))
    tail = _html.escape(" ".join(words[split_at:]))
    return f'{head} <span class="hook-accent">{tail}</span>'


def _hook_card_html(title0: Any, hold_s: float, cls: str = "story-hook") -> str:
    """The opening hook, held cleanly on frame 0 with highlighted focal clause."""
    if isinstance(title0, (tuple, list)):
        lines_out = [str(v).strip() for v in title0]
    else:
        lines_out = [str(title0 or "").strip()]
    lines_out = [l for l in lines_out if l][:2]
    if not lines_out:
        return ""
    last_i = len(lines_out) - 1
    body = "".join(
        f'<span class="hook-line">{_format_hook_line(l, accent_tail=(idx == last_i))}</span>'
        for idx, l in enumerate(lines_out)
    )
    longest = max(len(l) for l in lines_out)
    size = ("" if longest <= 20 else
            " hook-md" if longest <= 26 else
            " hook-sm" if longest <= 32 else
            " hook-xs")
    return (
        f'<div class="{cls}{size}" id="hook-card" data-hook-until="{hold_s:.2f}" '
        f'data-layout-ignore>{body}</div>'
    )


def _hook_hold_seconds(title0: Any, scene0_dur: float) -> float:
    """How long to hold the hook card.

    Long enough to read at 84px — roughly 2.6 words a second — but never past
    the first cut, because the card belongs to scene 0 and the captions have to
    get going before the second photograph lands.
    """
    if isinstance(title0, (tuple, list)):
        text = " ".join(str(v) for v in title0)
    else:
        text = str(title0 or "")
    words = len([w for w in text.split() if w])
    want = 0.6 + words / 2.6
    # The old ceiling was a flat 3.2s, which clipped any hook past about
    # seven words no matter how long scene 0 actually ran. Scene 0 is now
    # sized to its own reading time, so the card may use all of it: the only
    # rule left is that the hook never outlives its own cut.
    ceiling = max(1.2, min(float(scene0_dur or 3.5), 5.0))
    return round(max(1.4, min(want, ceiling)), 2)


def _build_full_bleed_cinema(
    *,
    topic: str,
    pal: dict[str, Any],
    sp: dict[str, Any],
    uris: list[str],
    durs: list[float],
    clean_url: str,
    video_clips: list[dict[str, Any]] | None = None,
    cut_times: list[float] | None = None,
) -> tuple[str, str]:
    """Unified full-bleed multi-cut editorial canvas combining Coverr HD video & bright photos."""
    total_s = max(4.0, float(sum(durs) or 14.0))
    # One cut roughly every four seconds: a 60-second story needs about
    # fourteen, not the eight a 28-second one used, or the footage sits still.
    n_cuts = max(len(uris), 8, int(round(total_s / 4.2)))
    cuts = list(cut_times or [])
    if len(cuts) < n_cuts:
        step = total_s / max(1, n_cuts)
        cuts = [round(i * step, 3) for i in range(n_cuts)]

    clips = [c for c in (video_clips or []) if c.get("file")]
    # Never emit more video elements than a headless render will decode.
    from .render_hyperframes import MAX_VIDEO_CUTS
    clips = clips[:MAX_VIDEO_CUTS]
    # Place distinct real motion clips on high-leverage editorial slots while
    # alternating crisp macro/editorial photography so zero clips ever repeat.
    preferred_slots = tuple(range(0, n_cuts, 2)) + tuple(range(1, n_cuts, 2))
    slot_video: dict[int, dict[str, Any]] = {}
    for ci, clip in enumerate(clips[:n_cuts]):
        slot_video[preferred_slots[ci]] = clip

    media_layers: list[str] = [
        f'    <div id="bg-fallback" class="bg-wrap-base" data-layout-ignore>\n'
        f'      <img class="bg-img" src="{uris[0]}" alt="">\n'
        f'    </div>'
    ]
    for idx_cut in range(n_cuts):
        uri = uris[idx_cut % len(uris)]
        k_start = float(cuts[idx_cut]) if idx_cut < len(cuts) else (idx_cut * total_s / n_cuts)
        k_end = float(cuts[idx_cut + 1]) if (idx_cut + 1) < len(cuts) else total_s
        k_dur = max(0.45, round(k_end - k_start, 2))
        vclip = slot_video.get(idx_cut)
        if vclip is not None:
            fname = _html.escape(str(vclip["file"]), quote=True)
            clip_dur = float(vclip.get("duration_s") or vclip.get("duration") or 4.5)
            # Never overshoot the encoded clip length or stall on a held tail frame.
            play_dur = round(min(k_dur + 0.12, max(0.45, clip_dur - 0.1)), 2)
            m_start = 0.20 if (clip_dur - play_dur) >= 0.40 else 0.0
            rate = 1.04 if (clip_dur - m_start) >= play_dur * 1.06 else 1.0
            media_layers.append(
                f'    <video id="bg-cut-{idx_cut}" class="clip bg-video" '
                f'src="assets/clips/{fname}" '
                f'data-start="{k_start:.2f}" data-duration="{play_dur:.2f}" '
                f'data-media-start="{m_start:.2f}" data-playback-rate="{rate:.2f}" '
                f'muted playsinline data-track-index="0" data-layout-ignore></video>'
            )
        else:
            media_layers.append(
                f'    <div id="bg-cut-{idx_cut}" class="bg-wrap bg-full" data-layout-ignore>\n'
                f'      <img class="bg-img" src="{uri}" alt="">\n'
                f'    </div>'
            )
    media_layers.append('    <div id="editorial-scrim-global" class="editorial-scrim" data-layout-ignore></div>')
    media_layers.append('    <div id="cut-fx" data-layout-ignore></div>')
    media_html = "\n" + "\n".join(media_layers)

    # The closing scene carries the call to action + book bridge. Without it the Reel
    # never tells anyone which guide the DM automation sends when they comment.
    cta_html = _cta_footer_html(
        str(sp.get("keyword") or ""),
        clean_url,
        book_title=str(sp.get("book_title") or ""),
        book_cover=str(sp.get("book_cover") or ""),
    )

    # The opening scene carries the hook. See _hook_card_html for why this had
    # to come back: without it the cover frame is whatever two words of the
    # voiceover happen to land at t=0.
    hook_hold = _hook_hold_seconds(sp.get("title0"), durs[0] if durs else 3.5)
    hook_html = _hook_card_html(sp.get("title0"), hook_hold)

    cursor = 0.0
    sections: list[str] = []
    last = len(durs) - 1
    for idx, dur in enumerate(durs):
        body = (hook_html if idx == 0 else "") + (cta_html if idx == last else "")
        sections.append(
            f'<section class="scene clip" id="scene-{idx}" data-start="{cursor:.2f}" '
            f'data-duration="{dur:.2f}" data-track-index="{idx}">{body}</section>'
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
    video_clips: list[dict[str, Any]] | None = None,
    cut_times: list[float] | None = None,
) -> tuple[str, str]:
    """Unified Full-Bleed Editorial Multi-Cut Pattern across every Reel.

    Every video follows one clean, cohesive visual grammar inspired by crisp
    overhead/lifestyle creator reels: 8 bright full-bleed Coverr HD motion &
    photography cuts with smooth alternating organic motion and zero UI boxes,
    paper borders, doodles, split frames, or 3D book popups — letting centered
    kinetic word bursts carry attention cleanly into the matching book CTA.
    """
    from urllib.parse import urlsplit

    sp = _spec_for(topic, slides)
    pub_raw = (settings().public_url or "").strip()
    if pub_raw and "localhost" not in pub_raw and "127.0.0.1" not in pub_raw:
        clean_url = (urlsplit(pub_raw).netloc + "/books").strip("/")
    else:
        raw_b = (blog_url or "balancebodyblueprint.blogspot.com").strip()
        if "://" not in raw_b:
            raw_b = "https://" + raw_b
        parsed_b = urlsplit(raw_b)
        clean_url = (parsed_b.netloc or raw_b.split("/")[0] or "balancebodyblueprint.blogspot.com").strip()

    seed_key = visual_seed or f"{topic}:{slides[0].get('text', '') if slides else ''}"
    pal = pick_visual_palette(topic, seed_key=seed_key)
    cuts = scene_broll_cuts(topic, slides, seed_key=seed_key, count=8)
    uris = [load_scene_data_uri(f) for f in cuts]

    clips = list(video_clips) if video_clips is not None else None
    if clips is None:
        try:
            from cadence.content import video_library
            story_queries = [str(s.get("visual_query") or "").strip() for s in slides if s.get("visual_query")]
            clips = video_library.clips_for_story(
                topic, count=max(4, min(12, len(slides) * 2)), seed_key=seed_key,
                queries=story_queries or None, auto_fetch=False,
            )
        except Exception:
            clips = []

    # Every beat gets a scene, and no scene is invented. Truncating to four
    # here is what used to cap a Reel at the old length; padding up to four is
    # the opposite mistake, and worse. The durations come from the narration,
    # so an invented fifth scene is stage time the voice never fills: a
    # three-beat Reel grew a fourth scene at 12.60s over audio that stopped at
    # 12.58s, and the closing ask was rendered, correctly, into dead air.
    trimmed = list(durs) or [3.5] * max(1, len(slides))

    return _build_full_bleed_cinema(
        topic=topic,
        pal=pal,
        sp=sp,
        uris=uris,
        durs=trimmed,
        clean_url=clean_url,
        video_clips=clips,
        cut_times=cut_times,
    )
