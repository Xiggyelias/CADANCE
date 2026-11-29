"""Adapter factory.

`for_account(row)` is the only way the rest of the app gets an Instagram
client. It honours DRY_RUN globally, refuses the private adapter unless it is
explicitly enabled, and caches instances per account so we don't re-login on
every scheduler tick (a fresh private login is what trips checkpoints).
"""
from __future__ import annotations

import threading
import time
from typing import Any

from ..config import decrypt, encrypt, settings
from ..db import ex, log_event, now
from .base import Adapter, AuthError, capabilities  # noqa: F401  (re-exported)
from .mock import MockAdapter

def _dry_run() -> bool:
    # Imported lazily: flags imports instagram to clear this cache.
    from ..flags import dry_run

    return dry_run()


_cache: dict[int, tuple[Adapter, int]] = {}
_lock = threading.Lock()
_TTL = 45 * 60


def _build(row: dict[str, Any]) -> Adapter:
    adapter = (row.get("adapter") or "graph").lower()
    handle = row.get("handle") or "account"

    if _dry_run() or adapter == "mock":
        return MockAdapter(handle=handle)

    if adapter == "graph":
        from .graph import GraphAdapter

        return GraphAdapter(
            ig_user_id=row.get("ig_user_id", ""),
            access_token=decrypt(row.get("token_enc", "")),
            fb_page_id=row.get("fb_page_id", ""),
        )

    if adapter == "private":
        if not settings().enable_private_adapter:
            raise AuthError(
                f"@{handle} is configured for the private adapter, which is disabled. "
                "It violates the Instagram ToS — see docs/ADAPTERS.md. Either switch the "
                "account to the Graph adapter or set CADENCE_ENABLE_PRIVATE_ADAPTER=true."
            )
        from .private import PrivateAdapter

        acct_id = int(row["id"])

        def save_session(blob: str) -> None:
            ex("UPDATE accounts SET session_enc=? WHERE id=?", (encrypt(blob), acct_id))

        return PrivateAdapter(
            username=handle,
            password=decrypt(row.get("token_enc", "")),
            session_blob=decrypt(row.get("session_enc", "")),
            on_session_update=save_session,
        )

    raise AuthError(f"Unknown adapter {adapter!r} for @{handle}")


def for_account(row: dict[str, Any], *, fresh: bool = False) -> Adapter:
    acct_id = int(row["id"])
    with _lock:
        if not fresh:
            hit = _cache.get(acct_id)
            if hit and (now() - hit[1]) < _TTL:
                return hit[0]
        client = _build(row)
        _cache[acct_id] = (client, now())
        return client


def invalidate(account_id: int | None = None) -> None:
    with _lock:
        if account_id is None:
            _cache.clear()
        else:
            _cache.pop(account_id, None)


def effective_capabilities(row: dict[str, Any]) -> dict[str, bool]:
    name = "mock" if _dry_run() else (row.get("adapter") or "graph")
    return capabilities(name)
