"""Detect and recover from a data directory that did not survive a restart.

The failure this exists for: a container is redeployed, `/app/data` turns out
not to be backed by a persistent volume, and Cadence starts with a brand-new
empty database. Nothing errors. The scheduler runs, the dashboard loads, and
the only symptom is "No accounts connected" — so the loss looks like the app
forgetting rather than the disk being gone, and it happens again on the next
deploy.

Three defences, in order:

0. **A mount probe.** Ask the kernel whether the data directory is on a volume
   at all. This is the only check that can fire *before* the first loss,
   because the other two need a previous boot to compare against.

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


def mount_state() -> dict[str, Any]:
    """Is the data directory actually on a volume, or on the container itself?

    The marker file can only prove persistence in hindsight: it needs a second
    boot to say anything, so the first redeploy still loses everything before
    the alarm can fire. This answers the same question immediately, by asking
    the kernel.

    `/proc/self/mountinfo` lists every mount point visible in this namespace.
    A bind mount or a named volume at /app/data appears there; a directory
    that is simply part of the image's filesystem does not. So a data
    directory that is not a mount point is on the container's writable layer,
    and that layer is discarded when the container is replaced — which is
    exactly what a redeploy does.

    One honest limit: an *anonymous* volume is also a mount point, and those
    are recreated per deploy. Being mounted rules out the guaranteed-loss case
    but does not by itself prove survival; `boots > 1` in the marker is what
    proves that, once a redeploy has happened.
    """
    data_dir = settings().db_file.parent
    out: dict[str, Any] = {
        "path": str(data_dir),
        "state": "unknown",
        "in_container": False,
        "message": "",
    }

    try:
        raw = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    except OSError:
        out["message"] = ("Not a Linux container, so the mount cannot be "
                          "checked from here.")
        return out

    points: set[str] = set()
    for line in raw.splitlines():
        # mountinfo: id parent major:minor root MOUNTPOINT options...
        parts = line.split(" ")
        if len(parts) > 4:
            # Paths with spaces are escaped octally; only \040 realistically occurs.
            points.add(parts[4].replace("\\040", " "))

    out["in_container"] = Path("/.dockerenv").exists()
    try:
        resolved = str(data_dir.resolve())
    except OSError:
        resolved = str(data_dir)

    if resolved in points:
        out["state"] = "mounted"
        out["message"] = f"{resolved} is a mounted volume."
        return out

    # Not itself a mount: is any ancestor mounted somewhere other than root?
    ancestors = [str(a) for a in Path(resolved).parents]
    covering = next((a for a in ancestors if a in points and a != "/"), "")
    if covering:
        out["state"] = "mounted"
        out["message"] = f"{resolved} sits inside the mounted volume {covering}."
        return out

    if out["in_container"]:
        out["state"] = "ephemeral"
        out["message"] = (
            f"{resolved} is NOT a mounted volume — it is part of the "
            "container's own filesystem, which is destroyed and rebuilt on "
            "every deploy. Everything here will be lost the next time this "
            "service is redeployed: the connected account, the content "
            "library, what the model has learned, and the backups. Mount a "
            "volume or host path at this path before connecting an account."
        )
        return out

    out["state"] = "host"
    out["message"] = f"{resolved} is an ordinary directory on this host."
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


def _install_sqlite_from_stream(raw_gz_stream, label: str) -> bool:
    """Verify and atomically install a gzipped SQLite snapshot as the live DB."""
    import sqlite3

    target = settings().db_file
    staging = target.with_suffix(".restore-tmp")
    try:
        with gzip.GzipFile(fileobj=raw_gz_stream, mode="rb") as src, open(staging, "wb") as out:
            shutil.copyfileobj(src, out, length=1024 * 256)

        # Open it before trusting it — a truncated backup must not replace a
        # database we could still have used.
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

        # The snapshot may predate columns added by a newer app image. The
        # normal startup migration already ran before auto-restore, so migrate
        # the installed database now, before reading or updating post rows.
        from .db import init_db

        init_db()

        # If the database was restored onto an ephemeral / fresh disk where
        # previous MP4/slide renders are absent, return those posts to 'planned'
        # so the scheduler cleanly re-renders them before publish.
        reopen = sqlite3.connect(target)
        try:
            import json as _json
            rows = reopen.execute(
                "SELECT id, media_json FROM posts WHERE status IN ('ready','awaiting_approval','approved','rendering','publishing')"
            ).fetchall()
            reset_ids = []
            for pid, mj in rows:
                try:
                    files = _json.loads(mj or "[]")
                except Exception:
                    files = []
                if not files or any(not Path(str(f)).exists() for f in files):
                    reset_ids.append(int(pid))
            if reset_ids:
                reopen.executemany(
                    "UPDATE posts SET status='planned', media_json='[]', gif_path='' WHERE id=?",
                    [(pid,) for pid in reset_ids],
                )
                reopen.commit()
        finally:
            reopen.close()
    except Exception as exc:
        staging.unlink(missing_ok=True)
        log_event(f"restore from {label} failed: {exc}",
                  level="error", scope="persistence")
        return False

    log_event(f"restored the database from {label} ({n} account(s))",
              level="warn", scope="persistence")
    return True


def restore_newest_backup() -> bool:
    """Replace the live database with the newest readable backup."""
    from . import backup

    newest = backup.latest()
    if not newest or not newest.exists():
        return False
    with open(newest, "rb") as fh:
        return _install_sqlite_from_stream(fh, newest.name)


def restore_from_mongo() -> bool:
    """Pull and install the newest snapshot from MongoDB when local DB is empty."""
    import io
    from . import mongo_sync

    if not mongo_sync.configured():
        return False
    blob, meta = mongo_sync.pull_latest_bytes()
    if not blob:
        return False
    return _install_sqlite_from_stream(io.BytesIO(blob), f"MongoDB ({meta.get('size_kb', '?')} KB)")


def _try_auto_restore() -> str:
    """Attempt local backup restore first, then MongoDB snapshot mirror."""
    if restore_newest_backup():
        return "backup"
    if restore_from_mongo():
        return "MongoDB"
    return ""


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

    mount = mount_state()
    verdict["mount"] = mount
    if mount["state"] == "ephemeral":
        # This fires on the FIRST boot, before anything has been lost. It is
        # the only warning that arrives in time to act on — unless MongoDB
        # snapshot sync is configured as the off-container mirror.
        from . import mongo_sync

        level = "warn" if mongo_sync.configured() else "error"
        log_event(mount["message"], level=level, scope="persistence")

    had_accounts = int(((marker or {}).get("counts") or {}).get("accounts") or 0)

    if accounts == 0 and had_accounts > 0:
        # The volume is intact — the marker proves it — but the rows are gone.
        verdict["state"] = "data_lost"
        verdict["message"] = (
            f"The database is empty but this install previously held "
            f"{had_accounts} account(s). The data directory survived, so the "
            "rows were deleted rather than the disk being lost."
        )
        restored_via = _try_auto_restore() if auto_restore else ""
        if restored_via:
            verdict["restored"] = True
            verdict["accounts"] = _counts().get("accounts", 0)
            verdict["state"] = "restored"
            verdict["message"] += f" Restored from {restored_via}."
        log_event(verdict["message"], level="error", scope="persistence")

    elif accounts == 0:
        # Empty DB and no previous marker (fresh install, replaced volume, or
        # redeployed container with MongoDB mirror).
        from . import backup

        has_backup = backup.latest() is not None
        restored_via = _try_auto_restore() if auto_restore else ""
        if restored_via:
            verdict["restored"] = True
            verdict["accounts"] = _counts().get("accounts", 0)
            verdict["state"] = "restored"
            verdict["message"] = f"Restored database cleanly from {restored_via}."
            log_event(verdict["message"], level="info", scope="persistence")
        elif has_backup:
            verdict["state"] = "volume_recycled"
            verdict["message"] = (
                "Backups exist but the database and the persistence marker are "
                "both gone. The data directory was replaced — check that "
                f"{verdict['data_dir']} is a named volume or bind mount, not an "
                "anonymous one."
            )
            log_event(verdict["message"], level="error", scope="persistence")
        else:
            verdict["state"] = "first_run"
            verdict["message"] = "First run — no data yet."

    if auto_restore and _counts().get("accounts", 0) > 0:
        from . import mongo_sync

        mongo_sync.push_async("startup")

    write_marker()
    return verdict


def status() -> dict[str, Any]:
    """Non-mutating snapshot for `run.py status` and the dashboard."""
    marker = read_marker()
    counts = _counts()
    from . import backup, mongo_sync

    bk = backup.status()
    mongo = mongo_sync.status()
    return {
        "data_dir": str(settings().db_file.parent),
        "marker_present": marker is not None,
        "boots": int((marker or {}).get("boots") or 0),
        "accounts": counts.get("accounts", 0),
        "previously_held": int(((marker or {}).get("counts") or {}).get("accounts") or 0),
        "backups": bk.get("count", 0),
        "newest_backup_age_h": bk.get("age_hours"),
        "persistent": (
            (marker is not None and int((marker or {}).get("boots") or 0) > 1)
            or bool(mongo.get("active") and mongo.get("ok"))
        ),
        "mount": mount_state(),
        "mongo": mongo,
    }
