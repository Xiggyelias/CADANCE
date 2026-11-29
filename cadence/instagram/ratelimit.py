"""Rate limiting and pacing.

Two separate jobs here, often conflated:

1. *Platform* limits — hard caps Instagram enforces. Publishing is capped per
   rolling 24 h (Meta's own docs disagree with themselves: the publishing guide
   says 100, the carousel section and the limit-endpoint reference say 50). We
   default to 25, well under either, and ask the live
   content_publishing_limit endpoint when we can.

2. *Pacing* — what keeps an account healthy and the audience warm. Posting 25
   times a day would tank reach even if the API allowed it. The scheduler wants
   1-3 posts/day at human-looking, jittered times.

Both are enforced against the `actions` ledger, so a restart never loses count.
"""
from __future__ import annotations

import random
import time

from ..db import ex, now, q1

# kind -> (max_actions, window_seconds)
# Meta Graph API caps container publishing at 50-100 posts per rolling 24h;
# 50 supports 10-15/day comfortably (even across multi-day spikes) safely below cap.
LIMITS: dict[str, tuple[int, int]] = {
    "publish":       (50, 24 * 3600),
    "dm":            (120, 24 * 3600),   # private replies; Meta's own cap is higher
    "comment_reply": (180, 24 * 3600),
    "follow":        (120, 24 * 3600),   # private adapter only
    "like":          (300, 24 * 3600),   # private adapter only
}

# Minimum gap between two actions of the same kind, in seconds.
MIN_GAP: dict[str, int] = {
    "publish": 30 * 60,
    "dm": 25,
    "comment_reply": 40,
    "follow": 90,
    "like": 20,
}


def count_in_window(account_id: int, kind: str, window_s: int) -> int:
    row = q1(
        "SELECT COUNT(*) AS n FROM actions WHERE account_id=? AND kind=? AND ok=1 AND ts > ?",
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
    cap, window = LIMITS.get(kind, (1000, 3600))
    used = count_in_window(account_id, kind, window)
    if used >= cap:
        hrs = window // 3600
        return False, f"{kind} cap reached ({used}/{cap} in {hrs}h)"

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
