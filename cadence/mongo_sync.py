"""Optional MongoDB snapshot mirror so Cadence state survives ephemeral disks.

SQLite stays the fast local database inside the container. When ``CADENCE_MONGO_URL``
(or ``MONGO_URL``) is set, every consistent SQLite backup and every account/source/plan
change mirrors a gzipped SQLite snapshot (~0.5 MB) to ``cadence_snapshots`` in
MongoDB. If a container boots onto an empty disk (0 accounts), ``persistence.check``
automatically pulls and verifies the newest MongoDB snapshot before startup finishes.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .config import settings
from .db import connect, log_event, q1

COLLECTION = "cadence_snapshots"
DOC_ID = "latest"

_LOCK = threading.Lock()
_IN_FLIGHT = False
_STATE: dict[str, Any] = {
    "last_pushed_at": 0,
    "last_sha": "",
    "size_kb": 0,
    "accounts": 0,
    "error": "",
    "ok": False,
}


def installed() -> bool:
    return importlib.util.find_spec("pymongo") is not None


def configured() -> bool:
    return bool(settings().mongo_url.strip()) and installed()


def _client():
    from pymongo import MongoClient  # type: ignore[import-not-found]

    url = settings().mongo_url.strip()
    return MongoClient(
        url,
        serverSelectionTimeoutMS=3500,
        connectTimeoutMS=3500,
        socketTimeoutMS=8000,
    )


def _collection(client):
    try:
        db = client.get_default_database(default="cadence")
    except Exception:
        db = client["cadence"]
    return db[COLLECTION]


def _snapshot_gz_bytes() -> bytes:
    """Create a transactionally consistent gzipped SQLite snapshot in memory."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp = Path(tf.name)
    try:
        dest = sqlite3.connect(tmp)
        try:
            connect().backup(dest)
        finally:
            dest.close()
        raw = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as gz:
        gz.write(raw)
    return buf.getvalue()


def _account_count() -> int:
    try:
        row = q1("SELECT COUNT(*) n FROM accounts")
        return int(row["n"]) if row else 0
    except Exception:
        return 0


def push_snapshot(*, gz_path: Path | None = None, reason: str = "", force: bool = False) -> dict[str, Any]:
    """Upload a consistent gzipped SQLite snapshot to MongoDB (`_id='latest'`)."""
    url_set = bool(settings().mongo_url.strip())
    if not url_set:
        return {"configured": False, "skipped": True}
    if not installed():
        _STATE["error"] = "pymongo not installed"
        return {"configured": True, "ok": False, "error": _STATE["error"]}

    accts = _account_count()
    if accts == 0 and not force:
        # Never overwrite a healthy MongoDB snapshot with a fresh 0-account boot DB.
        return {"configured": True, "skipped": True, "reason": "zero_accounts"}

    try:
        blob = gz_path.read_bytes() if (gz_path and gz_path.exists()) else _snapshot_gz_bytes()
        sha = hashlib.sha256(blob).hexdigest()
        if sha == _STATE.get("last_sha") and not force:
            return {"configured": True, "ok": True, "unchanged": True, "size_kb": len(blob) // 1024}

        from bson import Binary  # type: ignore[import-not-found]

        now_ts = int(time.time())
        size_kb = max(1, len(blob) // 1024)
        client = _client()
        try:
            col = _collection(client)
            existing = col.find_one({"_id": DOC_ID}, {"sha256": 1})
            if existing and existing.get("sha256") == sha and not force:
                _STATE.update({"ok": True, "error": "", "last_sha": sha, "size_kb": size_kb, "accounts": accts})
                return {"configured": True, "ok": True, "unchanged": True, "size_kb": size_kb}

            col.replace_one(
                {"_id": DOC_ID},
                {
                    "_id": DOC_ID,
                    "data": Binary(blob),
                    "sha256": sha,
                    "updated_at": now_ts,
                    "size_kb": size_kb,
                    "accounts": accts,
                    "reason": reason or "sync",
                },
                upsert=True,
            )
        finally:
            client.close()

        _STATE.update({
            "ok": True,
            "error": "",
            "last_pushed_at": now_ts,
            "last_sha": sha,
            "size_kb": size_kb,
            "accounts": accts,
        })
        return {"configured": True, "ok": True, "size_kb": size_kb, "accounts": accts}
    except Exception as exc:
        _STATE["ok"] = False
        _STATE["error"] = str(exc)[:220]
        log_event(f"mongo snapshot push failed: {exc}", level="warn", scope="persistence")
        return {"configured": True, "ok": False, "error": _STATE["error"]}


def push_async(reason: str = "") -> None:
    """Fire-and-forget background snapshot push; coalesces bursts to 1 thread."""
    global _IN_FLIGHT
    if not configured():
        return
    with _LOCK:
        if _IN_FLIGHT:
            return
        _IN_FLIGHT = True

    def _runner():
        global _IN_FLIGHT
        try:
            push_snapshot(reason=reason)
        finally:
            with _LOCK:
                _IN_FLIGHT = False

    threading.Thread(target=_runner, daemon=True, name="cadence-mongo-sync").start()


def pull_latest_bytes() -> tuple[bytes | None, dict[str, Any]]:
    """Fetch the latest gzipped snapshot from MongoDB if present."""
    if not configured():
        return None, {"configured": bool(settings().mongo_url.strip()), "installed": installed()}
    try:
        client = _client()
        try:
            doc = _collection(client).find_one({"_id": DOC_ID})
        finally:
            client.close()
        if not doc or not doc.get("data"):
            return None, {"configured": True, "found": False}
        meta = {
            "configured": True,
            "found": True,
            "updated_at": int(doc.get("updated_at") or 0),
            "size_kb": int(doc.get("size_kb") or 0),
            "accounts": int(doc.get("accounts") or 0),
            "reason": str(doc.get("reason") or ""),
        }
        _STATE.update({
            "ok": True,
            "error": "",
            "last_pushed_at": meta["updated_at"],
            "size_kb": meta["size_kb"],
            "accounts": meta["accounts"],
        })
        return bytes(doc["data"]), meta
    except Exception as exc:
        _STATE["ok"] = False
        _STATE["error"] = str(exc)[:220]
        log_event(f"mongo snapshot pull failed: {exc}", level="warn", scope="persistence")
        return None, {"configured": True, "found": False, "error": _STATE["error"]}


def status(*, probe: bool = False) -> dict[str, Any]:
    """Snapshot of MongoDB mirror configuration & latest backup state."""
    url_set = bool(settings().mongo_url.strip())
    has_pkg = installed()
    out: dict[str, Any] = {
        "configured": url_set,
        "installed": has_pkg,
        "active": url_set and has_pkg,
        "ok": bool(_STATE.get("ok")),
        "last_pushed_at": int(_STATE.get("last_pushed_at") or 0),
        "size_kb": int(_STATE.get("size_kb") or 0),
        "accounts": int(_STATE.get("accounts") or 0),
        "error": str(_STATE.get("error") or ""),
    }
    if probe and url_set and has_pkg:
        try:
            client = _client()
            try:
                doc = _collection(client).find_one(
                    {"_id": DOC_ID},
                    {"updated_at": 1, "size_kb": 1, "accounts": 1},
                )
                out["ok"] = True
                out["error"] = ""
                if doc:
                    out["last_pushed_at"] = int(doc.get("updated_at") or 0)
                    out["size_kb"] = int(doc.get("size_kb") or 0)
                    out["accounts"] = int(doc.get("accounts") or 0)
            finally:
                client.close()
        except Exception as exc:
            out["ok"] = False
            out["error"] = str(exc)[:220]
    return out
