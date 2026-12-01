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
import sqlite3
import re
from typing import Any
from zoneinfo import ZoneInfo

from ..db import ex, jdump, jload, log_event, now, q, q1
from ..instagram import ratelimit
from . import atomizer, captions, hashtags, story
from . import hooks as psych_hooks
from . import virality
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
# 1-3/day pacing and high-frequency 10-15/day Reels automation cleanly, while
# enforcing an overnight 23:00-05:59 anti-spam blackout.
CANDIDATE_HOURS = tuple(range(6, 23))

# Circadian human attention prior by local hour (0..23). Peaks sit on morning
# commute (07-08), lunch break (12-13), and evening scroll (18-20).
ATTENTION_PRIOR: tuple[float, ...] = (
    0.12, 0.09, 0.08, 0.08, 0.11, 0.19,
    0.58, 0.76, 0.84, 0.66, 0.59, 0.77,
    0.91, 0.85, 0.61, 0.56, 0.68, 0.86,
    0.95, 0.97, 0.92, 0.79, 0.54, 0.25,
)

_WINDOW_NAMES: dict[int, str] = {
    0: "Overnight Blackout",
    1: "Early Morning Scroll",
    2: "Morning Commute & Midday",
    3: "Lunch & Early Afternoon",
    4: "Evening Ramp & Prime",
    5: "Prime Night Wind-Down",
}

# Natural non-robotic minute offsets avoiding :00/:15/:30/:45 round-clock spikes.
_ORGANIC_MINUTES: tuple[int, ...] = (6, 13, 21, 28, 36, 43, 51, 56)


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
    """Prioritize Reels heavily for cold non-follower discovery & follower growth."""
    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    rate = float(acct["posts_per_day"] if acct else 1.5)
    m = q1(
        "SELECT followers FROM account_metrics WHERE account_id=? ORDER BY captured_at DESC LIMIT 1",
        (account_id,),
    )
    followers = int(m["followers"] or 0) if m else 0
    if rate >= 8.0:
        return {
            "reel": (0.80, 0.94),
            "carousel": (0.04, 0.14),
            "story": (0.04, 0.10),
            "image": (0.0, 0.04),
        }
    if followers < 10000 or rate >= 3.5:
        return {
            "reel": (0.62, 0.82),
            "carousel": (0.12, 0.24),
            "story": (0.06, 0.14),
            "image": (0.0, 0.05),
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
        (bands[f][0] - mix.get(f, 0.0), 1 if f == "reel" else 0, f)
        for f in under_cap
        if mix.get(f, 0.0) < bands[f][0]
    ]
    if starved:
        starved.sort(reverse=True)
        # Prioritize Reels first during cold growth; only mix a single alternate when deficit ties.
        return [f for _deficit, _prio, f in starved[:2]]
    return under_cap


def sample_arm(
    account_id: int, topics: list[str], formats: list[str], bucket: int
) -> dict[str, Any]:
    """Thompson sampling: draw from each arm's posterior, take the best draw."""
    best: tuple[float, dict[str, Any]] | None = None
    # Subtle cold-start lift (+0.08) for Reels when posterior uncertainty is still uniform
    for topic in topics:
        for fmt in formats:
            for hook in HOOK_STYLES:
                arm_id = ensure_arm(account_id, topic, fmt, hook, bucket)
                row = q1("SELECT * FROM arms WHERE id=?", (arm_id,))
                if not row:
                    continue
                boost = 0.08 if (fmt == "reel" and int(row["trials"] or 0) < 3) else 0.0
                draw = random.betavariate(max(0.05, row["alpha"]), max(0.05, row["beta"])) + boost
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


# ── scheduling & timing brain ───────────────────────────────────────────────
def _account_tz(account_id: int) -> ZoneInfo:
    acct = q1("SELECT timezone FROM accounts WHERE id=?", (account_id,))
    tzname = (acct["timezone"] if acct else "UTC") or "UTC"
    try:
        return ZoneInfo(tzname)
    except Exception:
        return ZoneInfo("UTC")


def hour_attention_scores(account_id: int) -> list[dict[str, Any]]:
    """24-hour attention curve blending circadian prior with Thompson posteriors."""
    rows = q(
        """SELECT hour_bucket,
                  COALESCE(SUM(alpha), 0) AS a,
                  COALESCE(SUM(beta), 0) AS b,
                  COALESCE(SUM(trials), 0) AS t
             FROM arms WHERE account_id=? GROUP BY hour_bucket""",
        (account_id,),
    )
    buckets = {int(r["hour_bucket"]): dict(r) for r in rows}

    curve: list[dict[str, Any]] = []
    for h in range(24):
        prior = ATTENTION_PRIOR[h]
        allowed = h in CANDIDATE_HOURS
        b = hour_bucket(h)
        st = buckets.get(b)
        trials = int(st["t"] or 0) if st else 0
        if st and trials > 0:
            mean = float(st["a"]) / max(0.01, float(st["a"]) + float(st["b"]))
            learned = max(0.18, min(0.99, mean * 1.15))
            weight = min(0.65, trials / (trials + 16.0))
        else:
            learned = prior
            weight = 0.0

        score = (prior * (1.0 - weight) + learned * weight) if allowed else min(prior, 0.25)
        score = max(0.05, min(0.99, score))
        tier = (
            "blackout"
            if not allowed
            else "peak"
            if score >= 0.84
            else "good"
            if score >= 0.65
            else "offpeak"
        )
        curve.append(
            {
                "hour": h,
                "label": f"{h:02d}:00",
                "bucket": b,
                "window": _WINDOW_NAMES.get(b, ""),
                "score": round(score, 3),
                "pct": int(round(score * 100)),
                "prior": round(prior, 3),
                "learned": round(learned, 3),
                "trials": trials,
                "allowed": allowed,
                "tier": tier,
            }
        )
    return curve


def best_posting_windows(account_id: int, limit: int = 3) -> list[dict[str, Any]]:
    """Top non-overlapping peak attention windows in the account's local timezone."""
    curve = [h for h in hour_attention_scores(account_id) if h["allowed"]]
    ranked = sorted(curve, key=lambda h: h["score"], reverse=True)
    picked: list[dict[str, Any]] = []
    for item in ranked:
        if any(abs(item["hour"] - p["hour"]) < 3 for p in picked):
            continue
        picked.append(item)
        if len(picked) >= limit:
            break
    return sorted(picked, key=lambda h: h["hour"])


def _fits_anti_spam_slot(
    ts: int,
    taken: set[int],
    min_gap_s: int,
    burst_cap: int,
    burst_win_s: int,
) -> bool:
    """Enforce minimum post spacing and rolling short-window burst cap."""
    if any(abs(ts - t) < min_gap_s for t in taken):
        return False
    near = sorted([t for t in taken if abs(t - ts) <= burst_win_s] + [ts])
    if len(near) <= burst_cap:
        return True
    return not any(
        near[i + burst_cap] - near[i] < burst_win_s
        for i in range(len(near) - burst_cap)
    )


def _find_slot_in_hour(
    date: dt.date,
    hour: int,
    tz: ZoneInfo,
    taken: set[int],
    earliest_ts: int,
    min_gap_s: int,
    burst_cap: int,
    burst_win_s: int,
) -> int | None:
    mins = list(_ORGANIC_MINUTES)
    random.shuffle(mins)
    for m in mins:
        sec = random.randint(4, 49)
        ts = int(dt.datetime(date.year, date.month, date.day, hour, m, sec, tzinfo=tz).timestamp())
        if ts <= earliest_ts:
            continue
        if _fits_anti_spam_slot(ts, taken, min_gap_s, burst_cap, burst_win_s):
            return ts
    return None


def next_slots(
    account_id: int,
    days: int = 3,
    per_day: float = 1.5,
    *,
    ignore_post_ids: set[int] | None = None,
) -> list[int]:
    """Attention-weighted, anti-spam guarded posting timestamps in account timezone."""
    tz = _account_tz(account_id)
    rows = q(
        """SELECT id, scheduled_at FROM posts
            WHERE account_id=? AND status NOT IN ('published','failed','skipped')""",
        (account_id,),
    )
    skip_ids = ignore_post_ids or set()
    taken = {int(r["scheduled_at"]) for r in rows if int(r["id"]) not in skip_ids}

    cooldown_until, _ = ratelimit.active_cooldown(account_id, "publish")
    local_now = dt.datetime.now(tz)
    # Wait at least 60 minutes after generation before publishing so freshly generated
    # posts sit in the studio queue and ride the Timing Brain instead of uploading at once.
    earliest_ts = max(int(local_now.timestamp()) + 3600, cooldown_until + 600)

    curve = {h["hour"]: h["score"] for h in hour_attention_scores(account_id)}
    burst_max, burst_win_s = ratelimit.BURST_LIMITS.get("publish", (4, 3 * 3600))
    # Leave a 1-post cushion under burst_max unless high-frequency pacing needs the full ceiling.
    safe_burst = max(2, burst_max - 1) if per_day <= 12.0 else burst_max

    if per_day <= 4.0:
        min_gap_s = max(ratelimit.MIN_GAP["publish"], 3 * 3600)
    elif per_day <= 8.0:
        min_gap_s = max(ratelimit.MIN_GAP["publish"], 90 * 60)
    else:
        min_gap_s = max(ratelimit.MIN_GAP["publish"], 46 * 60)

    slots: list[int] = []
    whole, frac = int(per_day), per_day - int(per_day)

    for day in range(days):
        date = (local_now + dt.timedelta(days=day)).date()
        count = whole + (1 if random.random() < frac else 0)
        if count <= 0:
            continue

        ranked_hours = sorted(
            CANDIDATE_HOURS,
            key=lambda h: curve.get(h, 0.5) * random.uniform(0.90, 1.10),
            reverse=True,
        )
        day_slots: list[int] = []
        for hour in ranked_hours:
            if len(day_slots) >= count:
                break
            ts = _find_slot_in_hour(
                date, hour, tz, taken, earliest_ts, min_gap_s, safe_burst, burst_win_s
            )
            if ts is not None:
                taken.add(ts)
                day_slots.append(ts)

        # If safe_burst cushion left slots short at extreme frequency, retry up to burst_max.
        if len(day_slots) < count and safe_burst < burst_max:
            for hour in ranked_hours:
                if len(day_slots) >= count:
                    break
                ts = _find_slot_in_hour(
                    date, hour, tz, taken, earliest_ts, min_gap_s, burst_max, burst_win_s
                )
                if ts is not None:
                    taken.add(ts)
                    day_slots.append(ts)

        slots.extend(sorted(day_slots))

    return sorted(slots)


def rebalance_schedule(account_id: int) -> dict[str, Any]:
    """Realign upcoming queued posts onto peak attention windows and safe spacing."""
    cutoff = now() + 2700  # keep posts starting within 45 minutes locked
    rows = q(
        """SELECT id, scheduled_at FROM posts
            WHERE account_id=?
              AND status IN ('planned','ready','awaiting_approval','approved')
              AND scheduled_at > ?
            ORDER BY scheduled_at ASC, id ASC""",
        (account_id, cutoff),
    )
    if not rows:
        return {"rebalanced": 0, "windows": best_posting_windows(account_id)}

    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    per_day = float(acct["posts_per_day"] if acct else 1.5)
    target = len(rows)
    days = max(3, int(target / max(1.0, per_day)) + 4)
    ignore_ids = {int(r["id"]) for r in rows}
    slots = next_slots(
        account_id, days=days, per_day=max(per_day, 2.0), ignore_post_ids=ignore_ids
    )
    if len(slots) < target:
        slots = next_slots(
            account_id, days=days + 10, per_day=max(per_day, 4.0), ignore_post_ids=ignore_ids
        )

    tz = _account_tz(account_id)
    moved = 0
    for row, slot in zip(rows, slots):
        if int(row["scheduled_at"]) != int(slot):
            ex("UPDATE posts SET scheduled_at=? WHERE id=?", (int(slot), int(row["id"])))
            moved += 1

    log_event(
        f"brain aligned {moved} queued post(s) onto peak attention hours",
        scope="strategy",
        account_id=account_id,
    )
    return {
        "rebalanced": moved,
        "total_checked": target,
        "first_slot": slots[0] if slots else 0,
        "last_slot": slots[min(target, len(slots)) - 1] if slots else 0,
        "timezone": str(tz),
        "windows": best_posting_windows(account_id),
    }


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


def _rendered_titles(topic: str, slides: list[dict[str, Any]]) -> str:
    """The big on-screen copy this post will actually display.

    The script and the rendered film are not the same text. Visual titles are
    resolved from a per-topic template and only partly overridden by the post,
    so two Reels with entirely different scripts could still open with the
    same two lines — which is exactly what "Hidden / in plain sight." on every
    nutrition film was. Fingerprinting the script alone could never see it.
    """
    try:
        from . import anim_worlds

        spec = anim_worlds._spec_for(topic, slides)
    except Exception:
        return ""
    out: list[str] = []
    for key in ("title0", "title1a", "title1b", "title2"):
        val = spec.get(key)
        if isinstance(val, (tuple, list)):
            out.append(" ".join(str(v) for v in val))
        elif val:
            out.append(str(val))
    return re.sub(r"\W+", " ", " | ".join(out).lower()).strip()


def _story_fingerprint(slides: list[dict[str, Any]], title: str = "",
                       topic: str = "") -> str:
    """Stable SHA-256 fingerprint across spoken beats, headline, and what is shown."""
    parts = [re.sub(r"\W+", " ", title.lower()).strip()]
    for s in slides[:4]:
        txt = (s.get("voiceover") or s.get("text") or "").strip().lower()
        txt = re.sub(r"\[pause\]|\W+", " ", txt).strip()
        if txt:
            parts.append(txt)
    if topic:
        shown = _rendered_titles(topic, slides)
        if shown:
            parts.append(shown)
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


def _text_shingles(slides: list[dict[str, Any]], title: str = "") -> set[str]:
    """Build 3-word shingles across opening headline and narration to catch near-dupes."""
    blob = " ".join([
        title or "",
        *[str(s.get("voiceover") or s.get("text") or "") for s in slides[:2]],
    ])
    words = re.findall(r"[a-z0-9']+", re.sub(r"\[pause\]", " ", blob.lower()))
    if len(words) < 3:
        return set(words)
    return {" ".join(words[i:i + 3]) for i in range(len(words) - 2)}


def _is_near_duplicate(
    slides: list[dict[str, Any]],
    cand_title: str,
    topic: str,
    seen_fps: set[str],
    seen_titles: set[str],
    seen_shingle_sets: list[set[str]],
) -> tuple[bool, str]:
    fp = _story_fingerprint(slides, cand_title, topic)
    t_norm = re.sub(r"\W+", " ", cand_title.lower()).strip()
    if fp in seen_fps or (t_norm and t_norm in seen_titles):
        return True, fp
    sh = _text_shingles(slides, cand_title)
    if len(sh) >= 6:
        for prev in seen_shingle_sets:
            if not prev:
                continue
            inter = len(sh & prev)
            union = len(sh | prev)
            if union and (inter / union) >= 0.50:
                return True, fp
    return False, fp


def _seen_fingerprints(account_id: int) -> tuple[set[str], set[str], set[int], list[set[str]]]:
    """Return (story_fps, normalized_titles, recent_article_ids, shingle_sets) already used."""
    fps: set[str] = set()
    titles: set[str] = set()
    recent_arts: set[int] = set()
    shingle_sets: list[set[str]] = []
    rows = q(
        """SELECT title, topic, article_id, slides_json, story_fp
             FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')
            ORDER BY id DESC LIMIT 120""",
        (account_id,),
    )
    for idx, r in enumerate(rows):
        t_norm = re.sub(r"\W+", " ", str(r["title"] or "").lower()).strip()
        if t_norm:
            titles.add(t_norm)
        sl = jload(r["slides_json"], []) if r["slides_json"] else []
        if r["story_fp"]:
            fps.add(str(r["story_fp"]))
        elif isinstance(sl, list) and sl:
            fps.add(_story_fingerprint(sl, str(r["title"] or ""), str(r["topic"] or "")))
        if idx < 80 and isinstance(sl, list):
            sh = _text_shingles(sl, str(r["title"] or ""))
            if sh:
                shingle_sets.append(sh)
        if idx < 100 and r["article_id"]:
            recent_arts.add(int(r["article_id"]))
    return fps, titles, recent_arts, shingle_sets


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

    # A serial hook is only honest inside a real run, so the episode is
    # claimed up front: if no run is open and none can be started, the style
    # falls back rather than announcing a part 1 that never gets a part 2.
    series: dict[str, Any] | None = None
    if hook_style == "serial":
        series = claim_episode(account_id, topic)
        if not series:
            hook_style = "open_loop"

    seen_fps, seen_titles, recent_arts, seen_shingles = _seen_fingerprints(account_id)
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
            # Reels are most of the output, so the psychological hook has to
            # reach them too — the story writer composes its own cover line
            # from the article, which is informative but not built for the
            # three-second gate.
            _apply_psych_hook(slides, hook_style, actual_topic,
                              len(body_atoms), avoid=_recent_cover_lines(account_id),
                              series=series)
        else:
            # A psychological style replaces the cover line with one built to
            # survive three seconds; the article's own headline drops to the
            # support line so the promise is still concrete. If the style
            # cannot produce a clean line, or the line fails the first-frame
            # gate, we keep the headline rather than ship something bent.
            cover_text = hook_atom["text"]
            cover_support = _clip(hook_atom.get("support", ""), 160)
            kicker_label = actual_topic.replace("_", " ")
            if series:
                kicker_label = f"{series['name']} · part {series['episode']}/{series['episodes']}"
            elif hook_style in psych_hooks.styles() and hook_style not in ("serial", "anticipation", "stakes"):
                built = psych_hooks.build(
                    hook_style, topic=actual_topic,
                    subject=hook_atom["text"], n_points=max(2, len(body_atoms)),
                    avoid=_recent_cover_lines(account_id), series=series,
                )
                if built and psych_hooks.first_frame_ok(built)[0]:
                    cover_text = built
                    cover_support = _clip(hook_atom["text"], 160)

            slides = [{
                "type": "cover",
                "text": cover_text,
                "kicker": kicker_label,
                "support": cover_support,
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
        is_dupe, fp = _is_near_duplicate(
            slides, cand_title, actual_topic, seen_fps, seen_titles, seen_shingles)

        if not is_dupe:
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

    # The one line that turns a view into a follow. Placed after the caption
    # body and before the tags, where the reader has already decided they want
    # the next one — asking before that is asking a stranger.
    tail = series_tail(series)
    if tail:
        copy["caption"] = f"{copy['caption'].rstrip()}\n\n{tail}"

    is_trial = should_trial(account_id, arm, fmt)

    # Judge the post before it takes a slot. On an account posting several
    # times a day this is not housekeeping: Instagram learns what to expect
    # from an account out of what it shows, so a weak post costs reach on the
    # next one too. Repair first, and only refuse what cannot be repaired.
    pred = _grade_and_repair(
        slides, caption=copy["caption"], hook_style=hook_style, topic=topic,
        fmt=fmt, cta_keyword=keyword, series=series, account_id=account_id,
    )
    if pred.score < _floor(account_id):
        w = pred.weakest
        log_event(
            f"held back a {fmt} on {topic} — {virality.verdict(pred)}",
            level="warn", scope="strategy", account_id=account_id,
        )
        atomizer.mark_used(sorted(used_ids))
        return None

    try:
        post_id = ex(
            """INSERT INTO posts(account_id,arm_id,article_id,format,topic,hook_style,
                   title,caption,hashtags_json,slides_json,media_json,atom_ids_json,
                   cta_keyword,status,scheduled_at,created_at,is_trial,story_fp)
               VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,'planned',?,?,?,?)""",
            (
                account_id, arm["id"], hook_atom.get("article_id"), fmt, topic,
                hook_style, post_title, copy["caption"], jdump(copy["hashtags"]),
                jdump(slides), jdump(sorted(used_ids)), keyword,
                scheduled_at, now(), 1 if is_trial else 0, fp,
            ),
        )
        ex("""UPDATE posts SET virality_json=?, virality_score=?,
                  series_id=?, series_episode=? WHERE id=?""",
           (jdump(pred.to_json()), pred.score,
            (series or {}).get("id"), (series or {}).get("episode") or 0,
            post_id))
    except sqlite3.IntegrityError:
        # The unique index caught a story the in-Python check missed — two
        # planner passes racing, or a recycle landing on the same fingerprint.
        # Burn the atoms so the next attempt picks different material, and let
        # the caller try again rather than failing the whole planning run.
        atomizer.mark_used(sorted(used_ids))
        log_event(
            f"skipped a duplicate story ({fp[:12]}…) — the database refused it",
            level="warn", scope="strategy", account_id=account_id,
        )
        return None

    atomizer.mark_used(sorted(used_ids))
    log_event(
        f"planned {fmt} on {topic}: “{post_title[:50]}”",
        scope="strategy", post_id=post_id, account_id=account_id,
    )
    return post_id


def _recent_cover_lines(account_id: int, limit: int = 60) -> set[str]:
    """Opening lines already in the queue or recently published."""
    out: set[str] = set()
    for r in q("""SELECT slides_json FROM posts
                   WHERE account_id=? AND status NOT IN ('failed','skipped')
                   ORDER BY id DESC LIMIT ?""", (account_id, limit)):
        sl = jload(r["slides_json"], [])
        if sl:
            txt = str(sl[0].get("text") or "").strip()
            if txt:
                out.add(txt)
    return out


# Named runs, by topic. The name has to sound like something with a beginning
# and an end, because that is what makes episode 2 worth waiting for.
SERIES_NAMES: dict[str, tuple[str, ...]] = {
    "skincare": ("The Barrier Rebuild", "Clear Skin, Slowly"),
    "weight_loss": ("The Plateau Files", "Six Weeks, Honestly"),
    "nutrition": ("The 3pm Fix", "Eat Like You Mean It"),
    "fitness": ("Four Weeks In", "The Consistency Problem"),
    "energy": ("The Tired Diaries", "Why You Wake Up Tired"),
    "wellbeing": ("The Wednesday Problem",),
    "general": ("The Small Things",),
}
SERIES_LENGTH = 5


def claim_episode(account_id: int, topic: str) -> dict[str, Any] | None:
    """Take the next episode of an open run, starting one if none is open.

    The episode number lives in the database rather than being counted from
    the posts table, because a series that restarts at 1 after a redeploy is
    worse than one that never existed: it tells the audience the run they
    followed for was not real.
    """
    row = q1(
        """SELECT * FROM series WHERE account_id=? AND topic=? AND active=1
           ORDER BY id LIMIT 1""", (account_id, topic))

    if not row:
        pool = SERIES_NAMES.get(topic) or SERIES_NAMES["general"]
        taken = {str(r["name"]) for r in
                 q("SELECT name FROM series WHERE account_id=?", (account_id,))}
        name = next((n for n in pool if n not in taken), "")
        if not name:
            return None          # every run for this topic has already aired
        sid = ex("""INSERT INTO series(account_id,name,topic,episodes,
                        next_episode,active,created_at) VALUES(?,?,?,?,1,1,?)""",
                 (account_id, name, topic, SERIES_LENGTH, now()))
        row = q1("SELECT * FROM series WHERE id=?", (sid,))
        if not row:
            return None

    episode = int(row["next_episode"])
    episodes = int(row["episodes"])
    if episode > episodes:
        ex("UPDATE series SET active=0 WHERE id=?", (row["id"],))
        return None

    ex("UPDATE series SET next_episode=next_episode+1, active=? WHERE id=?",
       (0 if episode >= episodes else 1, row["id"]))
    return {"id": int(row["id"]), "name": str(row["name"]),
            "episode": episode, "episodes": episodes}


def series_tail(series: dict[str, Any] | None) -> str:
    """The line that converts a view into a follow.

    Said plainly and only once. "Follow for part 4" works because it names
    something specific that does not exist yet; "follow for more" does not.
    """
    if not series:
        return ""
    ep, total = int(series["episode"]), int(series["episodes"])
    if ep >= total:
        return f"That's {series['name']} — all {total} parts are on the profile."
    return (f"{series['name']}, part {ep} of {total}. "
            f"Follow so part {ep + 1} finds you.")


def _floor(account_id: int) -> int:
    """The score below which a post is not worth a slot.

    Deliberately not a constant. An account with nothing published has no
    evidence and a thin library, so a high bar would simply starve it; one
    that is established can afford to be choosy. The bar rises as the library
    and the evidence do.
    """
    row = q1("SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='published'",
             (account_id,))
    published = int(row["n"]) if row else 0
    if published < 15:
        return 40          # get moving; the bandit has nothing to say yet
    if published < 60:
        return 50
    return 58


def _grade_and_repair(slides: list[dict[str, Any]], *, caption: str,
                      hook_style: str, topic: str, fmt: str,
                      cta_keyword: str, series: Any = None,
                      account_id: int | None = None) -> "virality.Prediction":
    """Score the post, fix what is mechanically fixable, score again.

    Only one repair is attempted, and only the one that can be made without
    inventing content: a hook that promises the best point comes last, over a
    body where it does not. That is a real defect — the post breaks its own
    promise — and the fix is a reordering, not a rewrite. Everything else the
    predictor finds is reported rather than papered over, because changing it
    would mean writing claims the article does not support.
    """
    pred = virality.predict(
        slides, caption=caption, hook_style=hook_style, topic=topic, fmt=fmt,
        cta_keyword=cta_keyword, series=series, account_id=account_id,
    )

    broken_promise = any("best point is last" in w.issue for w in pred.weaknesses)
    if broken_promise and len(slides) > 2:
        body = slides[1:]
        # "Strongest" here means most concrete: a number beats a length.
        def weight(s):
            txt = str(s.get("body") or s.get("text") or "")
            return len(txt.split()) + 6 * bool(re.search(r"\d", txt))

        best = max(range(len(body)), key=lambda i: weight(body[i]))
        if best != len(body) - 1:
            body.append(body.pop(best))
            slides[1:] = body
            pred = virality.predict(
                slides, caption=caption, hook_style=hook_style, topic=topic,
                fmt=fmt, cta_keyword=cta_keyword, series=series,
                account_id=account_id,
            )
    return pred


def _apply_psych_hook(slides: list[dict[str, Any]], hook_style: str,
                      topic: str, n_points: int,
                      avoid: set[str] | None = None,
                      series: dict[str, Any] | None = None) -> None:
    """Keep the concrete article hook headline crisp while annotating series episodes.

    Replaces vague boilerplate templates ('The 3pm Fix, part 2. Start here...')
    from burying real story hooks: series episode numbering belongs in the
    kicker/chapter badge & caption, keeping the cover headline specific.
    """
    if not slides:
        return
    cover = slides[0]
    if cover.get("type") != "cover":
        return

    if series:
        label = str(cover.get("chapter") or cover.get("kicker") or "SERIES").strip()
        ep_tag = f"{series['name']} · {series['episode']}/{series['episodes']}"
        cover["chapter"] = ep_tag.upper()
        cover["kicker"] = ep_tag.upper()
        return

    if hook_style not in psych_hooks.styles() or hook_style in ("serial", "anticipation", "stakes"):
        return

    built = psych_hooks.build(
        hook_style, topic=topic, subject=str(cover.get("text") or ""),
        n_points=max(2, n_points), avoid=avoid, series=None,
    )
    if not built or not psych_hooks.first_frame_ok(built)[0]:
        return

    original = str(cover.get("text") or "").strip()
    cover["text"] = built
    if original and original.lower() != built.lower():
        cover["support"] = _clip(original, 160)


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

    tz = _account_tz(account_id)
    topics = active_topics(account_id)
    created = 0
    for slot in next_slots(account_id, days=days, per_day=rate):
        if already + created >= target:
            break
        bucket = hour_bucket(
            dt.datetime.fromtimestamp(slot, tz=tz).hour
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

    tz = _account_tz(account_id)
    post_ids: list[int] = []
    formats_created: dict[str, int] = {}
    attempts = 0
    for idx, slot in enumerate(slots):
        if len(post_ids) >= target or attempts >= target * 3:
            break
        attempts += 1
        bucket = hour_bucket(dt.datetime.fromtimestamp(slot, tz=tz).hour)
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
