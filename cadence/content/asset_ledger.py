"""The asset ledger: persistent memory of every visual that has aired.

Why this exists
---------------
Reel visuals used to be chosen by rotating an in-memory pool and then sorting
it by brightness and query match. Two things made that recycle the same footage
forever:

1. the sort ran *after* the rotation, so the rotation had no effect at all —
   every Reel on a topic got the same clips in the same order; and
2. nothing was written down, so a fresh process had no idea what had already
   been used. Pools are small (a handful of clips per topic), so collisions
   were not unlucky, they were arithmetic.

This module is the missing memory. Selection asks it what has been seen, it
answers with counts and recency, and it records what gets placed. It also
stores a perceptual hash of each asset's first frame, so the *same picture*
re-fetched under a new provider id is still recognised as a repeat.

Nothing here raises: a ledger failure must never take down a render.
"""
from __future__ import annotations

import hashlib
import pathlib
import subprocess
import tempfile
from typing import Any, Iterable

from ..config import settings
from ..db import ex, log_event, now, q, q1

# Hamming distance under which two perceptual hashes are "the same picture".
# 64-bit aHash: 0 is identical, <=6 catches re-encodes, crops and colour grades
# while still telling two different kitchens apart.
PHASH_NEAR_DISTANCE = 6


# ── perceptual hashing ──────────────────────────────────────────────────────
def _ahash_from_pixels(pixels: Iterable[int]) -> str:
    vals = list(pixels)
    if not vals:
        return ""
    avg = sum(vals) / len(vals)
    bits = 0
    for i, v in enumerate(vals):
        if v >= avg:
            bits |= 1 << i
    return f"{bits:016x}"


def phash_image(path: str | pathlib.Path) -> str:
    """64-bit average hash of an image, or '' if it cannot be read."""
    try:
        from PIL import Image

        with Image.open(str(path)) as im:
            small = im.convert("L").resize((8, 8), Image.Resampling.BILINEAR)
            return _ahash_from_pixels(small.getdata())
    except Exception:
        return ""


def phash_video(path: str | pathlib.Path) -> str:
    """Average hash of a video's first frame, via ffmpeg. '' when unavailable."""
    src = pathlib.Path(str(path))
    if not src.exists():
        return ""
    tmp = pathlib.Path(tempfile.gettempdir()) / f"cadence_ph_{src.stem[:40]}.png"
    try:
        proc = subprocess.run(
            [settings().ffmpeg_bin, "-y", "-loglevel", "error",
             "-ss", "0.4", "-i", str(src), "-frames:v", "1",
             "-vf", "scale=8:8", str(tmp)],
            capture_output=True, timeout=25,
        )
        if proc.returncode != 0 or not tmp.exists():
            return ""
        return phash_image(tmp)
    except Exception:
        return ""
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def phash_of(path: str | pathlib.Path, kind: str = "clip") -> str:
    return phash_video(path) if kind == "clip" else phash_image(path)


def hamming(a: str, b: str) -> int:
    """Bit distance between two hex hashes; 64 (max) when either is missing."""
    if not a or not b or len(a) != len(b):
        return 64
    try:
        return bin(int(a, 16) ^ int(b, 16)).count("1")
    except ValueError:
        return 64


# ── reading the ledger ──────────────────────────────────────────────────────
def usage_map(kind: str = "clip") -> dict[str, dict[str, Any]]:
    """asset_key -> {use_count, last_used_at, phash} for ranking."""
    try:
        rows = q(
            "SELECT asset_key, use_count, last_used_at, phash FROM asset_usage WHERE kind=?",
            (kind,),
        )
    except Exception:
        return {}
    return {
        str(r["asset_key"]): {
            "use_count": int(r["use_count"] or 0),
            "last_used_at": int(r["last_used_at"] or 0),
            "phash": str(r["phash"] or ""),
        }
        for r in rows
    }


def known_hashes(kind: str = "clip") -> list[tuple[str, str]]:
    """[(asset_key, phash)] for every hashed asset of this kind."""
    try:
        rows = q(
            "SELECT asset_key, phash FROM asset_usage WHERE kind=? AND phash != ''",
            (kind,),
        )
    except Exception:
        return []
    return [(str(r["asset_key"]), str(r["phash"])) for r in rows]


def near_duplicate_of(phash: str, kind: str = "clip", *,
                      ignore: Iterable[str] = ()) -> str | None:
    """The asset_key of an already-known visual that looks the same, if any."""
    if not phash:
        return None
    skip = {str(s) for s in ignore}
    for key, other in known_hashes(kind):
        if key in skip:
            continue
        if hamming(phash, other) <= PHASH_NEAR_DISTANCE:
            return key
    return None


def phash_for(asset_key: str, kind: str = "clip") -> str:
    try:
        row = q1("SELECT phash FROM asset_usage WHERE asset_key=? AND kind=?",
                 (asset_key, kind))
    except Exception:
        return ""
    return str(row["phash"]) if row else ""


# ── writing the ledger ──────────────────────────────────────────────────────
def register(asset_key: str, *, kind: str = "clip", provider: str = "",
             topic: str = "general", path: str | pathlib.Path | None = None,
             query: str = "", phash: str = "") -> str:
    """Make sure an asset is in the ledger (use_count stays 0). Returns its phash."""
    if not asset_key:
        return ""
    if not phash and path:
        phash = phash_of(path, kind)
    try:
        row = q1("SELECT id, phash FROM asset_usage WHERE asset_key=? AND kind=?",
                 (asset_key, kind))
        if row:
            if phash and not str(row["phash"] or ""):
                ex("UPDATE asset_usage SET phash=? WHERE id=?", (phash, int(row["id"])))
            return phash or str(row["phash"] or "")
        ex(
            """INSERT INTO asset_usage
                 (asset_key, kind, provider, topic, phash, query,
                  use_count, first_used_at, last_used_at, last_post_id)
               VALUES (?,?,?,?,?,?,0,0,0,0)""",
            (asset_key, kind, provider, topic, phash, query[:120]),
        )
    except Exception as exc:
        log_event(f"asset ledger register failed for {asset_key}: {exc}",
                  level="warn", scope="assets")
    return phash


def record_use(asset_key: str, *, kind: str = "clip", post_id: int = 0,
               provider: str = "", topic: str = "general", query: str = "",
               scene_idx: int = 0, path: str | pathlib.Path | None = None) -> None:
    """Mark an asset as aired in a post."""
    if not asset_key:
        return
    ts = now()
    try:
        register(asset_key, kind=kind, provider=provider, topic=topic,
                 path=path, query=query)
        ex(
            """UPDATE asset_usage
                  SET use_count = use_count + 1,
                      last_used_at = ?,
                      last_post_id = ?,
                      first_used_at = CASE WHEN first_used_at = 0 THEN ? ELSE first_used_at END,
                      query = CASE WHEN ?!='' THEN ? ELSE query END
                WHERE asset_key=? AND kind=?""",
            (ts, int(post_id or 0), ts, query[:120], query[:120], asset_key, kind),
        )
        ex(
            """INSERT INTO asset_placements
                 (post_id, scene_idx, asset_key, kind, query, created_at)
               VALUES (?,?,?,?,?,?)""",
            (int(post_id or 0), int(scene_idx), asset_key, kind, query[:120], ts),
        )
    except Exception as exc:
        log_event(f"asset ledger record failed for {asset_key}: {exc}",
                  level="warn", scope="assets")


def record_reel(post_id: int, picks: list[dict[str, Any]], *,
                kind: str = "clip", topic: str = "general") -> None:
    """Record every visual placed in one Reel, scene by scene."""
    for idx, pick in enumerate(picks or []):
        key = str(pick.get("file") or pick.get("asset_key") or "")
        if not key:
            continue
        record_use(
            key, kind=kind, post_id=post_id,
            provider=str(pick.get("source") or pick.get("provider") or ""),
            topic=str(pick.get("topic") or topic),
            query=str(pick.get("query") or ""),
            scene_idx=idx,
            path=pick.get("path"),
        )


def release_post(post_id: int) -> None:
    """Undo a post's placements (used when a render is retried or retired).

    The asset keeps its history — we only decrement so a retried render does
    not permanently inflate the count and bench good footage.
    """
    try:
        rows = q("SELECT asset_key, kind FROM asset_placements WHERE post_id=?",
                 (int(post_id),))
        for r in rows:
            ex(
                """UPDATE asset_usage SET use_count = MAX(0, use_count - 1)
                    WHERE asset_key=? AND kind=?""",
                (str(r["asset_key"]), str(r["kind"])),
            )
        ex("DELETE FROM asset_placements WHERE post_id=?", (int(post_id),))
    except Exception:
        pass


# ── ranking ─────────────────────────────────────────────────────────────────
def freshness_key(asset_key: str, usage: dict[str, dict[str, Any]]) -> tuple[int, int]:
    """Sort key: unused first, then least used, then longest unseen.

    Use it as the PRIMARY sort so relevance can refine within a freshness tier
    without ever resurrecting footage that just aired.
    """
    row = usage.get(asset_key) or {}
    return (int(row.get("use_count", 0)), int(row.get("last_used_at", 0)))


def stats() -> dict[str, Any]:
    """Ledger summary for the dashboard: pool size, reuse pressure, duplicates."""
    out: dict[str, Any] = {}
    for kind in ("clip", "photo"):
        try:
            row = q1(
                """SELECT COUNT(*) n, COALESCE(SUM(use_count),0) uses,
                          COALESCE(SUM(CASE WHEN use_count=0 THEN 1 ELSE 0 END),0) unused,
                          COALESCE(MAX(use_count),0) hottest
                     FROM asset_usage WHERE kind=?""",
                (kind,),
            )
        except Exception:
            continue
        if not row:
            continue
        n = int(row["n"] or 0)
        uses = int(row["uses"] or 0)
        out[kind] = {
            "assets": n,
            "placements": uses,
            "unused": int(row["unused"] or 0),
            "max_reuse": int(row["hottest"] or 0),
            "avg_reuse": round(uses / n, 2) if n else 0.0,
        }
    return out
