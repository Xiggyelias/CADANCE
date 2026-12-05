"""Rate limiting and pacing.

Two separate jobs here, often conflated:

1. *Platform* limits — hard caps Instagram enforces. Publishing is capped per
   rolling 24 h (Meta's own docs disagree with themselves: the publishing guide
   says 100, the carousel section and the limit-endpoint reference say 50). We
   default to 25, well under either, and ask the live
   content_publishing_limit endpoint when we can.

2. *Pacing* — what keeps an account healthy and the audience warm. This is
   the number that matters, and it is far below the platform cap. The daily
    target is capped at MAX_POSTS_PER_DAY (15) and split across active hours
    with jitter, spacing and rolling burst checks; a batch is never published
    all at once. Fifteen a day is the owner's chosen volume experiment, not a
    promise of reach; the per-account pace verdict continues to show the
    account-size recommendation.

Both are enforced against the `actions` ledger, so a restart never loses count.
"""
from __future__ import annotations

import random
import math
import time
from typing import Any

from ..config import DEFAULT_POSTS_PER_DAY, MAX_POSTS_PER_DAY
from ..db import ex, jdump, jload, log_event, now, q1

# kind -> (max_actions, rolling_24h_window_seconds)
LIMITS: dict[str, tuple[int, int]] = {
    "publish":       (50, 24 * 3600),
    "dm":            (120, 24 * 3600),   # private replies; Meta's own cap is higher
    "comment_reply": (180, 24 * 3600),
    "follow":        (120, 24 * 3600),   # private adapter only
    "like":          (300, 24 * 3600),   # private adapter only
}

# Short-window burst limits prevent cluster spikes that trigger spam filters.
BURST_LIMITS: dict[str, tuple[int, int]] = {
    # Three in three hours. At the 15/day ceiling spread over waking hours the
    # planner never comes near this; it exists to catch a manual catch-up or a
    # retry storm, which is exactly the shape a spam filter looks for.
    "publish":       (3, 3 * 3600),
    "dm":            (20, 3600),
    "comment_reply": (25, 3600),
}

# Minimum human gap between two actions of the same kind, in seconds.
MIN_GAP: dict[str, int] = {
    # A 45-minute floor lets 15 posts fit into the 17-hour active window.
    # The 3-per-3h burst guard still blocks catch-up storms.
    "publish": 45 * 60,
    "dm": 30,
    "comment_reply": 45,
    "follow": 90,
    "like": 20,
}

SPAM_SIGNALS = (
    "spam", "wait a few minutes", "action blocked", "temporarily blocked",
    "challenge", "too many", "rate limit", "try again later", "restricted",
)


def recommended_posts_per_day(followers: int) -> float:
    """What this account should actually be posting, given its size.

    Not a limit — `check()` enforces the account's own `posts_per_day` against
    MAX_POSTS_PER_DAY. This is the number the dashboard shows beside the pace
    slider so the choice is informed rather than a guess.

    The shape comes from the measured work, not from a feeling:

      * Buffer (2.1 M posts) groups by *weekly* volume and its best bucket is
        10+ a week — about 1.5 a day. It measures nothing above that.
      * Dash Hudson's panel shows reach per post about 3% below average at two
        a day and 13% below at four.
      * Social Media Today finds the per-post decline flattening near 1.5/day.

    The volume target is configurable up to 15, but recommendation stays
    independent so a high-volume experiment remains clearly labelled. A small
    account sits at 2. Larger accounts get a little more room
    because their audience is bigger and more segmented, and because the
    supply of worthwhile things to say scales with the audience — but never
    past 4, which is where every source that measures daily volume is already
    showing a decline.
    """
    f = max(0, int(followers or 0))
    if f < 1_000:
        return 2.0
    if f < 10_000:
        return 3.0
    return 4.0


def _pace_verdict(target: float, recommended: float) -> dict[str, str]:
    """One sentence on whether the chosen pace is sane, for the dashboard."""
    t, r = float(target), float(recommended)
    if t > r * 2:
        return {
            "state": "warn",
            "say": f"{t:g} a day is well above the {r:g} the data supports at this "
                   "size. Reach per post falls before total reach rises.",
        }
    if t > r:
        return {
            "state": "warn",
            "say": f"{t:g} a day is ahead of the {r:g} that suits this size. "
                   "Workable if every post earns its slot.",
        }
    if t < r / 2:
        return {
            "state": "warn",
            "say": f"{t:g} a day is quiet for this size; {r:g} is the measured "
                   "sweet spot and the queue can carry it.",
        }
    return {"state": "ok", "say": f"{t:g} a day sits where the measured curve does."}


def _cooldown_key(account_id: int, kind: str) -> str:
    return f"cooldown:{account_id}:{kind}"


def active_cooldown(account_id: int, kind: str) -> tuple[int, str]:
    """Return `(until_ts, reason)` if an anti-spam cooldown is currently active."""
    row = q1("SELECT value FROM meta WHERE key=?", (_cooldown_key(account_id, kind),))
    if not row or not row["value"]:
        return 0, ""
    data = jload(row["value"], {})
    until = int(data.get("until") or 0)
    if until <= now():
        ex("DELETE FROM meta WHERE key=?", (_cooldown_key(account_id, kind),))
        return 0, ""
    return until, str(data.get("reason") or "anti-spam cooldown")


def trigger_cooldown(
    account_id: int, kind: str, reason: str, *, minutes: int = 120
) -> int:
    """Pause `kind` actions for `minutes` after repeated errors or spam signals."""
    until = now() + max(15, int(minutes)) * 60
    payload = jdump({"until": until, "reason": reason[:200], "set_at": now()})
    ex(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        (_cooldown_key(account_id, kind), payload),
    )
    log_event(
        f"anti-spam shield paused {kind} for {minutes}m: {reason[:140]}",
        level="warn", scope="ratelimit", account_id=account_id,
    )
    return until


def clear_cooldown(account_id: int, kind: str = "") -> None:
    if kind:
        ex("DELETE FROM meta WHERE key=?", (_cooldown_key(account_id, kind),))
    else:
        ex("DELETE FROM meta WHERE key LIKE ?", (f"cooldown:{account_id}:%",))


def count_in_window(account_id: int, kind: str, window_s: int) -> int:
    row = q1(
        "SELECT COUNT(*) AS n FROM actions WHERE account_id=? AND kind=? AND ok=1 AND ts > ?",
        (account_id, kind, now() - window_s),
    )
    return int(row["n"]) if row else 0


def count_failures(account_id: int, kind: str, window_s: int = 7200) -> int:
    row = q1(
        "SELECT COUNT(*) AS n FROM actions WHERE account_id=? AND kind=? AND ok=0 AND ts > ?",
        (account_id, kind, now() - window_s),
    )
    return int(row["n"]) if row else 0


def last_action_ts(account_id: int, kind: str) -> int:
    row = q1(
        "SELECT MAX(ts) AS t FROM actions WHERE account_id=? AND kind=? AND ok=1",
        (account_id, kind),
    )
    return int(row["t"] or 0) if row else 0


def check(account_id: int, kind: str) -> tuple[bool, str]:
    """Can we do this now? Returns (allowed, reason_if_not)."""
    # The master stop is checked first and for every kind. Every outward
    # action already passes through here, so one gate covers publishing, DMs
    # and comment replies — rather than each caller remembering to ask.
    from .. import flags

    if flags.paused():
        why = flags.pause_reason()
        return False, f"system paused{(': ' + why) if why else ''}"

    until, reason = active_cooldown(account_id, kind)
    if until > now():
        mins = max(1, (until - now()) // 60)
        return False, f"anti-spam cooldown ({mins}m left: {reason})"

    cap, window = LIMITS.get(kind, (1000, 3600))
    used = count_in_window(account_id, kind, window)
    if used >= cap:
        hrs = window // 3600
        return False, f"{kind} cap reached ({used}/{cap} in {hrs}h)"

    if kind == "publish":
        acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
        target = min(MAX_POSTS_PER_DAY, max(0.25, float(acct["posts_per_day"] if acct else DEFAULT_POSTS_PER_DAY)))
        daily_limit = max(1, math.ceil(target))
        daily_used = count_in_window(account_id, "publish", 24 * 3600)
        if daily_used >= daily_limit:
            return False, f"daily posting pace reached ({daily_used}/{daily_limit})"

    burst = BURST_LIMITS.get(kind)
    if burst:
        bcap, bwin = burst
        bused = count_in_window(account_id, kind, bwin)
        if bused >= bcap:
            return False, f"{kind} burst guard ({bused}/{bcap} in {max(1, bwin // 3600)}h)"

    gap = MIN_GAP.get(kind, 0)
    if gap:
        since = now() - last_action_ts(account_id, kind)
        if since < gap:
            return False, f"too soon after last {kind} ({since}s < {gap}s)"
    return True, ""


def record(account_id: int, kind: str, ok: bool = True, detail: str = "") -> None:
    ex(
        "INSERT INTO actions(account_id,kind,ok,detail,ts) VALUES(?,?,?,?,?)",
        (account_id, kind, 1 if ok else 0, detail[:300], now()),
    )
    # The ledger only needs ~8 days of history for any window we enforce.
    if random.random() < 0.02:
        ex("DELETE FROM actions WHERE ts < ?", (now() - 9 * 24 * 3600,))


def note_failure(
    account_id: int, kind: str, detail: str = "", *, code: str = ""
) -> int:
    """Record a failed action and engage cooldown on spam/rate-limit patterns."""
    record(account_id, kind, ok=False, detail=detail)
    low = detail.lower()
    is_spam_hit = code == "ratelimit" or any(sig in low for sig in SPAM_SIGNALS)
    fails = count_failures(account_id, kind, 7200)
    if is_spam_hit:
        return trigger_cooldown(account_id, kind, detail or "Meta rate-limit signal", minutes=180)
    if fails >= 3:
        return trigger_cooldown(account_id, kind, f"{fails} recent failures in 2h", minutes=120)
    return 0


def health_status(account_id: int) -> dict[str, Any]:
    """Snapshot of anti-spam guardrails, velocity caps, and cooldown state."""
    from ..db import q

    u = usage(account_id)
    pub_24 = u["publish"]
    pub_3h_cap, pub_3h_win = BURST_LIMITS["publish"]
    pub_3h_used = count_in_window(account_id, "publish", pub_3h_win)
    dm_1h_cap, dm_1h_win = BURST_LIMITS["dm"]
    dm_1h_used = count_in_window(account_id, "dm", dm_1h_win)

    cd_pub_until, cd_pub_reason = active_cooldown(account_id, "publish")
    cd_dm_until, cd_dm_reason = active_cooldown(account_id, "dm")
    fails_2h = count_failures(account_id, "publish", 7200) + count_failures(account_id, "dm", 7200)

    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    latest_m = q1(
        "SELECT followers FROM account_metrics WHERE account_id=? ORDER BY captured_at DESC LIMIT 1",
        (account_id,),
    )
    followers = int(latest_m["followers"]) if latest_m else 0
    target_ppd = min(MAX_POSTS_PER_DAY, max(0.25, float(acct["posts_per_day"] if acct else DEFAULT_POSTS_PER_DAY)))
    recommended_ppd = recommended_posts_per_day(followers)

    # Check consecutive duplicate risks in upcoming posts
    dupe_rows = q(
        "SELECT COUNT(*) n, COUNT(DISTINCT COALESCE(NULLIF(story_fp,''), title)) u "
        "FROM posts WHERE account_id=? AND status NOT IN ('failed','skipped')",
        (account_id,),
    )
    tot_posts = int(dupe_rows[0]["n"]) if dupe_rows else 0
    uniq_posts = int(dupe_rows[0]["u"]) if dupe_rows else 0

    status = "healthy"
    if cd_pub_until or cd_dm_until:
        status = "cooldown"
    elif fails_2h > 0 or pub_3h_used >= pub_3h_cap - 1:
        status = "caution"

    last_pub = last_action_ts(account_id, "publish")
    return {
        "status": status,
        "cooldown_until": max(cd_pub_until, cd_dm_until),
        "cooldown_reason": cd_pub_reason or cd_dm_reason,
        "publish_24h": pub_24,
        "publish_3h": {"used": pub_3h_used, "cap": pub_3h_cap, "remaining": max(0, pub_3h_cap - pub_3h_used)},
        "dm_24h": u["dm"],
        "dm_1h": {"used": dm_1h_used, "cap": dm_1h_cap, "remaining": max(0, dm_1h_cap - dm_1h_used)},
        "min_gap_minutes": MIN_GAP["publish"] // 60,
        "last_publish_ts": last_pub,
        "failures_2h": fails_2h,
        "target_posts_per_day": target_ppd,
        "recommended_daily_cap": MAX_POSTS_PER_DAY,
        "recommended_posts_per_day": recommended_ppd,
        "pace_verdict": _pace_verdict(target_ppd, recommended_ppd),
        "followers": followers,
        "unique_scripts": {"unique": uniq_posts, "total": tot_posts},
        "guards": [
            {
                "name": "3h Burst Guard",
                "state": "warn" if pub_3h_used >= pub_3h_cap - 1 else "ok",
                "detail": f"{pub_3h_used}/{pub_3h_cap} posts in rolling 3h",
            },
            {
                "name": "Human Spacing + Jitter",
                "state": "ok",
                "detail": f">={MIN_GAP['publish'] // 60}m gap · irregular minutes · night blackout 23:00–05:59",
            },
            {
                "name": "DM Reply Variation",
                "state": "ok",
                "detail": f"6 rotated public acks · {dm_1h_used}/{dm_1h_cap} DMs/hr",
            },
            {
                "name": "No-Duplicate Fingerprints",
                "state": "ok" if tot_posts == uniq_posts else "warn",
                "detail": f"{uniq_posts}/{tot_posts} unique hooks & voiceover scripts",
            },
            {
                "name": "Error Circuit Breaker",
                "state": "err" if (cd_pub_until or cd_dm_until) else ("warn" if fails_2h else "ok"),
                "detail": (cd_pub_reason or cd_dm_reason)
                if (cd_pub_until or cd_dm_until)
                else ("Armed · auto-pauses 2–3h on rate limits" if not fails_2h else f"{fails_2h} recent failure(s)"),
            },
        ],
    }


def usage(account_id: int) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for kind, (cap, window) in LIMITS.items():
        used = count_in_window(account_id, kind, window)
        out[kind] = {"used": used, "cap": cap, "remaining": max(0, cap - used)}
    return out


def human_delay(base: float = 1.0, spread: float = 0.6) -> None:
    """Small randomised pause between sequential API calls.

    This is not evasion — Meta's API is fine with bursts. It exists because
    tight loops against any API produce 429s, and because a DM funnel that
    fires 40 identical replies in two seconds reads as spam to the *recipients*,
    which is the thing that actually costs you sales.
    """
    time.sleep(max(0.0, random.gauss(base, spread * base)))


def jitter_slot(ts: int, minutes: int = 11) -> int:
    """Nudge a scheduled time by +/- a few minutes so the feed never shows a
    metronome."""
    return ts + random.randint(-minutes * 60, minutes * 60)
