"""Database backups.

The SQLite file holds everything that would be painful to lose: encrypted
Instagram tokens, the content library built from your blog, what the strategy
model has learned, and the revenue history behind attribution. Rebuilding the
library is an afternoon; rebuilding months of learning is not possible at all.

Uses SQLite's online backup API rather than copying the file. A plain copy of a
database in WAL mode while the scheduler is writing produces a torn file that
looks fine until you need it.
"""
from __future__ import annotations

import gzip
import shutil
import sqlite3
import time
from pathlib import Path

from .config import settings
from .db import connect, log_event

KEEP = 7                    # daily backups retained
MIN_INTERVAL_S = 20 * 3600  # don't make more than one a day


def backup_dir() -> Path:
    d = settings().db_file.parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def latest() -> Path | None:
    files = sorted(backup_dir().glob("cadence-*.db.gz"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def run(force: bool = False) -> dict[str, object]:
    """Take a consistent snapshot, compress it, and prune old ones."""
    newest = latest()
    if not force and newest and time.time() - newest.stat().st_mtime < MIN_INTERVAL_S:
        return {"skipped": True, "reason": "a backup from today already exists"}

    stamp = time.strftime("%Y%m%d-%H%M%S")
    raw = backup_dir() / f"cadence-{stamp}.db"
    gz = raw.with_suffix(".db.gz")

    try:
        # The online backup API copies a transactionally consistent snapshot
        # even while the scheduler is mid-write.
        dest = sqlite3.connect(raw)
        try:
            connect().backup(dest)
        finally:
            dest.close()

        with open(raw, "rb") as src, gzip.open(gz, "wb", compresslevel=6) as out:
            shutil.copyfileobj(src, out, length=1024 * 256)
    except Exception as exc:
        log_event(f"backup failed: {exc}", level="error", scope="backup")
        for leftover in (raw, gz):
            leftover.unlink(missing_ok=True)
        return {"ok": False, "error": str(exc)}
    finally:
        raw.unlink(missing_ok=True)

    removed = prune()
    size_kb = gz.stat().st_size // 1024
    log_event(f"backup written: {gz.name} ({size_kb} KB)", scope="backup")
    from . import mongo_sync

    mongo = mongo_sync.push_snapshot(gz_path=gz, reason="backup", force=force)
    return {"ok": True, "file": str(gz), "size_kb": size_kb, "pruned": removed, "mongo": mongo}


def prune(keep: int = KEEP) -> int:
    files = sorted(backup_dir().glob("cadence-*.db.gz"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for old in files[keep:]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def status() -> dict[str, object]:
    files = sorted(backup_dir().glob("cadence-*.db.gz"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    newest = files[0] if files else None
    return {
        "count": len(files),
        "dir": str(backup_dir()),
        "latest": newest.name if newest else None,
        "age_hours": round((time.time() - newest.stat().st_mtime) / 3600, 1)
        if newest else None,
        "total_kb": sum(f.stat().st_size for f in files) // 1024,
    }


def restore_hint() -> str:
    newest = latest()
    if not newest:
        return "No backup yet."
    return (
        f"gzip -dc \"{newest}\" > \"{settings().db_file}\"   "
        "(stop Cadence first)"
    )
