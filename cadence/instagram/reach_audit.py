"""Tell a reach restriction apart from a bad creative.

Views falling from ~1000 to ~2 is a cliff, and a cliff has a different cause
from a slide. A weak opening frame loses viewers *after* Instagram has shown
the Reel to people — reach stays roughly flat while watch time and skip rate
go bad. A distribution restriction loses the viewers *before* that: reach
itself collapses, and the people who do still see it behave normally.

The metric that separates them is reach broken down by ``follow_type``.
Instagram's recommendation surfaces (Reels tab, Explore, suggested) are what
carry a small account past its own followers. When non-follower reach goes to
roughly nothing while follower reach holds, the account is not being
recommended any more, and no redesign of the creative will undo that.

Nothing here publishes, writes, or changes a setting; it only reads.
"""
from __future__ import annotations

import datetime as dt
import statistics
from dataclasses import dataclass, field
from typing import Any

from ..db import q, q1
from . import for_account


@dataclass
class PostReach:
    post_id: int
    media_id: str
    published_at: int
    format: str
    title: str
    reach: int = 0
    views: int = 0
    watch_s: float = 0.0
    skip_rate: float | None = None
    follower_reach: int = 0
    nonfollower_reach: int = 0
    breakdown_ok: bool = False

    @property
    def when(self) -> str:
        return dt.datetime.fromtimestamp(self.published_at).strftime("%Y-%m-%d %H:%M")

    @property
    def nonfollower_share(self) -> float | None:
        if not self.breakdown_ok or self.reach <= 0:
            return None
        return self.nonfollower_reach / float(self.reach)


@dataclass
class Audit:
    handle: str = ""
    followers: int = 0
    posts: list[PostReach] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    verdict: str = ""
    confidence: str = ""


def _reach_by_follow_type(adapter: Any, media_id: str) -> tuple[int, int, bool]:
    """Reach split into followers and non-followers.

    Returns (follower, non_follower, usable). ``usable`` is False when the
    breakdown is not available for this media — older posts, some formats, and
    accounts below Instagram's reporting threshold all return nothing, and an
    absent number must not be read as a zero.
    """
    try:
        data = adapter.get(
            f"{media_id}/insights", metric="reach", breakdown="follow_type"
        )
    except Exception:
        return 0, 0, False

    for item in data.get("data", []):
        if item.get("name") != "reach":
            continue
        total = item.get("total_value") or {}
        results = total.get("breakdowns") or []
        for bd in results:
            follower = nonfollower = 0
            seen = False
            for entry in bd.get("results") or []:
                dims = [str(d).lower() for d in (entry.get("dimension_values") or [])]
                val = int(entry.get("value") or 0)
                if not dims:
                    continue
                seen = True
                if "follower" in dims[0] and "non" not in dims[0]:
                    follower = val
                else:
                    nonfollower = val
            if seen:
                return follower, nonfollower, True
    return 0, 0, False


def audit(account_id: int, limit: int = 25) -> Audit:
    """Read the last `limit` published posts and say what the numbers mean."""
    acct = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acct:
        return Audit(verdict="no such account", confidence="n/a")

    out = Audit(handle=str(acct["handle"] or ""))
    rows = q(
        """SELECT id, ig_media_id, published_at, format, title FROM posts
            WHERE account_id=? AND status='published' AND ig_media_id IS NOT NULL
              AND ig_media_id != ''
            ORDER BY published_at DESC LIMIT ?""",
        (account_id, int(limit)),
    )
    if not rows:
        out.verdict = "nothing published yet, so there is no reach to read"
        out.confidence = "n/a"
        return out

    adapter = for_account(dict(acct))
    try:
        out.followers = int(adapter.verify().followers or 0)
    except Exception as exc:
        out.notes.append(f"could not read the profile: {exc}")

    for row in rows:
        pr = PostReach(
            post_id=int(row["id"]),
            media_id=str(row["ig_media_id"]),
            published_at=int(row["published_at"] or 0),
            format=str(row["format"] or ""),
            title=str(row["title"] or "")[:60],
        )
        try:
            ins = adapter.insights(pr.media_id)
            pr.reach = int(ins.reach or 0)
            pr.views = int(ins.plays or 0)
            pr.watch_s = float(ins.watch_s or 0.0)
            pr.skip_rate = ins.skip_rate
        except Exception as exc:
            out.notes.append(f"post {pr.post_id}: insights unavailable ({exc})")
        pr.follower_reach, pr.nonfollower_reach, pr.breakdown_ok = _reach_by_follow_type(
            adapter, pr.media_id
        )
        out.posts.append(pr)

    _interpret(out)
    return out


def _interpret(out: Audit) -> None:
    """Turn the numbers into a verdict, and say how sure it is."""
    posts = [p for p in out.posts if p.published_at]
    posts.sort(key=lambda p: p.published_at)
    if len(posts) < 4:
        out.verdict = "too few published posts to read a trend"
        out.confidence = "low"
        return

    reaches = [p.reach for p in posts]
    half = max(2, len(reaches) // 3)
    early = [r for r in reaches[:half] if r > 0]
    late = reaches[-half:]
    early_med = statistics.median(early) if early else 0
    late_med = statistics.median(late) if late else 0

    # How non-follower reach is doing is the question that matters.
    rated = [p for p in posts if p.breakdown_ok]
    nf_recent = [p.nonfollower_share for p in rated[-half:]
                 if p.nonfollower_share is not None]
    nf_share = statistics.median(nf_recent) if nf_recent else None

    watched = [p for p in posts[-half:] if p.watch_s > 0]
    avg_watch = statistics.median([p.watch_s for p in watched]) if watched else 0.0
    skips = [p.skip_rate for p in posts[-half:] if p.skip_rate is not None]
    avg_skip = statistics.median(skips) if skips else None

    out.notes.append(
        f"median reach: {early_med:.0f} over the earliest {len(early) or 0} post(s) "
        f"→ {late_med:.0f} over the latest {len(late)}"
    )
    if nf_share is not None:
        out.notes.append(f"non-follower share of reach, recent posts: {nf_share * 100:.0f}%")
    else:
        out.notes.append(
            "Instagram returned no follower/non-follower breakdown — common on small "
            "accounts; the restriction test below could not run"
        )
    if avg_watch:
        out.notes.append(f"median watch time, recent posts: {avg_watch:.1f}s")
    if avg_skip is not None:
        out.notes.append(f"median skip rate, recent posts: {avg_skip * 100:.0f}%")

    collapsed = early_med > 0 and late_med <= max(2.0, early_med * 0.1)

    if collapsed and nf_share is not None and nf_share < 0.10:
        out.verdict = (
            "Reach is restricted. Instagram has effectively stopped recommending this "
            "account: reach fell off a cliff and almost none of what is left comes from "
            "non-followers. Redesigning the creative will not recover these views — the "
            "posts are not being shown in the first place."
        )
        out.confidence = "high"
    elif collapsed and nf_share is None:
        out.verdict = (
            "Reach collapsed, and the follower breakdown is unavailable so the cause is "
            "not confirmed from the API alone. A fall this steep is far more typical of "
            "a distribution restriction than of a weak creative. Check Account Status in "
            "the Instagram app (Settings → Account → Account Status) before investing in "
            "a redesign."
        )
        out.confidence = "medium"
    elif collapsed:
        out.verdict = (
            "Reach collapsed while non-followers are still being reached, which does not "
            "fit a restriction. Look at posting volume and at whether recent posts are "
            "much weaker than the earlier ones."
        )
        out.confidence = "medium"
    elif avg_skip is not None and avg_skip > 0.75:
        out.verdict = (
            "Reach is intact but viewers are leaving immediately. This is a creative "
            "problem, and the opening frame is the place to fix it."
        )
        out.confidence = "high"
    else:
        out.verdict = "No restriction signature in the data; reach looks ordinary."
        out.confidence = "medium"


def render(out: Audit) -> str:
    """Format an audit for the terminal."""
    lines: list[str] = []
    lines.append("")
    lines.append(f"  Reach audit — @{out.handle} · {out.followers} followers")
    lines.append("  " + "─" * 62)
    if not out.posts:
        lines.append(f"  {out.verdict}")
        lines.append("")
        return "\n".join(lines)

    lines.append(f"  {'when':17} {'fmt':9} {'reach':>7} {'views':>7} {'non-flw':>8}  title")
    for p in sorted(out.posts, key=lambda x: x.published_at):
        share = p.nonfollower_share
        nf = f"{share * 100:.0f}%" if share is not None else "  —"
        lines.append(
            f"  {p.when:17} {p.format:9} {p.reach:>7} {p.views:>7} {nf:>8}  {p.title}"
        )

    lines.append("")
    for note in out.notes:
        lines.append(f"  · {note}")
    lines.append("")
    lines.append(f"  VERDICT ({out.confidence} confidence)")
    for chunk in _wrap(out.verdict, 66):
        lines.append(f"    {chunk}")
    lines.append("")
    return "\n".join(lines)


def _wrap(text: str, width: int) -> list[str]:
    words = str(text).split()
    out: list[str] = []
    cur = ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out
