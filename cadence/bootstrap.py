"""Zero-touch account bootstrap from environment variables on an empty boot.

When a container deploys onto a fresh ephemeral filesystem (or before MongoDB has
any saved snapshot yet), ``bootstrap.ensure_from_env()`` initializes the configured
Instagram Business account, links its blog source, warms trending audio, and mirrors
the snapshot to MongoDB automatically so the studio never sits idle asking to be
reconnected.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from .config import DEFAULT_POSTS_PER_DAY, MAX_POSTS_PER_DAY, encrypt, settings
from .db import ex, jdump, log_event, now, q1

_BOOT_LOCK = threading.Lock()
_BOOT_STARTED = False


def configured() -> bool:
    cfg = settings()
    return bool(cfg.bootstrap_token.strip() and (cfg.bootstrap_ig_user_id.strip() or cfg.bootstrap_handle.strip()))


def ensure_from_env(*, run_sync: bool = False) -> dict[str, Any]:
    """Seed active IG account from env when DB holds zero accounts."""
    global _BOOT_STARTED
    if not configured():
        return {"bootstrapped": False, "reason": "unconfigured"}

    row = q1("SELECT COUNT(*) n FROM accounts")
    if row and int(row["n"] or 0) > 0:
        return {"bootstrapped": False, "reason": "already_populated"}

    cfg = settings()
    token = cfg.bootstrap_token.strip()
    ig_id = cfg.bootstrap_ig_user_id.strip()
    page_id = cfg.bootstrap_fb_page_id.strip()
    handle = cfg.bootstrap_handle.strip().lstrip("@").lower() or "healt_h1000"
    display = cfg.bootstrap_display_name.strip() or "Balance Body Blueprint"
    blog_url = cfg.bootstrap_blog_url.strip()
    tz = cfg.bootstrap_timezone.strip() or "UTC"
    ppd = max(0.25, min(MAX_POSTS_PER_DAY, float(cfg.bootstrap_posts_per_day or DEFAULT_POSTS_PER_DAY)))
    # -1 means Meta confirmed this token never expires; 0 means unchecked.
    token_expires_at = 0

    # If only a token was given without ig_user_id/page_id, discover them via Graph API
    if not (ig_id and page_id):
        try:
            from .instagram import onboard

            found = onboard.connect(token, handle=handle)
            chosen, problem = onboard.choose(found, username=handle, ig_user_id=ig_id)
            if problem and not found.error:
                log_event(f"bootstrap: {problem}", level="warn", scope="bootstrap")
            if chosen and not found.error:
                ig_id = ig_id or chosen.ig_user_id
                page_id = page_id or chosen.page_id
                if chosen.username:
                    handle = chosen.username.lstrip("@").lower()
                if chosen.name and not cfg.bootstrap_display_name.strip():
                    display = chosen.name
                token = found.token or token
                token_expires_at = found.expires_at or -1
        except Exception as exc:
            log_event(f"bootstrap onboard lookup note: {exc}", level="warn", scope="bootstrap")

    if not ig_id:
        return {"bootstrapped": False, "reason": "missing_ig_user_id"}

    from .content.brand import Brand
    from .content import ingest

    brand = Brand(handle=handle, name=display, palette="auto")
    if blog_url:
        root = ingest._blog_root_from_source(blog_url)
        brand.blog_url = (root + "/") if root else blog_url

    ts = now()
    ex(
        """INSERT INTO accounts(handle,display_name,adapter,ig_user_id,fb_page_id,
               token_enc,token_expires_at,status,autopilot,timezone,posts_per_day,
               use_trending_audio,trial_rate,brand_json,last_error,created_at)
           VALUES(?,?,'graph',?,?,?,?, 'active',1,?,?,1,0.35,?,'',?)""",
        (handle, display, ig_id, page_id, encrypt(token), token_expires_at,
         tz, ppd, jdump(brand.to_json()), ts),
    )
    acct = q1("SELECT * FROM accounts WHERE handle=?", (handle,))
    if not acct:
        return {"bootstrapped": False, "reason": "insert_failed"}
    account_id = int(acct["id"])

    log_event(f"auto-bootstrapped active account @{handle} from environment", scope="bootstrap", account_id=account_id)

    def _hydrate() -> None:
        try:
            if blog_url:
                sid = ingest.add_source(account_id, blog_url, label="Blog")
                src = q1("SELECT * FROM sources WHERE id=?", (sid,))
                if src:
                    ingest.poll_source(dict(src))
                    ingest.backfill_source(dict(src), max_pages=6)
                from .content import atomizer

                atomizer.atomise_pending(account_id, limit=60)
                ingest.sync_account_catalog(account_id, blog_url=blog_url)

            from . import pipeline

            pipeline.job_measure()
            pipeline.job_audio()
            pipeline.job_plan()
            pipeline.job_render(limit=3)
            from . import mongo_sync

            mongo_sync.push_snapshot(reason="bootstrap", force=True)
        except Exception as exc:
            log_event(f"bootstrap hydration note: {exc}", level="warn", scope="bootstrap", account_id=account_id)

    if run_sync:
        _hydrate()
    else:
        with _BOOT_LOCK:
            if not _BOOT_STARTED:
                _BOOT_STARTED = True
                threading.Thread(target=_hydrate, daemon=True, name="cadence-bootstrap").start()

    return {"bootstrapped": True, "account_id": account_id, "handle": handle}
