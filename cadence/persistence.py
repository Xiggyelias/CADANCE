"""Detect and recover from a data directory that did not survive a restart.

The failure this exists for: a container is redeployed, `/app/data` turns out
not to be backed by a persistent volume, and Cadence starts with a brand-new
empty database. Nothing errors. The scheduler runs, the dashboard loads, and
the only symptom is "No accounts connected" — so the loss looks like the app
forgetting rather than the disk being gone, and it happens again on the next
deploy.

Two defences, in order:

1. **A marker file.** Written on first run, carrying the install id and a
   running count of what the database held. If the database comes up empty but
   the marker is present, the volume survived and something deleted the rows.
   If the marker is gone too, the volume itself did not persist — which is an
   infrastructure problem no amount of application code can fix, so we say so
   loudly instead of starting up quietly.

2. **Automatic restore.** If the database is empty and a backup is readable,
   restore the newest one rather than leaving the operator to notice. This
   covers a corrupted or truncated database on a volume that is otherwise
   fine. It cannot help when the whole volume is lost, because the backups
   live there too — hence the alarm above.
"""
from __future__ import annotations

import gzip
import json
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from .config import settings
from .db import connect, log_event, q1

MARKER_NAME = ".cadence-persistence.json"


def marker_path() -> Path:
    return settings().db_file.parent / MARKER_NAME


def _counts() -> dict[str, int]:
    out: dict[str, int] = {}
    for table in ("accounts", "articles", "atoms", "posts", "links", "dm_rules"):
        try:
            row = q1(f"SELECT COUNT(*) n FROM {table}")
            out[table] = int(row["n"]) if row else 0
        except Exception:
            out[table] = 0
    return out


def read_marker() -> dict[str, Any] | None:
    p = marker_path()
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def write_marker(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Record what this install holds, so a later start can compare."""
    prev = read_marker() or {}
    data = {
        "install_id": prev.get("install_id") or uuid.uuid4().hex[:16],
        "first_seen": prev.get("first_seen") or int(time.time()),
        "last_seen": int(time.time()),
        "boots": int(prev.get("boots") or 0) + 1,
        "counts": _counts(),
        **(extra or {}),
    }
    try:
        marker_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log_event(f"could not write the persistence marker: {exc}",
                  level="warn", scope="persistence")
    return data


def restore_newest_backup() -> bool:
    """Replace the live database with the newest readable backup."""
    from . import backup

    newest = backup.latest()
    if not newest or not newest.exists():
        return False

    target = settings().db_file
    staging = target.with_suffix(".restore-tmp")
    try:
        with gzip.open(newest, "rb") as src, open(staging, "wb") as out:
            shutil.copyfileobj(src, out, length=1024 * 256)

        # Open it before trusting it — a truncated backup must not replace a
        # database we could still have used.
        import sqlite3

        probe = sqlite3.connect(staging)
        try:
            n = probe.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        finally:
            probe.close()
        if not n:
            staging.unlink(missing_ok=True)
            return False

        # The live connection holds the file open, so it has to go before the
        # swap — otherwise the replace fails outright on Windows, and on Linux
        # the restored file could be read alongside a stale WAL.
        from .db import close_connection

        close_connection()
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        staging.replace(target)
    except Exception as exc:
        staging.unlink(missing_ok=True)
        log_event(f"restore from {newest.name} failed: {exc}",
                  level="error", scope="persistence")
        return False

    log_event(f"restored the database from {newest.name} ({n} account(s))",
              level="warn", scope="persistence")
    return True


def check(*, auto_restore: bool = True) -> dict[str, Any]:
    """Run at startup. Returns a verdict the dashboard and `status` can show."""
    marker = read_marker()
    counts = _counts()
    accounts = counts.get("accounts", 0)

    verdict: dict[str, Any] = {
        "state": "ok",
        "accounts": accounts,
        "marker_present": marker is not None,
        "boots": int((marker or {}).get("boots") or 0) + 1,
        "data_dir": str(settings().db_file.parent),
        "restored": False,
        "message": "",
    }

    had_accounts = int(((marker or {}).get("counts") or {}).get("accounts") or 0)

    if accounts == 0 and had_accounts > 0:
        # The volume is intact — the marker proves it — but the rows are gone.
        verdict["state"] = "data_lost"
        verdict["message"] = (
            f"The database is empty but this install previously held "
            f"{had_accounts} account(s). The data directory survived, so the "
            "rows were deleted rather than the disk being lost."
        )
        if auto_restore and restore_newest_backup():
            verdict["restored"] = True
            verdict["accounts"] = _counts().get("accounts", 0)
            verdict["state"] = "restored"
            verdict["message"] += " Restored from the newest backup."
        log_event(verdict["message"], level="error", scope="persistence")

    elif accounts == 0 and marker is None:
        # No marker and no rows. Either a genuine first run, or the volume did
        # not come back — and those look identical from inside the container,
        # so say what to check rather than guessing.
        from . import backup

        has_backup = backup.latest() is not None
        if has_backup:
            verdict["state"] = "volume_recycled"
            verdict["message"] = (
                "Backups exist but the database and the persistence marker are "
                "both gone. The data directory was replaced — check that "
                f"{verdict['data_dir']} is a named volume or bind mount, not an "
                "anonymous one."
            )
            if auto_restore and restore_newest_backup():
                verdict["restored"] = True
                verdict["accounts"] = _counts().get("accounts", 0)
                verdict["state"] = "restored"
            log_event(verdict["message"], level="error", scope="persistence")
        else:
            verdict["state"] = "first_run"
            verdict["message"] = "First run — no data yet."

    write_marker()
    return verdict


def status() -> dict[str, Any]:
    """Non-mutating snapshot for `run.py status` and the dashboard."""
    marker = read_marker()
    counts = _counts()
    from . import backup

    bk = backup.status()
    return {
        "data_dir": str(settings().db_file.parent),
        "marker_present": marker is not None,
        "boots": int((marker or {}).get("boots") or 0),
        "accounts": counts.get("accounts", 0),
        "previously_held": int(((marker or {}).get("counts") or {}).get("accounts") or 0),
        "backups": bk.get("count", 0),
        "newest_backup_age_h": bk.get("age_hours"),
        "persistent": marker is not None and int((marker or {}).get("boots") or 0) > 1,
    }
