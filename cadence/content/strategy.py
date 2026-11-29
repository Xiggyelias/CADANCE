"""The strategy brain.

Picks what to post, in what format, with which hook, at what hour — then
learns from what happened and shifts the mix.

The learner is Thompson sampling over a Beta posterior per *arm*, where an arm
is (topic × format × hook_style × hour_bucket). Thompson sampling rather than
epsilon-greedy because it explores in proportion to genuine uncertainty, which
matters when each trial costs a day of posting and you will only ever have a
few hundred of them.

Two guards stop the classic failure modes:

  * **Format quota.** Left alone, a bandit that gets one lucky Reel collapses
    to posting only Reels by week two. The mix is clamped to roughly 55-70%
    Reels / 20-30% carousels / the rest stills and Stories, which is also what
    the 2026 reach data supports: Reels win cold reach, carousels win saves.

  * **Reward shaping toward revenue.** Optimising for likes grows an audience
    that never buys. The reward weights sends and saves (what Instagram
    actually ranks on, per Mosseri) and link-attributed sales above likes, so
    the system drifts toward content that sells rather than content that
    merely performs.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random
import re
from typing import Any
from zoneinfo import ZoneInfo

from ..db import ex, jdump, jload, log_event, now, q, q1
from . import atomizer, captions, hashtags, story
from .brand import HOOK_STYLES, Brand

FORMATS = ("reel", "carousel", "image", "story")

# Target share of output per format. The bandit reallocates inside these bands.
FORMAT_BANDS: dict[str, tuple[float, float]] = {
    "reel": (0.50, 0.70),
    "carousel": (0.18, 0.32),
    "image": (0.04, 0.15),
    "story": (0.02, 0.12),
}

# Candidate posting hours (local). Full 6 AM - 10 PM window supports both calm
# 1-3/day pacing and high-frequency 10-15/day Reels automation cleanly.
CANDIDATE_HOURS = tuple(range(6, 23))


def hour_bucket(hour: int) -> int:
    return max(0, min(5, hour // 4))


def bucket_hours(bucket: int) -> list[int]:
    lo = bucket * 4
    return [h for h in CANDIDATE_HOURS if lo <= h < lo + 4] or [lo + 2]


# ── reward ──────────────────────────────────────────────────────────────────
# Benchmarks a post is scored against. A post that hits all of these scores 1.0.
TARGETS = {
    "send_rate": 0.012,      # shares / reach — the strongest non-follower signal
    "save_rate": 0.025,      # saves / reach
    "like_rate": 0.070,      # likes / reach
    "follow_rate": 0.006,    # follows / reach
    "revenue_per_1k": 2.50,  # attributed $ per 1,000 reach
    "replay_rate": 0.250,    # (plays - reach) / reach — did the loop hold them
}

WEIGHTS = {
    "send_rate": 0.26,
    "save_rate": 0.20,
    "like_rate": 0.08,
    "follow_rate": 0.14,
    "revenue_per_1k": 0.24,
    "replay_rate": 0.08,
}


def reward_for_post(post_id: int) -> float | None:
    """Composite reward in [0,1], or None if there isn't enough data yet."""
    m = q1(
        "SELECT * FROM metrics WHERE post_id=? ORDER BY captured_at DESC LIMIT 1",
        (post_id,),
    )
    if not m:
        return None
    reach = max(1, int(m["reach"] or 0))
    if reach < 30:
        return None      # too little signal; wait for the next capture

    rev = q1(
        "SELECT COALESCE(SUM(value),0) v FROM conversions WHERE post_id=?", (post_id,)
    )
    revenue = float(rev["v"]) if rev else 0.0

    replays = m["replays"] if "replays" in m.keys() else 0
    ratios = {
        "send_rate": (m["shares"] or 0) / reach,
        "save_rate": (m["saves"] or 0) / reach,
        "like_rate": (m["likes"] or 0) / reach,
        "follow_rate": (m["follows"] or 0) / reach,
        "revenue_per_1k": revenue / (reach / 1000.0),
        "replay_rate": (replays or 0) / reach,
    }

    score = 0.0
    for key, weight in WEIGHTS.items():
        score += weight * min(1.0, ratios[key] / TARGETS[key])

    # Watch time is a top-three signal for Reels, so fold it in as a modifier.
    watch = float(m["watch_s"] or 0)
    if watch > 0:
        score = score * 0.85 + 0.15 * min(1.0, watch / 12.0)

    return max(0.0, min(1.0, score))


# ── arms ────────────────────────────────────────────────────────────────────
def ensure_arm(account_id: int, topic: str, fmt: str, hook: str, bucket: int) -> int:
    row = q1(
        """SELECT id FROM arms WHERE account_id=? AND topic=? AND format=?
             AND hook_style=? AND hour_bucket=?""",
        (account_id, topic, fmt, hook, bucket),
    )
    if row:
        return int(row["id"])
    return ex(
        """INSERT INTO arms(account_id,topic,format,hook_style,hour_bucket,updated_at)
           VALUES(?,?,?,?,?,?)""",
        (account_id, topic, fmt, hook, bucket, now()),
    )


def update_arm(arm_id: int, reward: float, revenue: float = 0.0) -> None:
    ex(
        """UPDATE arms
              SET alpha = alpha + ?, beta = beta + ?,
                  trials = trials + 1, reward_sum = reward_sum + ?,
                  revenue = revenue + ?, updated_at = ?
            WHERE id = ?""",
        (reward, 1.0 - reward, reward, revenue, now(), arm_id),
    )


def current_format_mix(account_id: int, lookback: int = 24) -> dict[str, float]:
    """The format shape of everything live or on its way.

    'planned' must be counted. A post sits in 'planned' from the moment it is
    queued until roughly two hours before its slot, so excluding it leaves the
    planner blind to its own queue — it reads the mix as empty, concludes every
    format is starved, and keeps planning against stale information.
    """
    rows = q(
        """SELECT format, COUNT(*) n FROM posts
            WHERE account_id=? AND status IN
                  ('planned','rendering','ready','awaiting_approval','approved',
                   'publishing','published')
            GROUP BY format""",
        (account_id,),
    )
    counts = {r["format"]: int(r["n"]) for r in rows}
    total = sum(counts.values()) or 1
    return {f: counts.get(f, 0) / total for f in FORMATS}


def _effective_format_bands(account_id: int) -> dict[str, tuple[float, float]]:
    """Prioritize Reels heavily when high-volume cadence (8+ posts/day) is set."""
    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    rate = float(acct["posts_per_day"] if acct else 1.5)
    if rate >= 8.0:
        return {
            "reel": (0.80, 0.96),
            "carousel": (0.04, 0.16),
            "image": (0.0, 0.06),
            "story": (0.0, 0.04),
        }
    return FORMAT_BANDS


def allowed_formats(account_id: int, *, has_video: bool = True) -> list[str]:
    """Formats that would not push the mix outside its band.

    Cold start matters here. With no posts yet every format is below its floor,
    so returning all of them lets the bandit pick freely — and because the
    posterior is uniform at that point, "freely" means at random, which
    produces feeds that are a third Stories in the first week. Instead, the
    formats furthest below their floor go first, which walks the mix toward the
    target shape and only then hands discretion back to the bandit.
    """
    mix = current_format_mix(account_id)
    bands = _effective_format_bands(account_id)

    under_cap: list[str] = []
    for fmt in FORMATS:
        if fmt == "reel" and not has_video:
            continue
        if mix.get(fmt, 0.0) < bands[fmt][1]:
            under_cap.append(fmt)
    if not under_cap:
        return ["carousel"]

    starved = [
        (bands[f][0] - mix.get(f, 0.0), f)
        for f in under_cap
        if mix.get(f, 0.0) < bands[f][0]
    ]
    if starved:
        starved.sort(reverse=True)
        # Top two, so the bandit keeps some say without derailing the shape.
        return [f for _deficit, f in starved[:2]]
    return under_cap


def sample_arm(
    account_id: int, topics: list[str], formats: list[str], bucket: int
) -> dict[str, Any]:
    """Thompson sampling: draw from each arm's posterior, take the best draw."""
    best: tuple[float, dict[str, Any]] | None = None
    for topic in topics:
        for fmt in formats:
            for hook in HOOK_STYLES:
                arm_id = ensure_arm(account_id, topic, fmt, hook, bucket)
                row = q1("SELECT * FROM arms WHERE id=?", (arm_id,))
                if not row:
                    continue
                draw = random.betavariate(max(0.05, row["alpha"]), max(0.05, row["beta"]))
                if best is None or draw > best[0]:
                    best = (draw, dict(row))
    if best is None:
        arm_id = ensure_arm(account_id, topics[0], formats[0], "plain", bucket)
        return dict(q1("SELECT * FROM arms WHERE id=?", (arm_id,)))  # type: ignore[arg-type]
    return best[1]


def learn(account_id: int) -> int:
    """Fold every scoreable published post into its arm's posterior."""
    rows = q(
        """SELECT p.id, p.arm_id, p.audio_json FROM posts p
            WHERE p.account_id=? AND p.status='published' AND p.arm_id IS NOT NULL
              AND p.published_at > 0 AND p.published_at < ?
            ORDER BY p.published_at DESC LIMIT 60""",
        (account_id, now() - 20 * 3600),   # let a post mature ~20h first
    )
    updated = 0
    for row in rows:
        marker = q1(
            "SELECT 1 FROM actions WHERE account_id=? AND kind='learned' AND detail=?",
            (account_id, str(row["id"])),
        )
        if marker:
            continue
        reward = reward_for_post(int(row["id"]))
        if reward is None:
            continue
        rev = q1(
            "SELECT COALESCE(SUM(value),0) v FROM conversions WHERE post_id=?",
            (row["id"],),
        )
        update_arm(int(row["arm_id"]), reward, float(rev["v"]) if rev else 0.0)

        # Audio is a real lever on reach, so give it its own memory rather than
        # burying it in the arm — the same hook can live or die on the sound.
        choice = jload(row["audio_json"], {}) or {}
        if choice.get("source") == "ig_audio" and choice.get("audio_id"):
            from . import audio as audio_mod

            audio_mod.record_track_reward(account_id, choice["audio_id"], reward)
        ex(
            "INSERT INTO actions(account_id,kind,ok,detail,ts) VALUES(?,'learned',1,?,?)",
            (account_id, str(row["id"]), now()),
        )
        updated += 1

    if updated:
        log_event(f"learner folded in {updated} post(s)", scope="strategy",
                  account_id=account_id)
    return updated


def leaderboard(account_id: int, limit: int = 12) -> list[dict[str, Any]]:
    rows = q(
        """SELECT *, (alpha / (alpha + beta)) AS est
             FROM arms WHERE account_id=? AND trials > 0
            ORDER BY est DESC, trials DESC LIMIT ?""",
        (account_id, limit),
    )
    return [dict(r) for r in rows]


# ── scheduling ──────────────────────────────────────────────────────────────
def next_slots(account_id: int, days: int = 3, per_day: float = 1.5) -> list[int]:
    """Timestamps for the next unscheduled slots, in the account's timezone."""
    acct = q1("SELECT timezone FROM accounts WHERE id=?", (account_id,))
    tzname = (acct["timezone"] if acct else "UTC") or "UTC"
    try:
        tz = ZoneInfo(tzname)
    except Exception:
        tz = ZoneInfo("UTC")

    taken = {
        int(r["scheduled_at"])
        for r in q(
            """SELECT scheduled_at FROM posts
                WHERE account_id=? AND status NOT IN ('published','failed','skipped')""",
            (account_id,),
        )
    }

    local_now = dt.datetime.now(tz)
    slots: list[int] = []
    whole, frac = int(per_day), per_day - int(per_day)

    for day in range(days):
        date = (local_now + dt.timedelta(days=day)).date()
        count = whole + (1 if random.random() < frac else 0)
        if count <= 0:
            continue

        if count > 8:
            # High-volume Reels mode (e.g. 10-15/day): evenly partition 06:00 -> 21:00 (15h)
            # in account timezone with natural jitter, always keeping >= 48 min spacing.
            day_start = dt.datetime(date.year, date.month, date.day, 6, 0, tzinfo=tz).timestamp()
            span_s = 15.0 * 3600
            step_s = span_s / count
            min_gap_s = max(48 * 60, int(step_s * 0.72))
            jitter_max = min(240, max(90, int(step_s * 0.08)))
            cand_timestamps = [
                int(day_start + (idx + 0.5) * step_s + random.randint(-jitter_max, jitter_max))
                for idx in range(count)
            ]
        else:
            min_gap_s = 3 * 3600 if per_day <= 5 else max(50 * 60, int(14 * 3600 / max(1, count)))
            hours = random.sample(CANDIDATE_HOURS, min(count, len(CANDIDATE_HOURS)))
            cand_timestamps = [
                int(dt.datetime(
                    date.year, date.month, date.day, hour,
                    random.choice((3, 11, 17, 24, 38, 42, 51)), tzinfo=tz,
                ).timestamp())
                for hour in sorted(hours)
            ]

        for ts in sorted(cand_timestamps):
            if ts <= int(local_now.timestamp()) + 600:
                continue
            if any(abs(ts - t) < min_gap_s for t in taken):
                continue
            taken.add(ts)
            slots.append(ts)

    return sorted(slots)


def active_topics(account_id: int) -> list[str]:
    """Topics with enough unused material to build a post from.

    'general' is excluded whenever a real topic exists. It behaves as a
    wildcard in atom selection, so leaving it in means the learner accumulates
    trials against a bucket that could have been anything — which teaches it
    nothing and starves the real topics of exploration.
    """
    rows = q(
        """SELECT topic, COUNT(*) n FROM atoms
            WHERE account_id=? AND used_count = 0 AND topic != 'sensitive'
            GROUP BY topic HAVING n >= 3""",
        (account_id,),
    )
    topics = [r["topic"] for r in rows if r["topic"] != "sensitive"]
    real = [t for t in topics if t != "general"]
    return real or topics or ["general"]


# ── post construction ───────────────────────────────────────────────────────
SLIDE_PLANS: dict[str, list[str]] = {
    # format -> which atom kinds to fill the body with, in order.
    # Reels blend tension (mistake/myth) with practical shifts so craft_reel_story
    # builds a real narrative arc instead of disconnected FAQ trivia.
    "reel": ["mistake", "myth", "tip", "tip"],
    "carousel": ["tip", "tip", "tip", "mistake"],
    "image": ["tip", "tip"],
    "story": ["tip"],
}


def _story_fingerprint(slides: list[dict[str, Any]], title: str = "") -> str:
    """Stable SHA-256 fingerprint across spoken voiceover beats + headline copy."""
    parts = [re.sub(r"\W+", " ", title.lower()).strip()]
    for s in slides[:4]:
        txt = (s.get("voiceover") or s.get("text") or "").strip().lower()
        txt = re.sub(r"\[pause\]|\W+", " ", txt).strip()
        if txt:
            parts.append(txt)
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _seen_fingerprints(account_id: int) -> tuple[set[str], set[str], set[int]]:
    """Return (story_fps, normalized_titles, recent_article_ids) already used."""
    fps: set[str] = set()
    titles: set[str] = set()
    recent_arts: set[int] = set()
    rows = q(
        """SELECT title, article_id, slides_json, story_fp
             FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')
            ORDER BY id DESC LIMIT 120""",
        (account_id,),
    )
    for idx, r in enumerate(rows):
        t_norm = re.sub(r"\W+", " ", str(r["title"] or "").lower()).strip()
        if t_norm:
            titles.add(t_norm)
        if r["story_fp"]:
            fps.add(str(r["story_fp"]))
        elif r["slides_json"]:
            sl = jload(r["slides_json"], [])
            if isinstance(sl, list):
                fps.add(_story_fingerprint(sl, str(r["title"] or "")))
        if idx < 24 and r["article_id"]:
            recent_arts.add(int(r["article_id"]))
    return fps, titles, recent_arts


def build_post(account_id: int, brand: Brand, arm: dict[str, Any],
               scheduled_at: int) -> int | None:
    """Assemble one post: atoms → slides → caption → a row in `posts`.

    Enforces uniqueness against recent queued and published posts (`story_fp`,
    headline text, and recent article rotation) so generating 10-15 Reels/day
    never repeats the same script or hook.

    Media is NOT rendered here. Rendering happens close to publish time.
    """
    topic = arm["topic"]
    fmt = arm["format"]
    hook_style = arm["hook_style"]

    seen_fps, seen_titles, recent_arts = _seen_fingerprints(account_id)
    used_ids: set[int] = set()
    excl_hooks: set[int] = set()
    chosen_data: dict[str, Any] | None = None

    for attempt in range(5):
        hook_atoms = atomizer.pick_atoms(
            account_id, kind="hook", topic=topic, count=1,
            exclude=excl_hooks, exclude_articles=recent_arts,
        )
        if not hook_atoms:
            hook_atoms = atomizer.pick_atoms(
                account_id, topic=topic, count=1,
                exclude=excl_hooks, exclude_articles=recent_arts,
            )
        if not hook_atoms:
            hook_atoms = atomizer.pick_atoms(account_id, topic=topic, count=1, exclude=excl_hooks)
        if not hook_atoms:
            break

        hook_atom = hook_atoms[0]
        excl_hooks.add(int(hook_atom["id"]))
        attempt_ids = {int(hook_atom["id"])}
        source_article = hook_atom.get("article_id")
        actual_topic = hook_atom.get("topic") or topic

        body_atoms: list[dict[str, Any]] = []
        for kind in SLIDE_PLANS.get(fmt, []):
            picked = atomizer.pick_atoms(
                account_id, kind=kind, count=1, exclude=attempt_ids,
                article_id=source_article, exclude_kinds={"hook"},
            )
            if picked:
                body_atoms.append(picked[0])
                attempt_ids.add(int(picked[0]["id"]))

        if fmt in ("carousel", "reel") and len(body_atoms) < 3:
            extra = atomizer.pick_atoms(
                account_id, count=3 - len(body_atoms), exclude=attempt_ids,
                article_id=source_article, exclude_kinds={"hook"},
            )
            body_atoms.extend(extra)
            attempt_ids.update(int(a["id"]) for a in extra)

        if fmt in ("carousel", "reel") and len(body_atoms) < 2:
            extra = atomizer.pick_atoms(
                account_id, topic=actual_topic, count=3 - len(body_atoms),
                exclude=attempt_ids, exclude_kinds={"hook"},
            )
            body_atoms.extend(extra)
            attempt_ids.update(int(a["id"]) for a in extra)

        product = brand.product_for_topic(actual_topic)
        keyword = _keyword_for(account_id, brand, actual_topic, product)

        if fmt == "reel":
            art = q1("SELECT title, excerpt FROM articles WHERE id=?", (source_article,)) if source_article else None
            slides = story.craft_reel_story(
                topic=actual_topic,
                article_title=art["title"] if art else hook_atom["text"],
                article_excerpt=art["excerpt"] if art else "",
                atoms=[hook_atom, *body_atoms],
                product=product,
                keyword=keyword,
                seed_idx=len(seen_fps) + attempt,
            )
        else:
            slides = [{
                "type": "cover",
                "text": hook_atom["text"],
                "kicker": actual_topic.replace("_", " "),
                "support": _clip(hook_atom.get("support", ""), 160),
            }]
            for i, atom in enumerate(body_atoms, start=1):
                slides.append({
                    "type": "quote" if atom["kind"] == "quote" else "body",
                    "text": atom["text"],
                    "support": atom.get("support", "")[:170],
                    "index": i if atom["kind"] not in ("quote", "faq") else 0,
                    "label": {"myth": "myth", "mistake": "common mistake",
                              "stat": "by the numbers", "faq": "asked a lot"}.get(atom["kind"], ""),
                })
            if fmt == "carousel":
                slides.append({
                    "type": "cta",
                    "text": "Want the full routine?" if actual_topic == "skincare" else "Want the full breakdown?",
                    "keyword": keyword,
                    "product": product,
                })

        if fmt in ("image", "story"):
            slides = slides[:1]

        cand_title = (slides[0]["text"] if fmt == "reel" and slides else hook_atom["text"])[:180]
        fp = _story_fingerprint(slides, cand_title)
        t_norm = re.sub(r"\W+", " ", cand_title.lower()).strip()

        if fp not in seen_fps and (not t_norm or t_norm not in seen_titles):
            used_ids = attempt_ids
            chosen_data = {
                "topic": actual_topic,
                "hook_atom": hook_atom,
                "body_atoms": body_atoms,
                "slides": slides,
                "product": product,
                "keyword": keyword,
                "title": cand_title,
                "fp": fp,
            }
            break
        if source_article:
            recent_arts.add(int(source_article))

    if chosen_data is None:
        log_event(
            f"skipped duplicate {fmt} candidate for topic {topic} (no fresh unique story left)",
            level="warn", scope="strategy", account_id=account_id,
        )
        return None

    topic = chosen_data["topic"]
    hook_atom = chosen_data["hook_atom"]
    body_atoms = chosen_data["body_atoms"]
    slides = chosen_data["slides"]
    product = chosen_data["product"]
    keyword = chosen_data["keyword"]
    post_title = chosen_data["title"]
    fp = chosen_data["fp"]

    if fmt == "reel":
        points = [s["text"] for s in slides[1:-1] if s.get("text")]
        caption_headline = slides[0]["text"] if slides else hook_atom["text"]
    else:
        points = [
            (a.get("support") or a["text"]) if a["kind"] == "faq" else a["text"]
            for a in body_atoms
        ]
        caption_headline = hook_atom["text"]
    copy = captions.compose(
        brand=brand,
        topic=topic,
        hook_style=hook_style,
        headline=caption_headline,
        points=points,
        cta_keyword=keyword,
        product=product,
        avoid_tags=hashtags.recent_tags(account_id),
        seed=random.randint(0, 10**6),
    )

    is_trial = should_trial(account_id, arm, fmt)

    post_id = ex(
        """INSERT INTO posts(account_id,arm_id,article_id,format,topic,hook_style,
               title,caption,hashtags_json,slides_json,media_json,atom_ids_json,
               cta_keyword,status,scheduled_at,created_at,is_trial,story_fp)
           VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,'planned',?,?,?,?)""",
        (
            account_id, arm["id"], hook_atom.get("article_id"), fmt, topic, hook_style,
            post_title, copy["caption"], jdump(copy["hashtags"]),
            jdump(slides), jdump(sorted(used_ids)), keyword,
            scheduled_at, now(), 1 if is_trial else 0, fp,
        ),
    )

    atomizer.mark_used(sorted(used_ids))
    log_event(
        f"planned {fmt} on {topic}: “{post_title[:50]}”",
        scope="strategy", post_id=post_id, account_id=account_id,
    )
    return post_id


def _clip(text: str, limit: int) -> str:
    """Trim to a sentence if one fits, otherwise a whole word.

    A hard character cut left covers reading "…without resorting to endless
    cycles of strict dieting," — stopping on a comma, mid-thought.
    """
    text = (text or "").strip()
    if len(text) <= limit:
        return text

    window = text[:limit]
    end = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if end >= limit * 0.5:
        return window[: end + 1].strip()
    return window.rsplit(" ", 1)[0].rstrip(" ,;:—–-") + "…"


def should_trial(account_id: int, arm: dict[str, Any], fmt: str) -> bool:
    """Should this go out as a Trial Reel — non-followers only?

    Trial Reels are the single most useful thing Instagram has given growth
    tooling. A trial is shown *only* to people who don't follow you, so it is
    a clean read on whether content works cold, without spending your existing
    audience's attention on an experiment. If it performs, Instagram can
    graduate it to the main feed by itself.

    So they are spent where uncertainty is highest: an arm with no trials yet
    gets tested cold at double the configured rate. A well-understood arm
    mostly goes straight to the feed, because there is nothing left to learn.
    """
    if fmt != "reel":
        return False     # Trial is a Reels-only feature

    acct = q1("SELECT trial_rate FROM accounts WHERE id=?", (account_id,))
    rate = float(acct["trial_rate"]) if acct else 0.0
    if rate <= 0:
        return False

    untested = int(arm.get("trials") or 0) == 0
    return random.random() < min(1.0, rate * 2 if untested else rate)


def _keyword_for(account_id: int, brand: Brand, topic: str,
                 product: dict[str, Any] | None) -> str:
    """Pick the comment-to-DM trigger word for this post.

    It must be a keyword that has a live rule behind it. A CTA promising a DM
    that never arrives is worse than no CTA: it burns the one bit of trust that
    makes the funnel work, and trains the audience to ignore every future ask.
    So this only ever returns a keyword `dm.py` will actually answer.
    """
    if not product:
        return ""

    # Only promise a keyword DM when a guide genuinely covers this topic.
    # Falling back to "any product we sell" put `comment "RESET"` — the
    # skincare guide — under fitness, nutrition and wellbeing reels. The
    # viewer asks for one thing and is sent another, which costs more trust
    # than the extra CTA is worth. With no match, the caption points at the
    # bio link, where every guide is listed and the reader chooses.
    matched = brand.matching_product(topic)
    if not matched:
        return ""

    label = matched.get("label") or ""
    row = q1(
        """SELECT r.keyword FROM dm_rules r
             LEFT JOIN links l ON l.id = r.link_id
            WHERE r.account_id=? AND r.active=1 AND l.product=?
            LIMIT 1""",
        (account_id, label),
    )
    return str(row["keyword"])[:14] if row else ""


# ── recycling winners ───────────────────────────────────────────────────────
RECYCLE_MIN_AGE_DAYS = 30        # long enough that the audience has turned over
RECYCLE_MAX_AGE_DAYS = 180
RECYCLE_MIN_REWARD = 0.62        # only genuinely good posts come back
RECYCLE_COOLDOWN_DAYS = 45       # never recycle the same idea twice in a window


def recycle_candidates(account_id: int, limit: int = 5) -> list[dict[str, Any]]:
    """Published posts worth running again.

    The case for this: only a fraction of your followers saw any given post,
    the account has grown since, and Instagram does not penalise a reworked
    repost. A proven idea re-cut into a different format is the highest
    expected-value content you can make, because the idea itself is already
    de-risked. Most accounts never do it and keep gambling on new ideas.
    """
    rows = q(
        """SELECT p.*, m.reach, m.saves, m.shares
             FROM posts p
             JOIN metrics m ON m.id = (
                   SELECT id FROM metrics WHERE post_id = p.id
                    ORDER BY captured_at DESC LIMIT 1)
            WHERE p.account_id = ?
              AND p.status = 'published'
              AND p.published_at BETWEEN ? AND ?
              AND p.recycled_from IS NULL
              AND m.reach > 100
              AND NOT EXISTS (
                    SELECT 1 FROM posts r
                     WHERE r.recycled_from = p.id AND r.created_at > ?)
            ORDER BY p.published_at ASC
            LIMIT 40""",
        (
            account_id,
            now() - RECYCLE_MAX_AGE_DAYS * 86400,
            now() - RECYCLE_MIN_AGE_DAYS * 86400,
            now() - RECYCLE_COOLDOWN_DAYS * 86400,
        ),
    )

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        reward = reward_for_post(int(row["id"]))
        if reward is None or reward < RECYCLE_MIN_REWARD:
            continue
        scored.append((reward, dict(row)))

    scored.sort(key=lambda s: -s[0])
    return [{**post, "_reward": reward} for reward, post in scored[:limit]]


def recycle_post(account_id: int, brand: Brand, original: dict[str, Any],
                 scheduled_at: int) -> int | None:
    """Re-cut a winner into a different shape.

    Deliberately not a repost. The format flips (a Reel that worked becomes a
    carousel and vice versa) and the hook style changes, so returning followers
    see a genuinely different piece and new followers see the idea for the
    first time. The underlying atoms are reused — that is the point.
    """
    atom_ids = jload(original["atom_ids_json"], [])
    if not atom_ids:
        return None

    atoms = [dict(r) for r in q(
        "SELECT * FROM atoms WHERE id IN (%s)" % ",".join("?" * len(atom_ids)),
        atom_ids,
    )]
    if len(atoms) < 2:
        return None

    flip = {"reel": "carousel", "carousel": "reel", "image": "reel", "story": "reel"}
    new_fmt = flip.get(original["format"], "reel")

    old_hook = original["hook_style"]
    alternatives = [h for h in HOOK_STYLES if h != old_hook]
    new_hook = random.choice(alternatives)

    topic = original["topic"]
    bucket = hour_bucket(dt.datetime.fromtimestamp(scheduled_at).hour)
    arm_id = ensure_arm(account_id, topic, new_fmt, new_hook, bucket)

    hook_atom = next((a for a in atoms if a["kind"] == "hook"), atoms[0])
    body = [a for a in atoms if a["id"] != hook_atom["id"]][:4]

    product = brand.product_for_topic(topic)
    keyword = _keyword_for(account_id, brand, topic, product)

    slides: list[dict[str, Any]] = [{
        "type": "cover",
        "text": hook_atom["text"],
        "kicker": topic.replace("_", " "),
        "support": hook_atom.get("support", "")[:160],
    }]
    for i, atom in enumerate(body, start=1):
        slides.append({
            "type": "quote" if atom["kind"] == "quote" else "body",
            "text": atom["text"],
            "support": atom.get("support", "")[:170],
            "index": i if atom["kind"] not in ("quote", "faq") else 0,
            "label": {"myth": "myth", "mistake": "common mistake",
                      "stat": "by the numbers", "faq": "asked a lot"}.get(atom["kind"], ""),
        })
    if new_fmt in ("carousel", "reel"):
        slides.append({"type": "cta", "text": "Want the full breakdown?",
                       "keyword": keyword, "product": product})

    points = [(a.get("support") or a["text"]) if a["kind"] == "faq" else a["text"]
              for a in body]
    copy = captions.compose(
        brand=brand, topic=topic, hook_style=new_hook,
        headline=hook_atom["text"], points=points,
        cta_keyword=keyword, product=product,
        avoid_tags=hashtags.recent_tags(account_id),
        seed=random.randint(0, 10**6),
    )

    post_id = ex(
        """INSERT INTO posts(account_id,arm_id,article_id,format,topic,hook_style,
               title,caption,hashtags_json,slides_json,media_json,atom_ids_json,
               cta_keyword,status,scheduled_at,created_at,recycled_from)
           VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,'planned',?,?,?)""",
        (account_id, arm_id, original.get("article_id"), new_fmt, topic, new_hook,
         hook_atom["text"][:180], copy["caption"], jdump(copy["hashtags"]),
         jdump(slides), jdump(atom_ids), keyword, scheduled_at, now(),
         int(original["id"])),
    )

    log_event(
        f"recycled post {original['id']} ({original['format']}/{old_hook}) "
        f"→ {new_fmt}/{new_hook}",
        scope="strategy", account_id=account_id, post_id=post_id,
    )
    return post_id


def recycle_winners(account_id: int, brand: Brand, limit: int = 2) -> int:
    """Queue re-cuts of the best old posts, if the calendar has room."""
    candidates = recycle_candidates(account_id, limit=limit)
    if not candidates:
        return 0

    slots = next_slots(account_id, days=4, per_day=1.0)
    created = 0
    for original, slot in zip(candidates, slots):
        if recycle_post(account_id, brand, original, slot):
            created += 1
    return created


def plan_ahead(account_id: int, brand: Brand, days: int = 3,
               per_day: float | None = None) -> int:
    """Top the queue up to `days` of scheduled posts."""
    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    rate = per_day if per_day is not None else float(acct["posts_per_day"] if acct else 1.5)

    pending = q1(
        """SELECT COUNT(*) n FROM posts
            WHERE account_id=? AND status NOT IN ('published','failed','skipped')
              AND scheduled_at > ?""",
        (account_id, now()),
    )
    already = int(pending["n"]) if pending else 0
    target = max(1, int(days * rate))
    if already >= target:
        return 0

    topics = active_topics(account_id)
    created = 0
    for slot in next_slots(account_id, days=days, per_day=rate):
        if already + created >= target:
            break
        bucket = hour_bucket(
            dt.datetime.fromtimestamp(slot).hour
        )
        fmts = allowed_formats(account_id)
        arm = sample_arm(account_id, topics, fmts, bucket)
        if build_post(account_id, brand, arm, slot):
            created += 1

    return created


def generate_reels(
    account_id: int,
    brand: Brand,
    count: int = 15,
    *,
    days: int = 1,
) -> dict[str, Any]:
    """Queue up to `count` unique Reels without repeating scripts or hooks."""
    return generate_batch(account_id, brand, count=count, days=days, mode="reel")


def generate_batch(
    account_id: int,
    brand: Brand,
    count: int = 15,
    *,
    days: int = 1,
    mode: str = "reel",
) -> dict[str, Any]:
    """Queue up to `count` unique posts (`reel`, `carousel`, or `mixed`) with zero dupes."""
    target = max(1, int(count))
    span_days = max(1, int(days))
    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    acct_rate = float(acct["posts_per_day"] if acct else 1.5)
    slot_rate = max(float(target) / span_days, acct_rate, 4.0)
    topics = active_topics(account_id) or ["nutrition"]
    slots = next_slots(account_id, days=max(span_days + 5, 10), per_day=slot_rate)

    post_ids: list[int] = []
    formats_created: dict[str, int] = {}
    attempts = 0
    for idx, slot in enumerate(slots):
        if len(post_ids) >= target or attempts >= target * 3:
            break
        attempts += 1
        bucket = hour_bucket(dt.datetime.fromtimestamp(slot).hour)
        if mode == "carousel":
            fmts = ["carousel"]
        elif mode == "mixed":
            fmts = ["carousel"] if (idx % 4 == 1) else ["reel"]
        else:
            fmts = ["reel"]
        arm = sample_arm(account_id, topics, fmts, bucket)
        pid = build_post(account_id, brand, arm, slot)
        if pid:
            post_ids.append(pid)
            f_used = arm["format"]
            formats_created[f_used] = formats_created.get(f_used, 0) + 1

    return {
        "requested": target,
        "created": len(post_ids),
        "skipped_dupes": max(0, attempts - len(post_ids)),
        "formats": formats_created,
        "post_ids": post_ids,
    }
