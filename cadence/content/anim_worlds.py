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
import pathlib
import random
import shutil
import urllib.parse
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


# Where clip proxies are staged inside the HyperFrames render directory, and
# the prefix the composition references them by.
CLIP_STAGE_DIR = "clips"


def remote_render_wanted() -> bool:
    """True when the sidecar will render, so local file paths are useless."""
    return bool((settings().hyperframes_url or "").strip())


def scene_clip_src(filename: str) -> str:
    """A URL the renderer can fetch a clip from, or "" to use the photograph.

    There are exactly two cases, and they want different things.

    The sidecar renders on another machine, which cannot see this disk, so it
    gets the delivery file over the public /m/ route - the same path Instagram
    downloads the finished Reel from.

    A local Chrome gets a seek-friendly proxy by *relative* path. Both halves
    of that matter. The composition seeks a clip rather than playing it, and a
    stock 1080p clip with keyframes seconds apart cannot be seeked fast enough
    to paint (see render_video.make_seek_proxy). And HyperFrames renders a
    directory by serving it over http, where a page may not load a file://
    subresource - the browser refuses it silently, with no network error to
    log, which is why the clip layer came out black even with a working
    decoder and a bright source file. A relative path is same-origin;
    _render_via_local_cli stages the proxy into the render directory under
    clips/ so the name resolves.

    When no proxy can be built there is no clip to show, and saying so lets
    the still take the cut. The alternative - handing back a /m/ URL that only
    resolves while the web server happens to be up - is worse than it looks:
    HyperFrames fails the whole composition on the first asset it cannot
    fetch, and the Reel falls back to the weaker built-in renderer with no
    sign anything went wrong except the file name.
    """
    src = settings().assets_path / "scenes" / filename

    if remote_render_wanted():
        root = (settings().public_url or "").rstrip("/")
        if not root:
            return ""
        dst = settings().media_path / filename
        try:
            if src.exists() and (
                    not dst.exists() or dst.stat().st_size != src.stat().st_size):
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        except OSError:
            return ""
        return f"{root}/m/{urllib.parse.quote(filename)}"

    try:
        from . import render_video as _rv
        proxy = _rv.make_seek_proxy(src, settings().media_path)
    except Exception:
        return ""
    if not proxy:
        return ""
    # Footage too dark to read beats no footage at all only in theory. A
    # measurement that fails comes back negative and is not held against the
    # clip - ffmpeg not answering is not evidence about the picture.
    try:
        luma = _rv.clip_mean_luma(proxy)
    except Exception:
        luma = -1.0
    if 0.0 <= luma < _rv.CLIP_LUMA_FLOOR:
        return ""
    return f"{CLIP_STAGE_DIR}/{urllib.parse.quote(pathlib.Path(proxy).name)}"


def effective_topic(topic: str, slides: list[dict[str, Any]] | None = None) -> str:
    """The topic the photography should actually come from.

    A `wellbeing` or `general` post about protein is a nutrition film; reading
    the slides keeps the pictures on the subject rather than on the label.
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
    return eff_topic


def scene_broll_clips(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
    count: int = 8,
) -> list[str]:
    """Video clips for the cuts, or [] when there are none to use.

    Off unless `CADENCE_SCENE_VIDEO` is set. A clip that has not buffered
    renders as a black frame rather than an error, so this is not something
    to switch on without watching the output first.
    """
    if not settings().scene_video:
        return []
    from . import scene_library

    eff_topic = effective_topic(topic, slides)
    scenes_dir = settings().assets_path / "scenes"
    try:
        pool = [f for f in scene_library.video_pool(eff_topic)
                if (scenes_dir / f).exists()]
    except Exception:
        return []
    if not pool:
        return []
    want = max(1, count)
    # One clip cannot avoid following itself. Without this the "no adjacent
    # repeat" rule below rejects the only candidate on every pass and the loop
    # never terminates.
    if len(pool) == 1:
        return [pool[0]] * want

    rng = random.Random(f"clip|{seed_key}|{eff_topic}|{len(pool)}")
    shuffled = list(pool)
    rng.shuffle(shuffled)
    out: list[str] = []
    while len(out) < want:
        progressed = False
        for name in shuffled:
            if out and name == out[-1]:
                continue
            out.append(name)
            progressed = True
            if len(out) >= want:
                break
        if not progressed:        # belt and braces: never spin
            out.append(shuffled[0])
        rng.shuffle(shuffled)
    return out


def scene_broll_cuts(
    topic: str,
    slides: list[dict[str, Any]] | None = None,
    *,
    seed_key: str = "",
    count: int = 8,
) -> list[str]:
    """Return *count* unique full-bleed topic photography cuts without adjacent repeats."""
    eff_topic = effective_topic(topic, slides)

    scenes_dir = settings().assets_path / "scenes"
    # The built-in list first, then anything `run.py fetch-scenes` has brought
    # in for this topic. The fetched ones carry a recorded licence in
    # scenes.json; the built-in 27 carry nothing, which is its own problem but
    # not one to fix by deleting the only images the pools have.
    from . import scene_library

    try:
        fetched = scene_library.topic_pool(eff_topic)
    except Exception:
        fetched = []
    base_pool = [
        f for f in list(_TOPIC_POOL.get(eff_topic, _TOPIC_POOL["general"])) + fetched
        if (scenes_dir / f).exists()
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
    """Every library file a render with these inputs could put on screen.

    Selection is deterministic in (topic, slides, seed), so this answers the
    question after the fact without the renderer having to report back. It
    returns the union of the still cuts and the clip cuts rather than the
    exact set a particular archetype used: crediting a file that did not make
    the cut costs a line, missing one that did is a licence breach.
    """
    out = list(scene_broll_cuts(topic, slides, seed_key=seed_key, count=8))
    out += list(scene_broll_clips(topic, slides, seed_key=seed_key, count=8))
    return sorted(set(out))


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
    """The book's name, short enough to sit on one line under the pill.

    Catalogue titles run long - "The Busy Professional's Clean Eating & Meal
    Prep Playbook" - and a second row of wrapped type under the call to action
    turns a mention into a block of advertising. Trim at a word.
    """
    name = " ".join(str(title or "").split())
    if len(name) <= max_chars:
        return name

    # Trim from the front, not the back. A catalogue title carries its name at
    # the end - "... & Meal Prep Playbook" - and the qualifier at the start is
    # the disposable part, so cutting the tail would leave "The Busy
    # Professional's Clean Eating...", which names no book at all. Dropping
    # leading words instead lands on "Clean Eating & Meal Prep Playbook",
    # which is what the thing is actually called.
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


def _cta_footer_html(keyword: str, clean_url: str, cls: str = "story-cta-pill",
                     book: str = "") -> str:
    """The closing call to action, and under it the name of what it leads to.

    The pill said "for the Guide", which names nothing. A viewer who never
    comments learns only that the account has something to sell; a viewer who
    does comment gets a book in their inbox they were never shown. Naming it
    costs one line and makes the ask concrete, and a concrete ask is the one
    that gets acted on.

    It stays a second line, smaller and dimmer, deliberately. A Reel that
    leads with the product is an ad, and an ad does not get watched to the
    end - which would cost the watch time the whole account is ranked on. The
    book is mentioned here, at the point someone has already decided to stay.
    """
    label = _book_label(book)
    book_line = (
        f'<div class="story-cta-book">{_html.escape(label)}</div>' if label else ""
    )
    # data-layout-ignore, like every other overlay in this composition. The
    # HyperFrames layout engine claims any element that does not carry it and
    # lays the element out itself, which moved the pill off the frame - so the
    # prompt to comment has never once appeared in a rendered Reel, and the
    # comment-to-DM funnel has been waiting on an ask nobody was ever shown.
    # The hook card, all eight background cuts and the karaoke dock are all
    # marked; this was the only overlay that was not.
    if keyword:
        return (
            f'<div class="{cls}" id="cta-pill" data-layout-ignore>'
            f'Comment <strong>"{_html.escape(keyword)}"</strong> for the Guide'
            f'{book_line}'
            f'</div>'
        )
    return (f'<div class="{cls}" id="cta-pill" data-layout-ignore>'
            f'{_html.escape(clean_url)}{book_line}</div>')


def _hook_card_html(title0: Any, hold_s: float, cls: str = "story-hook") -> str:
    """The opening hook, held on frame 0.

    The unified full-bleed pattern dropped every title card, so the only text in
    the film was the karaoke caption — and its first burst is one or two words
    of the voiceover. That made the cover frame, the single thing that has to
    stop a scroll, read "alarm clock". `_spec_for` was still resolving title0
    from slide 0 and nothing displayed it, exactly as it was still resolving the
    CTA keyword that nothing displayed.

    The card carries the post's own opening line, holds long enough to read, and
    the captions stay dark underneath it (see `data-hook-until`) so the two
    never stack on the same pixels.
    """
    if isinstance(title0, (tuple, list)):
        lines_out = [str(v).strip() for v in title0]
    else:
        lines_out = [str(title0 or "").strip()]
    lines_out = [l for l in lines_out if l][:2]
    if not lines_out:
        return ""
    body = "".join(
        f'<span class="hook-line">{_html.escape(l)}</span>' for l in lines_out
    )
    # _two_line allows up to 44 characters a line, which at the default 88px
    # wraps and turns a two-line hook into three ragged ones. Step the type down
    # so each line survives on one row inside the 936px safe width.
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
    clips: list[str] | None = None,
) -> tuple[str, str]:
    """Unified full-bleed multi-cut editorial canvas matching the DgIS-YrAkxf style pattern."""
    clips = list(clips or [])
    media_layers: list[str] = []
    for idx_cut, uri in enumerate(uris):
        # A clip where the library has one, the still otherwise. Mixed is fine
        # and deliberate: a half-stocked video pool should lift the cuts it can
        # rather than hold the whole Reel back to stills.
        clip = clips[idx_cut] if idx_cut < len(clips) else ""
        clip_src = scene_clip_src(clip) if clip else ""
        if clip_src:
            # The photograph stays underneath the clip, always. A <video> that
            # has not decoded a frame paints nothing, and the renderer has
            # been caught capturing exactly that - the later cuts of a Reel
            # came out black while the clips measured bright on disk and the
            # same page drove correctly in a live browser. With the still
            # beneath it the worst case is a photographic cut instead of a
            # hole, and when the clip does decode it covers the still
            # completely, so this costs nothing anyone can see.
            layer = (f'      <img class="bg-img bg-still-under" src="{uri}" alt="">\n'
                     f'      <video class="bg-img bg-clip" src="{clip_src}" '
                     f'muted playsinline preload="auto" data-clip="1"></video>')
        else:
            layer = f'      <img class="bg-img" src="{uri}" alt="">'
        media_layers.append(
            f'    <div id="bg-cut-{idx_cut}" class="bg-wrap bg-full" data-layout-ignore>\n'
            f'{layer}\n'
            f'      <div class="editorial-scrim"></div>\n'
            f'    </div>'
        )
    media_html = "\n" + "\n".join(media_layers)

    # The closing scene carries the call to action. Without it the Reel never
    # tells anyone to comment the keyword, and the comment-to-DM funnel — the
    # best-converting thing in the system, and the reason the keyword is
    # resolved in _spec_for at all — has no prompt to act on. The pill is the
    # only chrome left in this pattern, so it is deliberately small and sits
    # clear of the centred captions.
    cta_html = _cta_footer_html(
        str(sp.get("keyword") or ""), clean_url,
        book=str(sp.get("book_title") or ""),
    )

    # The opening scene carries the hook. See _hook_card_html for why this had
    # to come back: without it the cover frame is whatever two words of the
    # voiceover happen to land at t=0.
    hook_hold = _hook_hold_seconds(sp.get("title0"), durs[0] if durs else 3.5)
    hook_html = _hook_card_html(sp.get("title0"), hook_hold)

    cursor = 0.0
    sections: list[str] = []
    last = len(durs[:4]) - 1
    cta_from = 0.0
    for idx, dur in enumerate(durs[:4]):
        if idx == last:
            cta_from = cursor
        body = hook_html if idx == 0 else ""
        sections.append(
            f'<section class="scene clip" id="scene-{idx}" data-start="{cursor:.2f}" '
            f'data-duration="{dur:.2f}" data-track-index="{idx}">{body}</section>'
        )
        cursor += dur

    # The call to action sits outside the sections, beside the karaoke dock.
    #
    # These <section data-track-index> elements are HyperFrames' own track
    # schema, not ours, and HyperFrames drives their visibility itself. A
    # magenta marker placed in all four paints for the opening seconds of
    # scene 0 and never again - so anything parked in the closing section is
    # never shown. That is why no Reel has ever displayed the prompt to
    # comment, and why the comment-to-DM funnel has been waiting on an ask
    # that was not on screen. The hook card survives only because it happens
    # to fall inside the window scene 0 is painted for.
    #
    # Out here, beside the karaoke dock that updates for the whole film,
    # renderAt owns the timing: data-cta-from is when the closing scene
    # begins, and the pill fades in there and stays to the end.
    cta_timed = cta_html.replace(
        'id="cta-pill"', f'id="cta-pill" data-cta-from="{cta_from:.2f}"', 1)
    return media_html, "\n    ".join(sections) + "\n    " + cta_timed


def build_story_scenes(
    family: str,
    *,
    topic: str,
    pal: dict[str, Any],
    slides: list[dict[str, Any]],
    durs: list[float],
    blog_url: str = "",
    visual_seed: str = "",
    num_cuts: int = 8,
) -> tuple[str, str]:
    """Unified Full-Bleed Editorial Multi-Cut Pattern across every Reel.

    Every video follows one clean, cohesive visual grammar inspired by crisp
    overhead/lifestyle creator reels: 8 bright full-bleed photography cuts with
    smooth alternating organic motion and zero UI boxes, paper borders, doodles,
    split frames, or 3D book popups — letting the centered kinetic word bursts
    carry attention cleanly over vibrant topic photography.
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
    # Exactly as many backgrounds as there are cuts. These were pinned at
    # eight while the cut count became adaptive, so a five-cut Reel still
    # built eight layers - and the three spare ones fell outside the cut
    # table, took their timing from a different formula, and blacked out the
    # second half of the film.
    n_cuts = max(1, int(num_cuts or 8))
    cuts = scene_broll_cuts(topic, slides, seed_key=seed_key, count=n_cuts)
    uris = [load_scene_data_uri(f) for f in cuts]
    clips = scene_broll_clips(topic, slides, seed_key=seed_key, count=n_cuts)

    # No padding to four. The composition's total length is the sum of the
    # real durations, so a padded fifth-of-a-film scene starts after the video
    # has already ended - and since the closing pill is timed from the last
    # scene, a three-scene Reel put its call to action at 12.60s in a film
    # that stops at 12.58s. The ask was rendered, correctly, into dead air.
    # Three scenes means three sections.
    trimmed = list(durs[:4]) or [3.5]

    return _build_full_bleed_cinema(
        topic=topic,
        pal=pal,
        sp=sp,
        uris=uris,
        durs=trimmed,
        clean_url=clean_url,
        clips=clips,
    )
