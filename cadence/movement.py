"""How much a number has moved, and over what.

The dashboard was showing "121 reach" and "38 followers" — true, and almost
useless. An account exists to grow, so the only question its owner is really
asking is *which way is this going*, and a bare total cannot answer it. Reach
on this account went 106 → 109 → 112 → 120 → 121 over five days. That is the
story, and none of it was on screen.

Three rules this module follows, because a growth figure is easy to make
flattering and that would be worse than showing nothing:

  * Compare like with like. `reach_28d` is itself a rolling 28-day window, so
    its change is "the window moved", not "121 new people". The label says so.
  * Never invent a baseline. With one reading there is no change to report —
    not zero, not "+0%". `None` means "not known yet" and the UI prints "—".
  * Say how old the comparison is. "+15 since Monday" is a different claim
    from "+15 in the last hour", and a figure with no window attached is
    the kind that quietly misleads.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .db import now, q, q1

DAY = 86400

# How far back a comparison may reach before it stops being "recent". A reading
# from three weeks ago is not a useful baseline for a 24-hour change, and
# silently stretching the window to find one is how a flat week becomes a
# "+40% day".
TOLERANCE = {24 * 3600: 10 * 3600, 7 * DAY: 3 * DAY, 28 * DAY: 10 * DAY}


@dataclass
class Move:
    """A measured change, or an honest absence of one."""

    value: int = 0
    change: int | None = None        # None = no baseline yet
    window_s: int = 0                # how far back the baseline actually is
    label: str = ""                  # "since yesterday", "this week"

    @property
    def direction(self) -> str:
        if self.change is None:
            return "unknown"
        if self.change > 0:
            return "up"
        if self.change < 0:
            return "down"
        return "flat"

    def to_json(self) -> dict[str, Any]:
        return {"value": self.value, "change": self.change,
                "window_s": self.window_s, "label": self.label,
                "direction": self.direction}


def _phrase(age_s: int) -> str:
    """Describe a gap the way a person would say it."""
    if age_s < 36 * 3600:
        return "since yesterday"
    days = round(age_s / DAY)
    if days <= 9:
        return f"in {days} days"
    weeks = round(age_s / (7 * DAY))
    return "last week" if weeks <= 1 else f"in {weeks} weeks"


def _baseline(rows: list[dict[str, Any]], column: str, target_age_s: int
              ) -> tuple[int, int] | None:
    """The reading closest to `target_age_s` ago, if one is close enough.

    Returns (value, actual_age_s), or None when the nearest reading is outside
    the tolerance for that window — a baseline dragged in from far outside the
    window it claims to describe is a wrong number, not a rough one.
    """
    if not rows:
        return None
    t = now()
    want = t - target_age_s
    tol = TOLERANCE.get(target_age_s, target_age_s // 2)

    best = min(rows, key=lambda r: abs(int(r["captured_at"]) - want))
    age = t - int(best["captured_at"])
    if abs(int(best["captured_at"]) - want) > tol:
        return None
    # A "baseline" newer than the window is just the current reading again.
    if age < target_age_s * 0.25:
        return None
    return int(best[column] or 0), age


def _move(rows: list[dict[str, Any]], column: str, current: int,
          windows: tuple[int, ...]) -> Move:
    """Pick the first window with a usable baseline, widest need first."""
    for w in windows:
        found = _baseline(rows, column, w)
        if found:
            base, age = found
            return Move(value=current, change=current - base,
                        window_s=age, label=_phrase(age))
    return Move(value=current, change=None, label="no history yet")


def account_movement(account_id: int) -> dict[str, Any]:
    """What has changed for this account, and over what period.

    Reads only `account_metrics`, which the `measure` job already fills, so
    this costs one query and no API call — it can safely run on every
    dashboard poll.
    """
    rows = [dict(r) for r in q(
        """SELECT captured_at, followers, reach_28d, media_count
             FROM account_metrics WHERE account_id=? AND captured_at > ?
            ORDER BY captured_at""",
        (account_id, now() - 60 * DAY),
    )]
    latest = rows[-1] if rows else {}

    followers = int(latest.get("followers") or 0)
    reach = int(latest.get("reach_28d") or 0)

    # Followers move slowly on a small account, so a 24-hour window is mostly
    # noise: ask for a week first and fall back only if that is all there is.
    f_move = _move(rows, "followers", followers, (7 * DAY, 24 * 3600))
    # Reach is sampled daily and drifts by a point or two between readings, so
    # "+1 since yesterday" is noise where "+21 this week" is the actual trend.
    # Prefer the week; fall back to the day only on a young account.
    r_move = _move(rows, "reach_28d", reach, (7 * DAY, 24 * 3600))

    plays = q1(
        """SELECT COALESCE(SUM((SELECT CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END FROM metrics m
                                 WHERE m.post_id=p.id
                                 ORDER BY m.captured_at DESC, m.id DESC LIMIT 1)),0) n
             FROM posts p
            WHERE p.account_id=? AND p.format='reel' AND p.status='published'""",
        (account_id,),
    )
    plays_now = int(plays["n"]) if plays else 0

    # Views published in the last seven days, as a stand-in for "new views":
    # cumulative plays have no stored history, and inventing one from the
    # current total would make every reading look like growth.
    recent = q1(
        """SELECT COALESCE(SUM((SELECT CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END FROM metrics m
                                 WHERE m.post_id=p.id
                                 ORDER BY m.captured_at DESC, m.id DESC LIMIT 1)),0) n
             FROM posts p
            WHERE p.account_id=? AND p.format='reel' AND p.status='published'
              AND p.published_at > ?""",
        (account_id, now() - 7 * DAY),
    )
    plays_recent = int(recent["n"]) if recent else 0

    return {
        "followers": f_move.to_json(),
        "reach_28d": {**r_move.to_json(),
                      "note": "a rolling 28-day window, so this is how the "
                              "window moved rather than new people"},
        "reel_plays": Move(value=plays_now,
                           change=plays_recent or None,
                           window_s=7 * DAY,
                           label="from posts in the last 7 days").to_json(),
        "readings": len(rows),
    }


def publishing_movement(account_id: int) -> dict[str, Any]:
    """Posts out this week against last week.

    The pace is the one thing fully under the system's control, so a drop is
    worth seeing immediately: it means the queue starved or publishing is
    failing, not that the audience lost interest.
    """
    t = now()
    this_week = q1(
        """SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='published'
             AND published_at > ?""", (account_id, t - 7 * DAY))
    last_week = q1(
        """SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='published'
             AND published_at > ? AND published_at <= ?""",
        (account_id, t - 14 * DAY, t - 7 * DAY))

    a = int(this_week["n"]) if this_week else 0
    b = int(last_week["n"]) if last_week else 0
    return Move(value=a, change=(a - b) if b else None,
                window_s=7 * DAY,
                label="vs the week before" if b else "first week").to_json()
