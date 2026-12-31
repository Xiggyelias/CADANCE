"""Content planning and learning for a daily batch of short-form posts.

Cadence samples among seven meaningfully different creative treatments, then
updates from this account's measured outcomes. The score is a ranking signal,
not a forecast of reach or sales. Each day can prepare up to six unique posts;
publishing still uses spaced slots and account-level safeguards.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random
import sqlite3
import re
from typing import Any
from zoneinfo import ZoneInfo

from .. import studio
from ..config import MAX_POSTS_PER_DAY
from ..db import ex, jdump, jload, log_event, now, q, q1
from ..instagram import effective_capabilities, ratelimit
from . import atomizer, captions, hashtags, story
from . import hooks as psych_hooks
from . import virality
from .brand import HOOK_STYLES, Brand

FORMATS = ("reel", "carousel", "image", "story")

# Target share of output per format. The bandit reallocates inside these bands.
FORMAT_BANDS: dict[str, tuple[float, float]] = {
    "reel": (0.90, 0.98),
    "carousel": (0.00, 0.03),
    "image": (0.00, 0.02),
    "story": (0.02, 0.08),
}

# Candidate posting hours (local). A 6 AM - 10 PM window supports a steady
# daily schedule while enforcing an overnight 23:00-05:59 blackout.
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
    "retention": 1.0,        # watch_s against a full watch; see WATCH_FULL_S
}

# Watch time is one of the three signals Instagram has actually named, beside
# sends per reach and likes per reach. It used to arrive here as a 15% modifier
# applied *after* scoring, which is not the same as ranking on it: a Reel nobody
# finished could still score well on likes and be chosen again. It is a weighted
# term now, second only to sends.
#
# Revenue keeps a small weight rather than a quarter of the scale. On an account
# with no conversions it contributed exactly zero to every post, which did not
# change the ranking but did cap every reward at 0.76 — so every arm banked a
# floor of failure that had nothing to do with its creative. `reward_for_post`
# now drops it and renormalises when the account has never recorded a sale.
WEIGHTS = {
    "send_rate": 0.24,
    "retention": 0.22,
    "save_rate": 0.14,
    "follow_rate": 0.14,
    "replay_rate": 0.10,
    "like_rate": 0.08,
    "revenue_per_1k": 0.08,
}

# What counts as "watched it all". Reels here run 12-16s; a viewer who stays
# twelve seconds has seen the hook, the turn and the payoff.
WATCH_FULL_S = 12.0


# A blackout needs enough readable posts behind it to mean anything. Two posts
# at zero is a quiet week; a whole run of them is the account not being shown.
BLACKOUT_MIN_POSTS = 3

# Re-reading the blackout for all 60 posts of a learn pass is wasted work, and
# the answer cannot change inside one pass.
_BLACKOUT_TTL_S = 900
_blackout_cache: dict[int, tuple[int, bool]] = {}


def reach_blackout(account_id: int) -> bool:
    """True when every mature post on this account has zero measured reach.

    One post with no exposure is a creative failure worth learning from. *Every*
    post at zero is not — that is distribution, and `instagram.reach_audit`
    exists to tell the two apart. Folding it into the arms teaches the bandit
    that every hook style, format and topic failed, when in fact nothing was
    ever shown to anyone, and the posteriors it poisons are the only memory the
    planner has.
    """
    cached = _blackout_cache.get(account_id)
    if cached and (now() - cached[0]) < _BLACKOUT_TTL_S:
        return cached[1]

    # Two different windows on purpose. Only posts old enough to have been
    # measured properly can *declare* a blackout, but a single post of any age
    # that reached somebody *clears* it — otherwise an account that recovers
    # stays paused for the two days its new posts take to mature.
    mature = q1(
        """SELECT COUNT(*) n FROM (
                SELECT p.id FROM posts p JOIN metrics m ON m.post_id = p.id
                 WHERE p.account_id=? AND p.status='published'
                   AND p.published_at > ? AND p.published_at < ?
                 GROUP BY p.id)""",
        (account_id, now() - 30 * 86400, now() - 48 * 3600),
    )
    seen = q1(
        """SELECT COUNT(*) n FROM posts p JOIN metrics m ON m.post_id = p.id
            WHERE p.account_id=? AND p.status='published' AND p.published_at > ?
              AND COALESCE(m.reach, 0) + COALESCE(m.plays, 0) > 0""",
        (account_id, now() - 30 * 86400),
    )
    total = int(mature["n"] or 0) if mature else 0
    reached = int(seen["n"] or 0) if seen else 0
    verdict = total >= BLACKOUT_MIN_POSTS and reached == 0
    _blackout_cache[account_id] = (now(), verdict)
    return verdict


def _account_earns(post_id: int) -> bool:
    """Has this account ever recorded a sale?

    Until it has, `revenue_per_1k` is not a weak signal — it is no signal, and
    letting it claim a share of the weight only shrinks the range the learner
    has to tell good creative from bad.
    """
    row = q1(
        """SELECT COUNT(*) n FROM conversions c JOIN posts p ON p.id = c.post_id
            WHERE p.account_id = (SELECT account_id FROM posts WHERE id=?)""",
        (post_id,),
    )
    return bool(row and int(row["n"] or 0) > 0)


def reward_for_post(post_id: int) -> float | None:
    """Composite reward in [0,1], or None if there isn't enough data yet."""
    m = q1(
        "SELECT * FROM metrics WHERE post_id=? ORDER BY captured_at DESC LIMIT 1",
        (post_id,),
    )
    if not m:
        return None
    raw_reach = int(m["reach"] or 0)
    plays = int(m["plays"] or 0)
    if raw_reach == 0 and plays == 0:
        post = q1("SELECT published_at, account_id FROM posts WHERE id=? AND status='published'",
                  (post_id,))
        published_at = int(post["published_at"] or 0) if post else 0
        zero_reads = q(
            """SELECT captured_at FROM metrics WHERE post_id=?
                 AND captured_at>=? AND COALESCE(reach,0)=0 AND COALESCE(plays,0)=0
                 ORDER BY captured_at""",
            (post_id, published_at + 12 * 3600),
        ) if published_at else []
        has_repeat_zero = (
            len(zero_reads) >= 2
            and int(zero_reads[-1]["captured_at"]) - int(zero_reads[0]["captured_at"]) >= 6 * 3600
        )
        if published_at <= now() - 48 * 3600 and has_repeat_zero:
            # No exposure after two days is a real failure signal. Record one
            # low-reward trial so the learner stops repeating that treatment;
            # require two separated, mature readings so an incomplete pull is
            # not mistaken for a failed creative.
            #
            # Unless nothing on the account is being shown at all. Then the zero
            # says nothing about this treatment, and recording it would punish
            # whichever arm happened to draw the slot.
            if post and reach_blackout(int(post["account_id"])):
                return None
            return 0.0
        return None
    reach = max(1, raw_reach)
    if reach < 8 and plays < 15:
        return None      # too little signal; wait for the next capture

    rev = q1(
        "SELECT COALESCE(SUM(value),0) v FROM conversions WHERE post_id=?", (post_id,)
    )
    revenue = float(rev["v"]) if rev else 0.0

    replays = m["replays"] if "replays" in m.keys() else 0
    watch = float(m["watch_s"] or 0)
    ratios = {
        "send_rate": (m["shares"] or 0) / reach,
        "save_rate": (m["saves"] or 0) / reach,
        "like_rate": (m["likes"] or 0) / reach,
        "follow_rate": (m["follows"] or 0) / reach,
        "revenue_per_1k": revenue / (reach / 1000.0),
        "replay_rate": (replays or 0) / reach,
        "retention": min(1.0, watch / WATCH_FULL_S) if watch > 0 else 0.0,
    }

    weights = dict(WEIGHTS)
    if watch <= 0:
        # Instagram withholds watch time on some accounts and formats. Scoring a
        # missing number as a zero would mark every carousel as unwatched.
        weights.pop("retention", None)
    if revenue <= 0 and not _account_earns(post_id):
        weights.pop("revenue_per_1k", None)

    total_weight = sum(weights.values()) or 1.0
    score = 0.0
    for key, weight in weights.items():
        score += (weight / total_weight) * min(1.0, ratios[key] / TARGETS[key])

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


def _post_learning_weight(post_id: int) -> float:
    """Scale bandit evidence smoothly from early low-reach reads (8-29) up to full confidence."""
    m = q1(
        "SELECT reach, plays FROM metrics WHERE post_id=? ORDER BY captured_at DESC LIMIT 1",
        (post_id,),
    )
    if not m:
        return 1.0
    reach = max(int(m["reach"] or 0), int(int(m["plays"] or 0) * 0.7))
    if reach >= 30:
        return 1.0
    return max(0.25, min(1.0, reach / 30.0))


def update_arm(arm_id: int, reward: float, revenue: float = 0.0, *, weight: float = 1.0) -> None:
    w = max(0.05, min(1.0, float(weight)))
    r = max(0.0, min(1.0, float(reward)))
    ex(
        """UPDATE arms
              SET alpha = alpha + ?, beta = beta + ?,
                  trials = trials + 1, reward_sum = reward_sum + ?,
                  revenue = revenue + ?, updated_at = ?
            WHERE id = ?""",
        (r * w, (1.0 - r) * w, r * w, revenue, now(), arm_id),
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
    rate = min(MAX_POSTS_PER_DAY, max(0.25, float(acct["posts_per_day"] if acct else MAX_POSTS_PER_DAY)))
    m = q1(
        "SELECT followers FROM account_metrics WHERE account_id=? ORDER BY captured_at DESC LIMIT 1",
        (account_id,),
    )
    followers = int(m["followers"] or 0) if m else 0
    if rate >= 8.0:
        return {
            "reel": (0.88, 0.96),
            "carousel": (0.02, 0.06),
            "story": (0.03, 0.09),
            "image": (0.00, 0.02),
        }
    if followers < 10000 or rate >= 3.5:
        return {
            "reel": (0.85, 0.96),
            "carousel": (0.02, 0.06),
            "story": (0.03, 0.12),
            "image": (0.00, 0.03),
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


def sample_topic(
    account_id: int,
    topics: list[str],
    brand: Brand | None = None,
) -> str:
    """Choose a topic via Thompson sampling on measured outcomes + live book fit."""
    pool = [t for t in (topics or []) if t != "general"] or list(topics or ["general"])
    if len(pool) <= 1:
        return pool[0]

    rows = q(
        """SELECT topic,
                  COALESCE(SUM(reward_sum), 0) AS reward,
                  COALESCE(SUM(trials), 0) AS trials
             FROM arms WHERE account_id=? GROUP BY topic""",
        (account_id,),
    )
    stats = {str(r["topic"]): (float(r["reward"] or 0.0), int(r["trials"] or 0)) for r in rows}

    best_score = -1.0
    best_topic = pool[0]
    for t in pool:
        rw, tr = stats.get(t, (0.0, 0))
        alpha = max(0.05, 1.0 + rw)
        beta = max(0.05, 1.0 + max(0.0, tr - rw))
        draw = random.betavariate(alpha, beta)
        # Prioritize topics that have a real paired paid guide & active DM keyword
        if brand is not None and _keyword_for(account_id, brand, t, brand.product_for_topic(t)):
            draw += 0.07
        if draw > best_score:
            best_score = draw
            best_topic = t
    return best_topic


def sample_arm(
    account_id: int, topics: list[str], formats: list[str], bucket: int,
    *, preferred_hook: str | None = None, preferred_topic: str | None = None,
    brand: Brand | None = None,
) -> dict[str, Any]:
    """Choose a creative treatment using account-level evidence per format and topic.

    Topic and posting-window outcomes remain recorded on their own arm rows,
    while sampling both topic and hook style posteriors so winning topics
    naturally compound instead of staying stuck on uniform round-robin.
    """
    topic_pool = topics or ["general"]
    fmt_pool = formats or ["carousel"]
    topic = (
        preferred_topic
        if preferred_topic in topic_pool
        else sample_topic(account_id, topic_pool, brand=brand)
    )
    best: tuple[float, str, str] | None = None
    untested: list[tuple[str, str]] = []
    eligible_hooks: set[str] = set()

    topic_clause = "AND topic=?" if topic != "general" else ""
    topic_args: tuple[Any, ...] = (topic,) if topic != "general" else ()
    h_topic_clause = "AND h.topic=?" if topic != "general" else ""

    for fmt in fmt_pool:
        for hook in HOOK_STYLES:
            if hook == "myth":
                source = q1(
                    f"""SELECT COUNT(*) n FROM atoms h
                         JOIN atoms m ON m.account_id=h.account_id
                                      AND m.article_id=h.article_id AND m.topic=h.topic
                        WHERE h.account_id=? {h_topic_clause} AND h.kind='hook'
                          AND m.kind='myth'
                          AND substr(trim(m.text), -1)!='?'""",
                    (account_id, *topic_args),
                )
                if not source or int(source["n"] or 0) == 0:
                    continue
            if hook in ("question", "anticipation"):
                sources = q(
                    f"""SELECT text, support FROM atoms
                         WHERE account_id=? {topic_clause} AND kind='faq'
                           AND trim(support)!=''
                           AND substr(trim(text), -1)='?'
                         ORDER BY used_count ASC LIMIT 12""",
                    (account_id, *topic_args),
                )
                usable = any(
                    psych_hooks.is_source_question(str(source["text"] or ""))
                    and len(str(source["support"] or "").split()) >= 5
                    and psych_hooks.first_frame_ok(str(source["text"] or ""))[0]
                    for source in sources
                )
                if not usable:
                    continue
            if hook == "identity":
                source = q1(
                    f"""SELECT COUNT(*) n FROM atoms
                         WHERE account_id=? {topic_clause} AND kind='mistake'""",
                    (account_id, *topic_args),
                )
                if not source or int(source["n"] or 0) == 0:
                    continue
            eligible_hooks.add(hook)
            stats = q1(
                """SELECT COALESCE(SUM(reward_sum), 0) reward,
                           COALESCE(SUM(trials), 0) trials
                      FROM arms WHERE account_id=? AND format=?
                        AND hook_style=?""",
                (account_id, fmt, hook),
            )
            reward = float(stats["reward"] or 0.0) if stats else 0.0
            trials = int(stats["trials"] or 0) if stats else 0
            if trials == 0:
                pending = q1(
                    """SELECT COUNT(*) n FROM posts
                        WHERE account_id=? AND format=? AND hook_style=?
                          AND status IN ('planned','rendering','ready',
                              'awaiting_approval','approved','publishing')""",
                    (account_id, fmt, hook),
                )
                if not pending or int(pending["n"] or 0) == 0:
                    untested.append((fmt, hook))
            alpha = 1.0 + reward
            beta = 1.0 + max(0.0, trials - reward)
            boost = 0.08 if fmt == "reel" and trials < 3 else 0.0
            draw = random.betavariate(alpha, beta) + boost
            if best is None or draw > best[0]:
                best = (draw, fmt, hook)

    force_reel_anticipation = False
    if "reel" in fmt_pool:
        recent_reels = q1(
            """SELECT COUNT(*) total,
                      COALESCE(SUM(CASE WHEN hook_style='anticipation' THEN 1 ELSE 0 END), 0) anticipation
                 FROM posts WHERE account_id=? AND format='reel'
                   AND status NOT IN ('failed','skipped')
                   AND ((status='published' AND published_at>=?)
                        OR (status IN ('planned','rendering','ready','awaiting_approval',
                             'approved','publishing') AND scheduled_at BETWEEN ? AND ?))""",
            (account_id, now() - 14 * 86400, now(), now() + 14 * 86400),
        )
        total = int(recent_reels["total"] or 0) if recent_reels else 0
        anticipation = int(recent_reels["anticipation"] or 0) if recent_reels else 0
        minimum = (3 * (total + 1) + 9) // 10  # ceil(30% of recent and queued Reels)
        force_reel_anticipation = (
            anticipation < minimum and "anticipation" in eligible_hooks
        )

    if preferred_hook in eligible_hooks and fmt_pool:
        selected_format, selected_hook = fmt_pool[0], str(preferred_hook)
    elif force_reel_anticipation:
        selected_format, selected_hook = "reel", "anticipation"
    elif untested:
        selected_format, selected_hook = random.choice(untested)
    else:
        selected_format = best[1] if best else fmt_pool[0]
        selected_hook = best[2] if best else "plain"
    arm_id = ensure_arm(account_id, topic, selected_format, selected_hook, bucket)
    row = q1("SELECT * FROM arms WHERE id=?", (arm_id,))
    return dict(row) if row else {
        "id": arm_id, "account_id": account_id, "topic": topic,
        "format": selected_format, "hook_style": selected_hook,
        "hour_bucket": bucket, "alpha": 1.0, "beta": 1.0,
        "trials": 0, "reward_sum": 0.0,
    }


def learn(account_id: int) -> int:
    """Fold every scoreable published post into its arm's posterior."""
    if reach_blackout(account_id):
        # Learning nothing is the correct outcome here, but a silent no-op would
        # read as "the learner is fine" on a dashboard. Name the real problem.
        log_event(
            "learner paused: no measured reach on any mature post, so these zeroes "
            "are about distribution, not creative. Run `python run.py reach-audit`.",
            level="warn", scope="strategy", account_id=account_id,
        )
        return 0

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
        weight = _post_learning_weight(int(row["id"]))
        update_arm(int(row["arm_id"]), reward, float(rev["v"]) if rev else 0.0, weight=weight)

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
    marks = ",".join("?" for _ in HOOK_STYLES)
    rows = q(
        f"""SELECT *, (alpha / (alpha + beta)) AS est
             FROM arms WHERE account_id=? AND trials > 0
               AND hook_style IN ({marks})
            ORDER BY est DESC, trials DESC LIMIT ?""",
        (account_id, *HOOK_STYLES, limit),
    )
    return [dict(r) for r in rows]


def treatment_results(account_id: int) -> list[dict[str, Any]]:
    """Account-level treatment results, pooled over topic and posting window."""
    rows = q(
        """SELECT format, hook_style,
                  COALESCE(SUM(reward_sum), 0) AS reward,
                  COALESCE(SUM(trials), 0) AS trials,
                  COALESCE(SUM(revenue), 0) AS revenue
             FROM arms WHERE account_id=?
             GROUP BY format, hook_style""",
        (account_id,),
    )
    observed = {
        (str(r["format"]), str(r["hook_style"])): dict(r)
        for r in rows if str(r["hook_style"]) in HOOK_STYLES
    }
    result: list[dict[str, Any]] = []
    for fmt in FORMATS:
        for hook in HOOK_STYLES:
            row = observed.get((fmt, hook), {})
            reward = float(row.get("reward") or 0.0)
            trials = int(row.get("trials") or 0)
            result.append({
                "format": fmt,
                "hook_style": hook,
                "trials": trials,
                "est": (1.0 + reward) / (2.0 + trials),
                "revenue": float(row.get("revenue") or 0.0),
            })
    return result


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
    marks = ",".join("?" for _ in HOOK_STYLES)
    rows = q(
        f"""SELECT hour_bucket,
                  COALESCE(SUM(alpha), 0) AS a,
                  COALESCE(SUM(beta), 0) AS b,
                  COALESCE(SUM(trials), 0) AS t
             FROM arms WHERE account_id=? AND hook_style IN ({marks})
             GROUP BY hour_bucket""",
        (account_id, *HOOK_STYLES),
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


def _first_active_day(local_now: dt.datetime, earliest_ts: int, tz: dt.tzinfo) -> dt.date:
    """Advance past today when earliest_ts already falls beyond CANDIDATE_HOURS."""
    earliest_dt = dt.datetime.fromtimestamp(earliest_ts, tz=tz)
    if earliest_dt.date() > local_now.date():
        return earliest_dt.date()
    if earliest_dt.hour > max(CANDIDATE_HOURS):
        return local_now.date() + dt.timedelta(days=1)
    return local_now.date()


def next_slots(
    account_id: int,
    days: int = 3,
    per_day: float = 1.5,
    *,
    ignore_post_ids: set[int] | None = None,
) -> list[int]:
    """Attention-weighted, anti-spam guarded posting timestamps in account timezone."""
    # Keep the sustainable publishing ceiling in the scheduler itself so older
    # settings or callers cannot silently put an account back on a high-volume plan.
    per_day = min(MAX_POSTS_PER_DAY, max(0.25, float(per_day)))
    tz = _account_tz(account_id)
    skip_ids = ignore_post_ids or set()
    existing_by_day: dict[dt.date, int] = {}
    taken: set[int] = set()
    for row in q(
        """SELECT id,status,scheduled_at,published_at FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')""",
        (account_id,),
    ):
        if int(row["id"]) in skip_ids:
            continue
        ts = int(row["published_at"] or 0) if row["status"] == "published" else int(row["scheduled_at"] or 0)
        if ts <= 0:
            continue
        taken.add(ts)
        day = dt.datetime.fromtimestamp(ts, tz=tz).date()
        existing_by_day[day] = existing_by_day.get(day, 0) + 1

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
    start_day = _first_active_day(local_now, earliest_ts, tz)

    for day in range(days):
        date = start_day + dt.timedelta(days=day)
        count = whole + (1 if random.random() < frac else 0)
        count = max(0, count - existing_by_day.get(date, 0))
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
    """Topics with enough unused material (falling back to all topics if cooled down)."""
    rows = q(
        """SELECT topic, COUNT(*) n FROM atoms
            WHERE account_id=? AND used_count = 0 AND topic != 'sensitive'
            GROUP BY topic HAVING n >= 3""",
        (account_id,),
    )
    if not rows:
        rows = q(
            """SELECT topic, COUNT(*) n FROM atoms
                WHERE account_id=? AND topic != 'sensitive'
                GROUP BY topic HAVING n >= 3""",
            (account_id,),
        )
    topics = [r["topic"] for r in rows if r["topic"] != "sensitive"]
    real = [t for t in topics if t != "general"]
    return real or topics or ["general"]


# ── post construction ───────────────────────────────────────────────────────
SLIDE_PLANS: dict[str, list[str]] = {
    # Reels and carousels get three concise source atoms. The chosen creative
    # arm changes both the order and the cover promise below.
    "reel": ["mistake", "myth", "tip"],
    "carousel": ["tip", "step", "quote"],
    "image": ["tip", "tip"],
    "story": ["tip"],
}

REEL_PLANS: dict[str, list[str]] = {
    "anticipation": ["mistake", "stat", "tip"],
    "number": ["stat", "tip", "step"],
    "myth": ["myth", "stat", "tip"],
    "question": ["stat", "tip", "step"],
    "specificity": ["stat", "step", "tip"],
    "identity": ["mistake", "faq", "tip"],
    "plain": ["mistake", "tip", "step"],
}

CAROUSEL_PLANS: dict[str, list[str]] = {
    "anticipation": ["mistake", "myth", "tip"],
    "number": ["stat", "tip", "step"],
    "myth": ["myth", "stat", "tip"],
    "question": ["faq", "tip", "step"],
    "specificity": ["stat", "step", "tip"],
    "identity": ["mistake", "faq", "tip"],
    "plain": ["tip", "step", "quote"],
}

CAROUSEL_STRATEGY_LABELS = {
    "anticipation": "Payoff last",
    "number": "Source-backed list",
    "myth": "Myth check",
    "question": "Question to answer",
    "specificity": "One specific detail",
    "identity": "Relatable moment",
    "plain": "Clear takeaway",
}


def _order_carousel_atoms(atoms: list[dict[str, Any]], hook_style: str) -> list[dict[str, Any]]:
    """Shape each carousel treatment around a visibly different reading path."""
    body: list[dict[str, Any]] = []
    seen: set[str] = set()
    for atom in atoms:
        if atom.get("kind") == "hook":
            continue
        if atom.get("kind") == "faq":
            if hook_style in ("question", "anticipation"):
                continue
            answer = str(atom.get("support") or "").strip()
            if not answer:
                continue
            atom = {**atom, "kind": "faq_answer", "text": answer, "support": ""}
        fingerprint = re.sub(r"\W+", " ", str(atom.get("text") or "").lower()).strip()
        if fingerprint and fingerprint not in seen:
            body.append(atom)
            seen.add(fingerprint)

    def best(*kinds: str) -> dict[str, Any] | None:
        return max(
            (a for a in body if a.get("kind") in kinds),
            key=lambda a: float(a.get("quality") or 0.0), default=None,
        )

    lead_kinds = {
        "myth": ("myth",), "question": ("faq_answer",),
        "specificity": ("stat", "step"), "identity": ("mistake",),
        "number": ("stat",),
    }.get(hook_style, ())
    lead = best(*lead_kinds) if lead_kinds else None
    ordered = ([lead] if lead else []) + [a for a in body if a is not lead]
    if hook_style in ("anticipation", "number"):
        payoff = best("tip", "step") or (max(body, key=lambda a: float(a.get("quality") or 0.0)) if body else None)
        if payoff:
            ordered = [a for a in ordered if a is not payoff] + [payoff]
    return ordered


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
                       topic: str = "", fmt: str = "") -> str:
    """Stable format-specific fingerprint; cross-format repeats use text/atom checks."""
    parts = [fmt or "reel", re.sub(r"\W+", " ", title.lower()).strip()]
    for s in slides[:4]:
        txt = (s.get("voiceover") or s.get("text") or "").strip().lower()
        txt = re.sub(r"\[pause\]|\W+", " ", txt).strip()
        if txt:
            parts.append(txt)
    if topic and fmt == "reel":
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
    seen_titles: set[Any],
    seen_shingle_sets: list[Any],
    *,
    fmt: str = "reel",
    cand_atom_ids: set[int] | None = None,
    seen_atom_sets: list[set[int]] | None = None,
) -> tuple[bool, str]:
    fp = _story_fingerprint(slides, cand_title, topic, fmt=fmt)
    t_norm = re.sub(r"\W+", " ", cand_title.lower()).strip()
    if fp in seen_fps or (t_norm and t_norm in seen_titles):
        return True, fp
    atoms = cand_atom_ids or set()
    if len(atoms) >= 2:
        for prev_atoms in seen_atom_sets or []:
            inter = len(atoms & prev_atoms)
            union = len(atoms | prev_atoms)
            if inter >= 2 and union and (inter / union) >= 0.75:
                return True, fp
    sh = _text_shingles(slides, cand_title)
    if len(sh) >= 6:
        for item in seen_shingle_sets:
            if isinstance(item, tuple):
                _prev_fmt, prev = item
            else:
                prev = item
            if not prev:
                continue
            inter = len(sh & prev)
            union = len(sh | prev)
            if union and (inter / union) >= 0.50:
                return True, fp
    return False, fp


def _seen_fingerprints(account_id: int) -> tuple[set[str], set[str], set[int], list[tuple[str, set[str]]], list[set[int]]]:
    """Keep exact copy/title memory for the account's full history.

    More expensive semantic comparisons stay bounded to recent work, while an
    exact repeat cannot return just because it fell outside a fixed row limit.
    """
    fps: set[str] = set()
    titles: set[str] = set()
    recent_arts: set[int] = set()
    shingle_sets: list[tuple[str, set[str]]] = []
    atom_sets: list[set[int]] = []
    art_row = q1(
        """SELECT COUNT(*) n FROM articles a JOIN sources s ON s.id=a.source_id
            WHERE s.account_id=?""",
        (account_id,),
    )
    art_total = int(art_row["n"] or 0) if art_row else 0
    recent_cap = min(45, max(4, art_total // 2)) if art_total else 30

    all_keys = q(
        """SELECT title, story_fp FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')
        """,
        (account_id,),
    )
    for r in all_keys:
        t_norm = re.sub(r"\W+", " ", str(r["title"] or "").lower()).strip()
        if t_norm:
            titles.add(t_norm)
        if r["story_fp"]:
            fps.add(str(r["story_fp"]))

    rows = q(
        """SELECT format, title, topic, article_id, slides_json, story_fp, atom_ids_json
             FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')
            ORDER BY id DESC LIMIT 420""",
        (account_id,),
    )
    for idx, r in enumerate(rows):
        rfmt = str(r["format"] or "reel")
        try:
            used_atoms = {int(value) for value in jload(r["atom_ids_json"], [])}
        except (TypeError, ValueError):
            used_atoms = set()
        if idx < 280 and len(used_atoms) >= 2:
            atom_sets.append(used_atoms)
        sl = jload(r["slides_json"], []) if r["slides_json"] else []
        if not r["story_fp"] and isinstance(sl, list) and sl:
            fps.add(_story_fingerprint(sl, str(r["title"] or ""), str(r["topic"] or ""), fmt=rfmt))
        if idx < 280 and isinstance(sl, list):
            sh = _text_shingles(sl, str(r["title"] or ""))
            if sh:
                shingle_sets.append((rfmt, sh))
        if r["article_id"] and len(recent_arts) < recent_cap:
            recent_arts.add(int(r["article_id"]))
    return fps, titles, recent_arts, shingle_sets, atom_sets


def recent_duplicate_of(account_id: int, post_id: int) -> dict[str, Any] | None:
    """Find an exact historical or recent near-duplicate before publishing."""
    candidate = q1(
        "SELECT id,title,slides_json,atom_ids_json,scheduled_at,story_fp,format FROM posts WHERE id=? AND account_id=?",
        (post_id, account_id),
    )
    if not candidate:
        return None
    title = str(candidate["title"] or "")
    norm_title = re.sub(r"\W+", " ", title.lower()).strip()
    slides = jload(candidate["slides_json"], [])
    fp = str(candidate["story_fp"] or "")
    try:
        atom_ids = {int(value) for value in jload(candidate["atom_ids_json"], [])}
    except (TypeError, ValueError):
        atom_ids = set()
    shingles = _text_shingles(slides if isinstance(slides, list) else [], title)

    # Exact title/fingerprint checks use the account's full retained history.
    # The old 45-day/240-row bound let a scheduled duplicate slip through when
    # a large backlog pushed its original copy outside the scan window.
    exact_rows = q(
        """SELECT id,title,story_fp FROM posts
            WHERE account_id=? AND id<>? AND status NOT IN ('failed','skipped')
              AND (status='published' OR scheduled_at<?
                   OR (scheduled_at=? AND id<?))""",
        (account_id, post_id,
         int(candidate["scheduled_at"] or now()),
         int(candidate["scheduled_at"] or now()), post_id),
    )
    for row in exact_rows:
        prev_title = str(row["title"] or "")
        prev_norm = re.sub(r"\W+", " ", prev_title.lower()).strip()
        if norm_title and len(norm_title) >= 20 and norm_title == prev_norm:
            return dict(row)
        if fp and str(row["story_fp"] or "") == fp:
            return dict(row)

    cutoff = now() - 45 * 86400
    rows = q(
        """SELECT id,status,title,slides_json,atom_ids_json,scheduled_at,published_at
             FROM posts
            WHERE account_id=? AND id<>? AND created_at>=?
              AND status NOT IN ('failed','skipped')
              AND (status='published' OR scheduled_at<?
                   OR (scheduled_at=? AND id<?))
            ORDER BY CASE WHEN status='published' THEN 0 ELSE 1 END,
                     scheduled_at ASC,id ASC LIMIT 240""",
        (account_id, post_id, cutoff,
         int(candidate["scheduled_at"] or now()),
         int(candidate["scheduled_at"] or now()), post_id),
    )
    for row in rows:
        prev_title = str(row["title"] or "")
        prev_norm = re.sub(r"\W+", " ", prev_title.lower()).strip()
        prev_slides = jload(row["slides_json"], [])
        prev_shingles = _text_shingles(
            prev_slides if isinstance(prev_slides, list) else [], prev_title
        )
        if len(shingles) >= 6 and len(prev_shingles) >= 6:
            union = len(shingles | prev_shingles)
            if union and len(shingles & prev_shingles) / union >= 0.75:
                return dict(row)
        try:
            prev_atoms = {int(value) for value in jload(row["atom_ids_json"], [])}
        except (TypeError, ValueError):
            prev_atoms = set()
        union_atoms = len(atom_ids | prev_atoms)
        if len(atom_ids & prev_atoms) >= 2 and union_atoms and len(atom_ids & prev_atoms) / union_atoms >= 0.75:
            return dict(row)
    return None


def build_post(account_id: int, brand: Brand, arm: dict[str, Any],
               scheduled_at: int) -> int | None:
    """Assemble one post: atoms → slides → caption → a row in `posts`.

    Enforces uniqueness against recent queued and published posts (`story_fp`,
    headline text, and recent article rotation) at a sustainable posting pace.

    Media is NOT rendered here. Rendering happens close to publish time.
    """
    topic = arm["topic"]
    fmt = arm["format"]
    hook_style = arm["hook_style"]

    seen_fps, seen_titles, recent_arts, seen_shingles, seen_atoms = _seen_fingerprints(account_id)
    used_ids: set[int] = set()
    excl_hooks: set[int] = set()
    chosen_data: dict[str, Any] | None = None

    for attempt in range(5):
        hook_atoms: list[dict[str, Any]] = []
        if hook_style in ("question", "anticipation"):
            candidates = atomizer.pick_atoms(
                account_id, kind="faq", topic=topic, count=6,
                exclude=excl_hooks, exclude_articles=recent_arts,
            ) or atomizer.pick_atoms(
                account_id, kind="faq", topic=topic, count=6, exclude=excl_hooks,
            )
            hook_atoms = [
                a for a in candidates
                if psych_hooks.is_source_question(str(a.get("text") or ""))
                and len(str(a.get("support") or "").split()) >= 5
            ][:1]
        elif hook_style == "myth":
            myths = atomizer.pick_atoms(
                account_id, kind="myth", topic=topic, count=8,
                exclude=excl_hooks, exclude_articles=recent_arts,
            ) or atomizer.pick_atoms(
                account_id, kind="myth", topic=topic, count=8, exclude=excl_hooks,
            )
            myth_seed = [a for a in myths if not str(a.get("text") or "").strip().endswith("?")][:1]
            source_article = myth_seed[0].get("article_id") if myth_seed else None
            if fmt == "carousel" and myth_seed:
                hook_atoms = myth_seed
            elif source_article:
                hook_atoms = atomizer.pick_atoms(
                    account_id, kind="hook", topic=topic, count=1,
                    article_id=int(source_article), exclude=excl_hooks,
                )
        elif fmt == "carousel":
            cover_kind = {
                "identity": "mistake",
                "specificity": "stat",
                "number": "stat",
                "plain": "tip",
            }.get(hook_style)
            if cover_kind:
                hook_atoms = atomizer.pick_atoms(
                    account_id, kind=cover_kind, topic=topic, count=1,
                    exclude=excl_hooks, exclude_articles=recent_arts,
                ) or atomizer.pick_atoms(
                    account_id, kind=cover_kind, topic=topic, count=1, exclude=excl_hooks,
                )
                if not hook_atoms and hook_style in ("specificity", "number"):
                    hook_atoms = atomizer.pick_atoms(
                        account_id, kind="tip", topic=topic, count=1,
                        exclude=excl_hooks, exclude_articles=recent_arts,
                    ) or atomizer.pick_atoms(
                        account_id, kind="tip", topic=topic, count=1, exclude=excl_hooks,
                    )
        if not hook_atoms and hook_style not in ("question", "anticipation", "myth"):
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
        atom_plan = (
            CAROUSEL_PLANS.get(hook_style, SLIDE_PLANS.get(fmt, []))
            if fmt == "carousel" else REEL_PLANS.get(hook_style, SLIDE_PLANS.get(fmt, []))
        )
        for kind in atom_plan:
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
            # Do not splice facts from a different article just to fill a
            # layout. Retry this post with a source that has enough material.
            if source_article:
                recent_arts.add(int(source_article))
            continue

        # Never call something a myth check unless the selected source actually
        # contains a myth atom. Record the honest plain treatment instead.
        if hook_style == "myth" and not any(a.get("kind") == "myth" for a in body_atoms):
            hook_style = "plain"
            bucket = int(arm.get("hour_bucket") or 0)
            fallback_id = ensure_arm(account_id, actual_topic, fmt, hook_style, bucket)
            fallback_row = q1("SELECT * FROM arms WHERE id=?", (fallback_id,))
            if fallback_row:
                arm = dict(fallback_row)

        if fmt == "carousel":
            body_atoms = _order_carousel_atoms(body_atoms, hook_style)[:3]
            if hook_style in ("question", "anticipation") and hook_atom.get("kind") == "faq":
                answer_text = str(hook_atom.get("support") or "").strip()
                answer_atom = {**hook_atom, "kind": "faq_answer", "text": answer_text, "support": ""}
                body_atoms = ([*body_atoms[:2], answer_atom] if hook_style == "anticipation"
                              else [answer_atom, *body_atoms[:2]])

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
                hook_style=hook_style,
                avoid=_recent_cover_lines(account_id),
            )
            if not slides:
                if source_article:
                    recent_arts.add(int(source_article))
                continue
        else:
            # A psychological style replaces the cover line with one built to
            # survive three seconds; the article's own headline drops to the
            # support line so the promise is still concrete. If the style
            # cannot produce a clean line, or the line fails the first-frame
            # gate, we keep the headline rather than ship something bent.
            cover_text = hook_atom["text"]
            cover_support = ("" if hook_atom.get("kind") == "faq"
                             else _clip(hook_atom.get("support", ""), 160))
            kicker_label = actual_topic.replace("_", " ")
            if fmt == "carousel":
                kicker_label = f"{CAROUSEL_STRATEGY_LABELS.get(hook_style, 'Clear takeaway')} · {kicker_label}"
                if hook_style == "number":
                    kicker_label = f"{len(body_atoms)} SOURCE POINTS · {kicker_label}"
            if hook_style in psych_hooks.styles() and hook_style != "plain":
                myth_available = (
                    hook_style != "myth" or hook_atom.get("kind") == "myth"
                    or any(a.get("kind") == "myth" for a in body_atoms)
                )
                if myth_available:
                    payoff_word = "step" if any(a.get("kind") in ("tip", "step") for a in body_atoms) else "detail"
                    built = psych_hooks.build(
                        hook_style, topic=actual_topic,
                        subject=(hook_atom["text"] if hook_style in ("question", "anticipation") else hook_atom["text"]),
                        n_points=max(2, len(body_atoms)),
                        payoff_word=payoff_word,
                        avoid=_recent_cover_lines(account_id),
                    )
                else:
                    built = None
                if built and psych_hooks.first_frame_ok(built)[0]:
                    cover_text = built
                    cover_support = ("" if hook_atom.get("kind") == "faq"
                                     else _clip(hook_atom["text"], 160))
                elif hook_style != "plain":
                    if hook_style in ("question", "anticipation"):
                        continue
                    cover_text = psych_hooks._source_line(str(hook_atom.get("text") or ""))
                    cover_support = ""

            if not psych_hooks.first_frame_ok(cover_text)[0]:
                if hook_style in ("question", "anticipation"):
                    continue
                cover_text = psych_hooks._source_line(str(hook_atom.get("text") or ""))
                cover_support = ""
            if not psych_hooks.first_frame_ok(cover_text)[0]:
                continue

            slides = [{
                "type": "cover",
                "text": cover_text,
                "kicker": kicker_label,
                "support": cover_support,
                "creative_strategy": hook_style,
                "promised_payoff_kind": (
                    "action" if any(a.get("kind") in ("tip", "step") for a in body_atoms)
                    else "detail"
                ),
            }]
            for i, atom in enumerate(body_atoms, start=1):
                slides.append({
                    "type": "quote" if atom["kind"] == "quote" else "body",
                    "text": atom["text"],
                    "support": atom.get("support", "")[:170],
                    "index": i if atom["kind"] not in ("quote", "faq") else 0,
                    "source_kind": atom.get("kind", ""),
                    "source_quality": float(atom.get("quality") or 0.0),
                    "creative_strategy": hook_style,
                    "label": {"myth": "myth", "mistake": "common mistake",
                              "stat": "by the numbers", "faq": "asked a lot",
                              "faq_answer": "the answer"}.get(atom["kind"], ""),
                })
            if fmt == "carousel":
                cta_head = (
                    f"Get {product['label']}"
                    if product and product.get("label")
                    else "Get the step-by-step guide"
                )
                slides.append({
                    "type": "cta",
                    "text": cta_head[:90],
                    "keyword": keyword,
                    "product": product,
                    "creative_strategy": hook_style,
                })

        if fmt in ("image", "story"):
            slides = slides[:1]

        cand_title = (slides[0]["text"] if fmt == "reel" and slides else hook_atom["text"])[:180]
        is_dupe, fp = _is_near_duplicate(
            slides, cand_title, actual_topic, seen_fps, seen_titles, seen_shingles,
            fmt=fmt, cand_atom_ids=attempt_ids, seen_atom_sets=seen_atoms,
        )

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
        points = [s["text"] for s in slides[1:] if s.get("text")]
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

    visible_parts = [str(copy.get("caption") or "")]
    for s in slides:
        for k in ("text", "support", "voiceover"):
            if s.get(k):
                visible_parts.append(str(s.get(k)))
    claim_flags = captions.content_review_flags("\n".join(visible_parts))
    creative_flags = (
        virality.editorial_issues(slides, str(copy.get("caption") or ""))
        if fmt == "reel" else []
    )
    review_note = ""
    if claim_flags:
        review_note = "Health or results wording needs a source check: " + ", ".join(claim_flags[:4])
    elif creative_flags:
        review_note = "Content quality check: " + " ".join(creative_flags[:3])

    is_trial = should_trial(account_id, arm, fmt)

    # Judge the post before it takes a slot. On an account posting several
    # times a day this is not housekeeping: Instagram learns what to expect
    # from an account out of what it shows, so a weak post costs reach on the
    # next one too. Repair first, and only refuse what cannot be repaired.
    pred = _grade_and_repair(
        slides, caption=copy["caption"], hook_style=hook_style, topic=topic,
        fmt=fmt, cta_keyword=keyword, account_id=account_id,
    )
    if pred.score < _floor(account_id):
        w = pred.weakest
        log_event(
            f"held back a {fmt} on {topic} — {virality.verdict(pred)}",
            level="warn", scope="strategy", account_id=account_id,
        )
        atomizer.mark_used(sorted(used_ids))
        return None

    # The arm named a style before a word was written. Record the style the
    # opening frame actually turned out to be, not the one that was ordered:
    # the learner credits this label, and choose_archetype picks the visual
    # world from it, so a `number` hook holding no number is charged to the
    # wrong arm and sent to a template built to show a figure it hasn't got.
    shown_hook = str((slides[0].get("text") if slides else "") or "")
    honest_hook = psych_hooks.honest_style(hook_style, shown_hook)
    if honest_hook != hook_style:
        log_event(
            f"filed this one as {honest_hook}, not {hook_style}: the opening "
            f"never delivered {hook_style}",
            scope="strategy", account_id=account_id,
        )
        hook_style = honest_hook

    try:
        post_id = ex(
            """INSERT INTO posts(account_id,arm_id,article_id,format,topic,hook_style,
                   title,caption,hashtags_json,slides_json,media_json,atom_ids_json,
                   cta_keyword,status,scheduled_at,created_at,is_trial,story_fp,
                   written_offline)
               VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,'planned',?,?,?,?,?)""",
            (
                account_id, arm["id"], hook_atom.get("article_id"), fmt, topic,
                hook_style, post_title, copy["caption"], jdump(copy["hashtags"]),
                jdump(slides), jdump(sorted(used_ids)), keyword,
                scheduled_at, now(), 1 if is_trial else 0, fp,
                # The storyteller tags what it writes; anything untagged came
                # from the offline templates, which is the distinction the
                # dashboard needs to show.
                0 if any(s.get("written_by") == "llm" for s in slides) else 1,
            ),
        )
        ex("""UPDATE posts SET virality_json=?, virality_score=?,
                  series_id=NULL, series_episode=0, review_note=? WHERE id=?""",
           (jdump(pred.to_json()), pred.score, review_note, post_id))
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

    has_final_answer = any(s.get("source_kind") == "faq_answer" for s in slides[1:])
    broken_promise = (
        any("best point is last" in w.issue for w in pred.weaknesses)
        and not (hook_style == "anticipation" and has_final_answer)
    )
    # Not when the model wrote it. This reorder assumes the body beats are
    # interchangeable facts, which is true of a stitched script and false of an
    # authored one: moving the "best" beat to the end of a four-beat arc puts
    # the closing ask in the middle and leaves the turn to land after it. That
    # is what it did - a Reel opened on the alarm, stated the point, asked for
    # the comment, and then explained why. The LLM path also gives every beat
    # the same source_quality, so `best` is decided by a tie-breaker on digits
    # and word count: it is not even choosing well.
    written_by_model = any(s.get("written_by") == "llm" for s in slides)
    if broken_promise and len(slides) > 2 and not written_by_model:
        body = slides[1:]
        promised_action = bool(slides[0].get("promised_payoff_kind") == "action")
        # Prefer the extractor's source quality signal; use concreteness only
        # as a tie-breaker when older atoms have no quality metadata.
        def weight(s: dict[str, Any]) -> tuple[float, int, int]:
            txt = str(s.get("body") or s.get("text") or "")
            try:
                quality = float(s.get("source_quality") or 0.0)
            except (TypeError, ValueError):
                quality = 0.0
            return quality, int(bool(re.search(r"\d", txt))), len(txt.split())

        candidates = [i for i, s in enumerate(body)
                      if not promised_action or s.get("source_kind") in ("tip", "step")]
        best = max(candidates or list(range(len(body))), key=lambda i: weight(body[i]))
        if best != len(body) - 1:
            body.append(body.pop(best))
            slides[1:] = body
            pred = virality.predict(
                slides, caption=caption, hook_style=hook_style, topic=topic,
                fmt=fmt, cta_keyword=cta_keyword, series=series,
                account_id=account_id,
            )
    return pred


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
                 scheduled_at: int, *, format_override: str | None = None) -> int | None:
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
    new_fmt = format_override or flip.get(original["format"], "reel")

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
    claim_flags = captions.content_review_flags(
        "\n".join((jdump(slides), str(copy["caption"])))
    )
    if claim_flags:
        review_note = "Health or results wording needs a source check: " + ", ".join(claim_flags[:4])
    elif copy.get("scrubbed"):
        review_note = "Caption wording was changed by a brand rule; review before publishing."
    else:
        review_note = ""

    recycle_title = hook_atom["text"][:180]
    recycle_fp = _story_fingerprint(slides, recycle_title, topic, fmt=new_fmt)
    prior_same_format = q(
        """SELECT id,title,story_fp FROM posts
            WHERE account_id=? AND format=? AND status NOT IN ('failed','skipped')""",
        (account_id, new_fmt),
    )
    recycle_norm = re.sub(r"\W+", " ", recycle_title.lower()).strip()
    for prior in prior_same_format:
        prior_norm = re.sub(r"\W+", " ", str(prior["title"] or "").lower()).strip()
        if (recycle_norm and recycle_norm == prior_norm) or str(prior["story_fp"] or "") == recycle_fp:
            log_event(
                f"skipped recycled {new_fmt}: it repeats post {prior['id']} ({recycle_title[:50]})",
                level="warn", scope="strategy", account_id=account_id,
            )
            return None

    try:
        post_id = ex(
            """INSERT INTO posts(account_id,arm_id,article_id,format,topic,hook_style,
                   title,caption,hashtags_json,slides_json,media_json,atom_ids_json,
                   cta_keyword,status,scheduled_at,created_at,recycled_from,story_fp)
               VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,'planned',?,?,?,?)""",
            (account_id, arm_id, original.get("article_id"), new_fmt, topic, new_hook,
             recycle_title, copy["caption"], jdump(copy["hashtags"]),
             jdump(slides), jdump(atom_ids), keyword, scheduled_at, now(),
             int(original["id"]), recycle_fp),
        )
    except sqlite3.IntegrityError:
        log_event(
            f"skipped a recycled duplicate ({recycle_fp[:12]}…) — the database refused it",
            level="warn", scope="strategy", account_id=account_id,
        )
        return None
    if review_note:
        ex("UPDATE posts SET review_note=? WHERE id=?", (review_note, post_id))

    log_event(
        f"recycled post {original['id']} ({original['format']}/{old_hook}) "
        f"→ {new_fmt}/{new_hook}",
        scope="strategy", account_id=account_id, post_id=post_id,
    )
    return post_id


def recycle_winners(account_id: int, brand: Brand, limit: int = 2) -> int:
    """Fill a missing scheduled slot with a winner, without adding extra posts."""
    account_row = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account_row or studio.studio_id(account_row):
        return 0
    account = dict(account_row)
    rate = min(MAX_POSTS_PER_DAY, max(0.25, float(account.get("posts_per_day") or MAX_POSTS_PER_DAY)))
    tz = _account_tz(account_id)
    from .. import flags
    story_enabled = (bool(account.get("autopilot")) or flags.autopilot())
    story_enabled = story_enabled and effective_capabilities(account).get("publish_story", False)

    pending = q1(
        """SELECT COUNT(*) n FROM posts
            WHERE account_id=? AND status NOT IN ('published','failed','skipped')
              AND scheduled_at > ?""",
        (account_id, now()),
    )
    queue_limit = max(1, int(rate * 3 + 0.999))
    queue_used = int(pending["n"] if pending else 0)
    if queue_used >= queue_limit:
        return 0
    limit = min(limit, queue_limit - queue_used)

    counts_by_day = _scheduled_format_counts(account_id, tz)
    holes: list[tuple[int, str]] = []
    for slot in next_slots(account_id, days=4, per_day=rate):
        day = dt.datetime.fromtimestamp(slot, tz=tz).date()
        counts = counts_by_day.get(day, {})
        remaining = _remaining_daily_targets(
            day, rate, story_enabled=story_enabled, existing=counts,
        )
        fmt = next((name for name in ("reel", "carousel")
                    if remaining.get(name, 0) > 0), "")
        if fmt:
            holes.append((slot, fmt))
    if not holes:
        return 0

    candidates = recycle_candidates(account_id, limit=max(1, min(limit, len(holes))))
    created = 0
    for (slot, fmt), original in zip(holes, candidates):
        if recycle_post(account_id, brand, original, slot, format_override=fmt):
            created += 1
            counts = counts_by_day.setdefault(dt.datetime.fromtimestamp(slot, tz=tz).date(), {})
            counts[fmt] = int(counts.get(fmt, 0)) + 1
    return created


def _scheduled_format_counts(account_id: int, tz: dt.tzinfo) -> dict[dt.date, dict[str, int]]:
    """Count live and scheduled content by its account-local publishing date."""
    counts_by_day: dict[dt.date, dict[str, int]] = {}
    for row in q(
        """SELECT format,status,scheduled_at,published_at FROM posts
            WHERE account_id=? AND status NOT IN ('failed','skipped')""",
        (account_id,),
    ):
        ts = int(row["published_at"] or 0) if row["status"] == "published" else int(row["scheduled_at"] or 0)
        if ts <= 0:
            continue
        local_day = dt.datetime.fromtimestamp(ts, tz=tz).date()
        counts = counts_by_day.setdefault(local_day, {})
        fmt = str(row["format"] or "")
        counts[fmt] = counts.get(fmt, 0) + 1
    return counts_by_day


def _story_enabled_for(account: dict[str, Any]) -> bool:
    from .. import flags
    return (bool(account.get("autopilot")) or flags.autopilot()) and bool(
        effective_capabilities(account).get("publish_story", False)
    )


def _remaining_daily_targets(day: dt.date, rate: float, *, story_enabled: bool,
                             existing: dict[str, int]) -> dict[str, int]:
    """Return remaining Reel/Carousel quotas while keeping the total at the daily cap."""
    desired = _daily_format_targets(day, rate, story_enabled=story_enabled)
    remaining = {fmt: max(0, target - int(existing.get(fmt, 0)))
                 for fmt, target in desired.items()}
    cap = max(1, min(MAX_POSTS_PER_DAY, int(float(rate) + 0.999)))
    open_slots = max(0, cap - sum(int(count) for count in existing.values()))
    # Preserve the planned Wednesday/Friday test slot, then spend remaining
    # capacity on Reels. Stories already queued or published count toward cap.
    for fmt in ("carousel", "reel"):
        allowed = min(remaining.get(fmt, 0), open_slots)
        remaining[fmt] = allowed
        open_slots -= allowed
    return remaining


def _daily_format_targets(day: dt.date, rate: float, *, story_enabled: bool) -> dict[str, int]:
    """Four Reels daily, one companion Story, and a Carousel on Wed/Fri."""
    cap = max(1, min(MAX_POSTS_PER_DAY, int(float(rate) + 0.999)))
    reserve_story = 1 if story_enabled and cap >= 2 else 0
    main_slots = max(0, cap - reserve_story)
    # The Wednesday/Friday carousel used to need main_slots >= 5, which means
    # posts_per_day >= 6 once a Story is reserved. The account runs at 2.0, so
    # that test was never once true and not one carousel has been planned since
    # the gate went in.
    #
    # _remaining_daily_targets fills carousel before reel precisely because this
    # is the test slot: it is how the account learns whether the format works at
    # all. One main slot is enough to spend on it, and on those two days that is
    # what the slot is for - the Reels have the other five.
    carousel = int(day.weekday() in (2, 4) and main_slots >= 1)
    reels = min(4, max(0, main_slots - carousel))
    return {"reel": reels, "carousel": carousel}


def plan_ahead(account_id: int, brand: Brand, days: int = 3,
               per_day: float | None = None) -> int:
    """Top up the next days to four Reels and the Wednesday/Friday test slot."""
    account_row = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account_row or studio.studio_id(account_row):
        return 0
    account = dict(account_row)
    rate = per_day if per_day is not None else float(account.get("posts_per_day") or MAX_POSTS_PER_DAY)
    rate = min(MAX_POSTS_PER_DAY, max(0.25, float(rate)))

    story_enabled = _story_enabled_for(account)

    tz = _account_tz(account_id)
    today = dt.datetime.now(tz).date()
    targets_by_day = {
        day: _daily_format_targets(day, rate, story_enabled=story_enabled)
        for day in (today + dt.timedelta(days=offset) for offset in range(max(1, int(days))))
    }
    target_main = sum(sum(targets.values()) for targets in targets_by_day.values())
    pending = q1(
        """SELECT COUNT(*) n FROM posts
            WHERE account_id=? AND status NOT IN ('published','failed','skipped')
              AND format!='story' AND scheduled_at > ?""",
        (account_id, now()),
    )
    already = int(pending["n"]) if pending else 0
    if already >= target_main:
        return 0

    counts_by_day = _scheduled_format_counts(account_id, tz)

    topics = active_topics(account_id)
    created = 0
    for slot in next_slots(account_id, days=days, per_day=rate):
        local_day = dt.datetime.fromtimestamp(slot, tz=tz).date()
        targets = targets_by_day.get(local_day)
        if not targets:
            continue
        counts = counts_by_day.setdefault(local_day, {})
        remaining = _remaining_daily_targets(
            local_day, rate, story_enabled=story_enabled, existing=counts,
        )
        fmt = next((name for name in ("reel", "carousel")
                    if remaining.get(name, 0) > 0), "")
        if not fmt or already + created >= target_main:
            continue
        bucket = hour_bucket(dt.datetime.fromtimestamp(slot, tz=tz).hour)
        arm = sample_arm(account_id, topics, [fmt], bucket, brand=brand)
        if build_post(account_id, brand, arm, slot):
            created += 1
            counts[fmt] = int(counts.get(fmt, 0)) + 1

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
    until_ts: int | None = None,
) -> dict[str, Any]:
    """Queue up to `count` unique posts (`reel`, `carousel`, or `mixed`) with zero dupes."""
    span_days = max(1, min(31, int(days)))
    requested_target = max(1, min(MAX_POSTS_PER_DAY * span_days, int(count)))
    acct = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    account = dict(acct) if acct else {}
    acct_rate = min(MAX_POSTS_PER_DAY, max(0.25, float(account.get("posts_per_day") or MAX_POSTS_PER_DAY)))
    story_enabled = _story_enabled_for(account)
    # Manual batches, the automatic planner and recycled posts all share the
    # same rolling three-day buffer. Repeated clicks cannot grow months of stale content.
    queue_limit = max(1, int(acct_rate * 3 + 0.999))
    pending = q1(
        """SELECT COUNT(*) n FROM posts
            WHERE account_id=? AND status NOT IN ('published','failed','skipped')
              AND scheduled_at > ?""",
        (account_id, now()),
    )
    queued_before = int(pending["n"]) if pending else 0
    queue_target = min(requested_target, max(0, queue_limit - queued_before))
    if studio.is_studio_account(account_id):
        queue_target = 0          # its Reels come from the game studio, never from the writer
    target = queue_target
    if target <= 0:
        return {
            "requested": requested_target,
            "created": 0,
            "skipped_dupes": 0,
            "formats": {},
            "strategies": [],
            "post_ids": [],
            "queue_full": True,
            "queued": queued_before,
            "queue_limit": queue_limit,
        }
    topics = active_topics(account_id) or ["nutrition"]
    slots = next_slots(account_id, days=span_days, per_day=acct_rate)
    if until_ts:
        slots = [s for s in slots if s <= int(until_ts)]

    tz = _account_tz(account_id)
    post_ids: list[int] = []
    formats_created: dict[str, int] = {}
    strategies_created: list[str] = []
    carousel_strategies_attempted: set[str] = set()
    carousel_test_topic = random.choice(topics) if mode == "carousel" else None
    counts_by_day = _scheduled_format_counts(account_id, tz)
    local_now = dt.datetime.now(tz)
    cooldown_until, _ = ratelimit.active_cooldown(account_id, "publish")
    earliest_ts = max(int(local_now.timestamp()) + 3600, cooldown_until + 600)
    start_day = _first_active_day(local_now, earliest_ts, tz)
    planned_by_day: dict[dt.date, dict[str, int]] = {}
    for offset in range(span_days):
        day = start_day + dt.timedelta(days=offset)
        targets = _remaining_daily_targets(
            day, acct_rate, story_enabled=story_enabled,
            existing=counts_by_day.get(day, {}),
        )
        if mode == "reel":
            targets = {"reel": min(4, targets.get("reel", 0)), "carousel": 0}
        elif mode == "carousel":
            targets = {"reel": 0, "carousel": targets.get("carousel", 0)}
        elif mode != "mixed":
            mode = "reel"
            targets = {"reel": min(4, targets.get("reel", 0)), "carousel": 0}
        planned_by_day[day] = {
            fmt: int(targets.get(fmt, 0)) for fmt in ("reel", "carousel")
        }
    schedule_room = sum(sum(x.values()) for x in planned_by_day.values())
    target = min(target, schedule_room)
    if target <= 0:
        return {
            "requested": requested_target,
            "created": 0,
            "skipped_dupes": 0,
            "formats": {},
            "strategies": [],
            "post_ids": [],
            "queue_full": False,
            "limited_by_schedule": True,
            "queued": queued_before,
            "queue_limit": queue_limit,
        }
    attempts = 0
    for idx, slot in enumerate(slots):
        if len(post_ids) >= target or attempts >= max(target * 3, target + 25):
            break
        day = dt.datetime.fromtimestamp(slot, tz=tz).date()
        remaining = planned_by_day.get(day, {})
        if mode == "carousel":
            fmt_for_slot = "carousel" if remaining.get("carousel", 0) > 0 else ""
        elif mode == "reel":
            fmt_for_slot = "reel" if remaining.get("reel", 0) > 0 else ""
        else:
            avail = [fmt for fmt in ("reel", "carousel") if remaining.get(fmt, 0) > 0]
            fmt_for_slot = max(
                avail,
                key=lambda fmt: (
                    -formats_created.get(fmt, 0),
                    remaining.get(fmt, 0),
                    1 if fmt == "reel" else 0,
                ),
                default="",
            )
        if not fmt_for_slot:
            continue
        attempts += 1
        bucket = hour_bucket(dt.datetime.fromtimestamp(slot, tz=tz).hour)
        fmts = [fmt_for_slot]
        if mode == "carousel":
            # Carousel batches are controlled comparisons: use distinct
            # treatments so their later saves/shares can be compared fairly.
            style_order = ("question", "specificity", "number", "identity",
                           "anticipation", "plain")
            arm = None
            for style in style_order:
                if style in carousel_strategies_attempted or style in strategies_created:
                    continue
                candidate = sample_arm(
                    account_id, topics, fmts, bucket,
                    preferred_hook=style, preferred_topic=carousel_test_topic,
                )
                if candidate["hook_style"] != style:
                    carousel_strategies_attempted.add(style)
                    continue
                carousel_strategies_attempted.add(style)
                arm = candidate
                break
            if arm is None:
                break
        else:
            arm = sample_arm(
                account_id, topics, fmts, bucket,
                preferred_topic=(topics[idx % len(topics)] if idx % 4 == 3 else None),
                brand=brand,
            )
        pid = build_post(account_id, brand, arm, slot)
        if not pid and mode != "carousel":
            # Rotate across alternative hooks & all topics so multi-week runs never stall.
            for t_off in range(len(topics)):
                alt_topic = topics[(idx + t_off) % len(topics)]
                for alt_hook in ("specificity", "identity", "myth", "number", "plain"):
                    cand_arm = sample_arm(
                        account_id, topics, fmts, bucket,
                        preferred_hook=alt_hook, preferred_topic=alt_topic,
                        brand=brand,
                    )
                    pid = build_post(account_id, brand, cand_arm, slot)
                    if pid:
                        arm = cand_arm
                        break
                if pid:
                    break
        if pid:
            post_ids.append(pid)
            f_used = arm["format"]
            formats_created[f_used] = formats_created.get(f_used, 0) + 1
            planned_by_day[day][f_used] -= 1
            if mode == "carousel":
                strategies_created.append(str(arm["hook_style"]))

    return {
        "requested": requested_target,
        "created": len(post_ids),
        "skipped_dupes": max(0, attempts - len(post_ids)),
        "formats": formats_created,
        "strategies": strategies_created,
        "post_ids": post_ids,
        "queue_full": False,
        "limited_by_queue": queue_target < requested_target,
        "limited_by_schedule": schedule_room < queue_target,
        "queued": queued_before + len(post_ids),
        "queue_limit": queue_limit,
    }
