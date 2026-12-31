"""FastAPI application: dashboard API, public redirects, webhooks.

Route groups:
  /                 dashboard (single-page, no build step)
  /api/*            JSON API the dashboard talks to
  /l/<slug>         trackable redirect
  /b/<handle>       hosted link-in-bio page
  /c/<token>        conversion webhook for your storefront
  /m/<file>         rendered media (Instagram fetches from here)
  /webhooks/instagram   Meta webhook for live comment events
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import mimetypes
import pathlib
import re
import threading
import time
import traceback
from typing import Any

from fastapi import (
    Body, Cookie, Depends, FastAPI, Form, HTTPException, Query, Request, Response,
)
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse,
)
from fastapi.staticfiles import StaticFiles

from .. import flags, llm, memory, movement, pipeline, scheduler
from ..config import DEFAULT_POSTS_PER_DAY, MAX_POSTS_PER_DAY, encrypt, settings
from ..content import atomizer, audio, captions, hashtags, ingest, strategy
from ..content.brand import PALETTES, Brand
from ..db import (
    ex, init_db, jdump, jload, log_event, now, q, q1, row_to_dict, rows_to_dicts, tx,
)
from ..funnel import links as flinks
from ..growth import dm, engage
from ..instagram import effective_capabilities, for_account, invalidate, ratelimit
from ..instagram.base import AuthError
from ..pipeline import brand_for, publish_post, render_post

app = FastAPI(title="Cadence", docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def _no_stale_ui_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response

SESSION_COOKIE = "cadence_session"
SESSION_TTL = 30 * 86400


# ── auth ────────────────────────────────────────────────────────────────────
def _sign(payload: str) -> str:
    key = (settings().secret_key or "cadence-local").encode()
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_session() -> str:
    exp = str(now() + SESSION_TTL)
    return f"{exp}.{_sign(exp)}"


def valid_session(token: str | None) -> bool:
    if not settings().admin_password:
        return True       # no password configured → localhost-only, open
    if not token or "." not in token:
        return False
    exp, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(_sign(exp), sig):
        return False
    try:
        return int(exp) > now()
    except ValueError:
        return False


def require_auth(cadence_session: str | None = Cookie(default=None)) -> bool:
    if not valid_session(cadence_session):
        raise HTTPException(status_code=401, detail="Sign in required")
    return True


Auth = Depends(require_auth)

_BATCH_LOCKS: dict[int, threading.Lock] = {}
_BATCH_LOCKS_GUARD = threading.Lock()


def _batch_lock(account_id: int) -> threading.Lock:
    """Serialize batch planning per account to prevent simultaneous dupes."""
    with _BATCH_LOCKS_GUARD:
        lock = _BATCH_LOCKS.get(account_id)
        if lock is None:
            lock = threading.Lock()
            _BATCH_LOCKS[account_id] = lock
        return lock


# ── lifecycle ───────────────────────────────────────────────────────────────
@app.on_event("startup")
def _startup() -> None:
    init_db()
    settings().media_path.mkdir(parents=True, exist_ok=True)

    # Before anything else: did the data directory actually survive the last
    # restart? An empty database looks identical to a first run from inside
    # the container, so without this check a lost volume silently presents as
    # "No accounts connected" and is lost again on the next deploy.
    from .. import persistence

    verdict = persistence.check(auto_restore=True)
    if verdict["state"] in ("data_lost", "volume_recycled"):
        log_event(
            f"PERSISTENCE ALARM: {verdict['message']}",
            level="error", scope="persistence",
        )
    elif verdict["state"] == "restored":
        log_event(
            f"recovered {verdict['accounts']} account(s) from backup after a "
            "data-directory loss",
            level="warn", scope="persistence",
        )

    from .. import bootstrap

    bootstrap.ensure_from_env()
    scheduler.start()

    # Keep follower metrics & next upcoming Reel pre-rendered right away on startup
    # without waiting up to 2h for the interval ticks.
    def _warmup_tick() -> None:
        try:
            if q1("SELECT 1 FROM accounts WHERE status='active' LIMIT 1"):
                pipeline.job_token_health()
                if not q1("SELECT 1 FROM account_metrics LIMIT 1"):
                    pipeline.job_measure()
                pipeline.job_render(limit=2)
        except Exception:
            pass

    import threading as _th
    _th.Thread(target=_warmup_tick, daemon=True, name="cadence-startup-warmup").start()

    gaps = settings().is_production_ready()
    mode = "DRY RUN" if flags.dry_run() else "LIVE"
    log_event(f"Cadence started ({mode}); {len(gaps)} config gap(s)", scope="app")


@app.on_event("shutdown")
def _shutdown() -> None:
    scheduler.stop()


# ── dashboard shell ─────────────────────────────────────────────────────────
@app.get("/offer", response_class=HTMLResponse)
def public_service_offer() -> Any:
    return FileResponse(
        settings().web_path / "offer.html",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/api/public/offer-contact")
def public_offer_contact() -> Any:
    """Expose only the non-secret contact detail used by the public offer page."""
    phone = re.sub(r"\D", "", settings().service_whatsapp)
    if not 8 <= len(phone) <= 15:
        phone = ""
    return {"whatsapp": phone}


@app.get("/", response_class=HTMLResponse)
def dashboard(cadence_session: str | None = Cookie(default=None)) -> Any:
    hdrs = {"Cache-Control": "no-store, no-cache, must-revalidate"}
    if not valid_session(cadence_session):
        return FileResponse(settings().web_path / "login.html", headers=hdrs)
    return FileResponse(settings().web_path / "index.html", headers=hdrs)


@app.post("/login")
def login(password: str = Form(...)) -> Any:
    expected = settings().admin_password
    if not expected or not hmac.compare_digest(password, expected):
        time.sleep(1.0)
        return RedirectResponse("/?error=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(
        SESSION_COOKIE, make_session(), max_age=SESSION_TTL,
        httponly=True, samesite="lax",
    )
    return resp


@app.post("/logout")
def logout() -> Any:
    resp = RedirectResponse("/", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ── media (Instagram fetches from here — must stay public) ──────────────────
@app.get("/health")
def health() -> Any:
    """Unauthenticated liveness probe for Docker/systemd/uptime monitors.

    Deliberately leaks nothing: no account names, no config, no counts.
    """
    try:
        q1("SELECT 1")
        return {"ok": True, "scheduler": bool(scheduler.status().get("running"))}
    except Exception:
        return JSONResponse({"ok": False}, status_code=503)


def _media_url(path_str: str) -> str:
    """Serve /m/<file>?v=<mtime> so CDN/browser caches never serve stale re-renders."""
    if not path_str:
        return ""
    p = pathlib.Path(str(path_str))
    url = f"/m/{p.name}"
    try:
        if p.exists() and p.is_file():
            return f"{url}?v={int(p.stat().st_mtime)}"
    except OSError:
        pass
    return url


@app.get("/m/{filename}")
def serve_media(filename: str) -> Any:
    safe = pathlib.Path(filename).name
    path = settings().media_path / safe
    if not path.exists() or not path.is_file():
        raise HTTPException(404, "not found")
    ctype = mimetypes.guess_type(safe)[0] or "application/octet-stream"
    return FileResponse(
        path, media_type=ctype,
        headers={"Cache-Control": "public, max-age=60, must-revalidate"},
    )


# ── trackable redirect ──────────────────────────────────────────────────────
@app.get("/l/{slug}")
def follow_link(
    slug: str,
    request: Request,
    s: str = Query(default=""),
    ad_id: int | None = Query(default=None),
    fbclid: str = Query(default=""),
) -> Any:
    client = request.client.host if request.client else ""
    ua = request.headers.get("user-agent", "")
    fbp = request.cookies.get("_fbp", "")
    link = flinks.record_click(
        slug,
        ip=client,
        ua=ua,
        referrer=request.headers.get("referer", ""),
        source=s or "link",
        ad_id=ad_id,
        fbclid=fbclid,
        fbp=fbp,
    )
    if not link:
        raise HTTPException(404, "link not found")
    return RedirectResponse(link["destination"], status_code=302)


# ── hosted link-in-bio ──────────────────────────────────────────────────────
@app.get("/b/{handle}", response_class=HTMLResponse)
@app.get("/books/{handle}", response_class=HTMLResponse)
def bio_page(handle: str) -> Any:
    account = q1("SELECT * FROM accounts WHERE handle=?", (handle.lstrip("@"),))
    if not account:
        raise HTTPException(404, "not found")
    brand = brand_for(dict(account))
    return HTMLResponse(flinks.build_landing_page_html(int(account["id"]), brand, handle))


@app.get("/books", response_class=HTMLResponse)
@app.get("/store", response_class=HTMLResponse)
def default_books_page() -> Any:
    account = q1("SELECT * FROM accounts WHERE status='active' ORDER BY id LIMIT 1") or q1(
        "SELECT * FROM accounts ORDER BY id LIMIT 1"
    )
    if not account:
        raise HTTPException(404, "no active storefront")
    brand = brand_for(dict(account))
    return HTMLResponse(flinks.build_landing_page_html(int(account["id"]), brand, str(account["handle"])))


def _esc(s: str) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ── conversion webhook ──────────────────────────────────────────────────────
@app.post("/c/{token}")
async def conversion_webhook(token: str, request: Request) -> Any:
    """Called by your storefront when a sale completes.

    Payload (all optional except value):
      {"value": 12.99, "currency": "USD", "product": "Clear Skin Reset",
       "ref": "order_123", "slug": "ab12cd3"}

    Selar, Gumroad and Payhip can all post a custom webhook; map their field
    names in docs/CONVERSIONS.md.
    """
    account_id = flinks.account_for_token(token)
    if account_id is None:
        raise HTTPException(404, "unknown token")

    try:
        body = await request.json()
    except Exception:
        form = await request.form()
        body = dict(form)

    value = body.get("value") or body.get("amount") or body.get("total") or 0
    try:
        value = float(str(value).replace("$", "").replace(",", ""))
    except ValueError:
        value = 0.0

    ad_id_raw = body.get("ad_id")
    ad_id = int(ad_id_raw) if ad_id_raw not in (None, "", 0, "0") else None

    result = flinks.record_conversion(
        account_id,
        value=value,
        currency=str(body.get("currency") or "USD")[:8],
        product=str(body.get("product") or body.get("product_name") or "")[:120],
        external_ref=str(body.get("ref") or body.get("order_id")
                         or body.get("id") or "")[:120],
        slug=str(body.get("slug") or "")[:32],
        ad_id=ad_id,
        event_id=str(body.get("event_id") or "")[:64],
        fbclid=str(body.get("fbclid") or "")[:120],
        fbp=str(body.get("fbp") or "")[:120],
        email=str(body.get("email") or "")[:120],
    )
    return {"ok": True, **result}


# ── Instagram webhook ───────────────────────────────────────────────────────
@app.get("/webhooks/instagram", response_class=PlainTextResponse)
def verify_webhook(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_challenge: str = Query("", alias="hub.challenge"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
) -> Any:
    expected = settings().meta_webhook_verify_token
    if hub_mode == "subscribe" and expected and hub_verify_token == expected:
        return PlainTextResponse(hub_challenge)
    raise HTTPException(403, "verification failed")


@app.post("/webhooks/instagram")
async def instagram_webhook(request: Request) -> Any:
    """Live comment events — makes the DM funnel respond in seconds rather
    than on the 5-minute poll. Signature-verified against the app secret."""
    raw = await request.body()
    secret = settings().meta_app_secret
    sig = request.headers.get("x-hub-signature-256", "")
    if secret:
        expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            log_event("webhook signature rejected", level="warn", scope="webhook")
            raise HTTPException(403, "bad signature")

    try:
        payload = json.loads(raw)
    except ValueError:
        return {"ok": True}

    handled = 0
    for entry in payload.get("entry", []):
        ig_id = str(entry.get("id", ""))
        account = q1("SELECT * FROM accounts WHERE ig_user_id=?", (ig_id,))
        if not account:
            continue
        account = dict(account)

        for change in entry.get("changes", []):
            if change.get("field") != "comments":
                continue
            value = change.get("value") or {}
            comment_id = str(value.get("id", ""))
            text = str(value.get("text", ""))
            media_id = str((value.get("media") or {}).get("id", ""))
            user = str((value.get("from") or {}).get("username", ""))
            if not comment_id:
                continue

            post = q1(
                "SELECT id, topic FROM posts WHERE account_id=? AND ig_media_id=?",
                (account["id"], media_id),
            )
            ex(
                """INSERT OR IGNORE INTO comments(account_id,post_id,ig_media_id,
                       ig_comment,from_user,text,ts,handled,intent)
                   VALUES(?,?,?,?,?,?,?,0,'')""",
                (account["id"], post["id"] if post else None, media_id,
                 comment_id, user, text, now()),
            )

            if flags.dry_run():
                continue
            try:
                adapter = for_account(account)
                status = dm.process_comment(
                    account,
                    {"ig_comment": comment_id, "text": text, "from_user": user,
                     "post_topic": str((post or {}).get("topic") or "") if isinstance(post, dict) else str(post["topic"] or "") if post else ""},
                    adapter,
                )
                if status == "sent":
                    ex("UPDATE comments SET handled=1, intent='keyword' WHERE ig_comment=?",
                       (comment_id,))
                    handled += 1
            except Exception as exc:
                log_event(f"webhook funnel failed: {exc}", level="error", scope="webhook")

        # Handle direct Instagram inbox DMs (`entry[].messaging[]`)
        for ev in entry.get("messaging", []):
            msg_obj = ev.get("message") or {}
            if msg_obj.get("is_echo"):
                continue
            sender_id = str((ev.get("sender") or {}).get("id") or "")
            msg_id = str(msg_obj.get("mid") or "")
            text = str(msg_obj.get("text") or "").strip()
            if not sender_id or sender_id == ig_id or not msg_id or not text:
                continue
            if flags.dry_run():
                continue
            try:
                adapter = for_account(account)
                st = dm.process_direct_dm(
                    account,
                    {"sender_id": sender_id, "message_id": msg_id, "text": text},
                    adapter,
                )
                if st == "sent":
                    handled += 1
            except Exception as exc:
                log_event(f"webhook direct DM failed: {exc}", level="error", scope="webhook")

    return {"ok": True, "handled": handled}


# ══════════════════════════════════════════════════════════════════════════
#  API
# ══════════════════════════════════════════════════════════════════════════
def _llm_health() -> dict[str, Any]:
    """Provider health for the dashboard, never at the cost of the page.

    Same reasoning as the counter below: this is a diagnostic riding on the
    overview, so a provider module that throws must not take the dashboard
    down with it.
    """
    try:
        return dict(llm.model_health())
    except Exception:
        return {"provider": "", "chain": [], "benched": {},
                "offline": False, "providers": []}


def _offline_script_count() -> int:
    """How many queued posts the offline templates wrote.

    Defensive about its own column: this is a counter on the dashboard's
    busiest endpoint, and a database that has not taken the migration yet
    would otherwise turn a missing column into a 500 for the whole overview.
    """
    try:
        row = q1(
            "SELECT COUNT(*) n FROM posts WHERE written_offline=1 "
            "AND status IN ('planned','awaiting_approval','approved')"
        )
    except Exception:
        return 0
    return int((row or {"n": 0})["n"] or 0)


@app.get("/api/overview")
def api_overview(_: bool = Auth) -> Any:
    accounts = rows_to_dicts(q("SELECT * FROM accounts ORDER BY id"))
    out = []
    for a in accounts:
        aid = int(a["id"])
        latest = q1(
            """SELECT followers, reach_28d, captured_at FROM account_metrics
                WHERE account_id=? ORDER BY captured_at DESC LIMIT 1""", (aid,)
        )
        prev = q1(
            """SELECT followers FROM account_metrics
                WHERE account_id=? AND captured_at < ?
                ORDER BY captured_at DESC LIMIT 1""",
            (aid, now() - 7 * 86400),
        )
        queued = q1(
            """SELECT COUNT(*) n FROM posts WHERE account_id=?
                AND status IN ('planned','rendering','ready','awaiting_approval','approved')""",
            (aid,),
        )
        # Same shape as engage.needs_attention: handled=0 with an intent set
        # means the triage looked at it and deliberately left it for a person.
        needs_reply = q1(
            "SELECT COUNT(*) n FROM comments WHERE account_id=? AND handled=0 "
            "AND intent != ''",
            (aid,),
        )
        pending = q1(
            "SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='awaiting_approval'",
            (aid,),
        )
        published_7d = q1(
            """SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='published'
                AND published_at > ?""", (aid, now() - 7 * 86400),
        )
        try:
            from zoneinfo import ZoneInfo
            account_tz = ZoneInfo(str(a.get("timezone") or "UTC"))
        except Exception:
            account_tz = dt.timezone.utc
        local_day_start = int(dt.datetime.now(account_tz).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).timestamp())
        from .. import pipeline as _pipe
        ig_sync = _pipe.reconcile_instagram_state(dict(a), force=False, max_age_s=60)
        published_today = q1(
            """SELECT COUNT(*) n FROM posts
                WHERE account_id=? AND status='published' AND published_at>=?""",
            (aid, local_day_start),
        )
        stories_today = q1(
            """SELECT COUNT(*) n FROM posts
                WHERE account_id=? AND status='published' AND format='story' AND published_at>=?""",
            (aid, local_day_start),
        )
        db_today_n = int(published_today["n"]) if published_today else 0
        stories_today_n = int(stories_today["n"]) if stories_today else 0
        effective_today = max(db_today_n, int(ig_sync.get("ig_today_feed") or 0) + stories_today_n)
        reel_plays = q1(
            """SELECT COALESCE(SUM((SELECT CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END
                                     FROM metrics m
                                     WHERE m.post_id=p.id
                                     ORDER BY m.captured_at DESC, m.id DESC LIMIT 1)),0) n
                 FROM posts p
                WHERE p.account_id=? AND p.format='reel' AND p.status='published'""",
            (aid,),
        )
        metrics_state = q1(
            """SELECT MAX(m.captured_at) updated_at, COUNT(DISTINCT p.id) measured_posts,
                      COUNT(DISTINCT CASE WHEN p.format='reel' AND m.views_available=1
                                          THEN p.id END) measured_reels
                 FROM posts p JOIN metrics m ON m.id=(
                      SELECT id FROM metrics WHERE post_id=p.id
                       ORDER BY captured_at DESC, id DESC LIMIT 1)
                WHERE p.account_id=? AND p.status='published'""",
            (aid,),
        )
        stories_queued = q1(
            """SELECT COUNT(*) n FROM posts WHERE account_id=? AND format='story'
                 AND status IN ('planned','rendering','ready','awaiting_approval',
                                'approved','publishing')""",
            (aid,),
        )
        facebook_state = q(
            """SELECT status,COUNT(*) n FROM facebook_crossposts
                 WHERE account_id=? GROUP BY status""",
            (aid,),
        )
        # Why the cross-posts are blocked, not just how many. The reason is
        # the only actionable part -- a missing Page permission is fixed by
        # reconnecting, and until now it existed solely as a log line that
        # scrolled away while the Reels sat waiting.
        facebook_block = q1(
            """SELECT error FROM facebook_crossposts
                 WHERE account_id=? AND status='blocked'
                   AND COALESCE(error,'')!=''
                 ORDER BY updated_at DESC LIMIT 1""",
            (aid,),
        )
        rendered_ready = q1(
            """SELECT COUNT(*) n FROM posts WHERE account_id=?
                AND status IN ('ready','awaiting_approval','approved')
                AND media_json IS NOT NULL AND media_json != '' AND media_json != '[]'""",
            (aid,),
        )
        next_pub = q1(
            """SELECT MIN(scheduled_at) t FROM posts WHERE account_id=?
                AND status IN ('planned','rendering','ready','awaiting_approval','approved')
                AND scheduled_at > 0""",
            (aid,),
        )
        shield = ratelimit.health_status(aid)
        followers = int(latest["followers"]) if latest else 0
        expires = int(a.get("token_expires_at") or 0)
        token_days = round((expires - now()) / 86400) if expires > 0 else None
        out.append({
            "token_days_left": token_days,
            "token_never_expires": expires == -1,
            **{k: a[k] for k in ("id", "handle", "display_name", "adapter",
                                 "status", "autopilot", "timezone", "posts_per_day")},
            "facebook_crosspost": bool(a.get("facebook_crosspost", 1)),
            "facebook_page_linked": bool(a.get("fb_page_id")),
            "facebook_crosspost_counts": {str(r["status"]): int(r["n"]) for r in facebook_state},
            "facebook_block_reason": (
                str(facebook_block["error"] or "") if facebook_block else ""),
            "stories_queued": int(stories_queued["n"] or 0) if stories_queued else 0,
            "followers": followers,
            "posts_per_day": min(MAX_POSTS_PER_DAY, max(0.25, float(a.get("posts_per_day") or DEFAULT_POSTS_PER_DAY))),
            "followers_delta_7d": followers - int(prev["followers"]) if prev else None,
            "reach_28d": int(latest["reach_28d"]) if latest else 0,
            "profile_updated_at": int(latest["captured_at"] or 0) if latest else 0,
            "queued": int(queued["n"]) if queued else 0,
            # Flagged comments had no counter anywhere, so a medical question waiting
            # on a human sat in the Inbox with nothing to say it was there.
            "needs_reply": int(needs_reply["n"]) if needs_reply else 0,
            "awaiting_approval": int(pending["n"]) if pending else 0,
            "published_7d": int(published_7d["n"]) if published_7d else 0,
            "published_today": effective_today,
            "ig_synced_today": bool(ig_sync.get("live")),
            "reel_plays": int(reel_plays["n"]) if reel_plays else 0,
            "metrics_updated_at": int(metrics_state["updated_at"] or 0) if metrics_state else 0,
            "measured_posts": int(metrics_state["measured_posts"] or 0) if metrics_state else 0,
            "measured_reels": int(metrics_state["measured_reels"] or 0) if metrics_state else 0,
            "rendered_ready": int(rendered_ready["n"]) if rendered_ready else 0,
            "next_publish_at": int(next_pub["t"] or 0) if next_pub else 0,
            "shield": {
                "status": shield["status"],
                "cooldown_until": shield["cooldown_until"],
                "publish_burst": shield["publish_3h"],
                "publish_day": shield["publish_24h"],
            },
            # The direction of travel, not just where it stands. A growth
            # account's owner is asking "is this working", and a bare total
            # cannot answer that — reach sat on screen as "121" for days
            # while it climbed from 106.
            "movement": movement.account_movement(aid),
            "pace": movement.publishing_movement(aid),
            "library": atomizer.library_stats(aid),
            "revenue": flinks.revenue_summary(aid),
            "capabilities": effective_capabilities(a),
            "last_error": a.get("last_error", ""),
            # Only the look — the rest of the brand kit is not needed here.
            "brand": {
                k: v for k, v in (jload(a.get("brand_json"), {}) or {}).items()
                if k in ("palette", "layout", "name", "niche")
            },
        })

    return {
        "accounts": out,
        # Whether the scripts are currently being written by the model or by
        # the offline templates. model_health already knew; nothing asked it,
        # so a quota outage looked exactly like a normal day on the dashboard.
        "llm": {
            **_llm_health(),
            # The benching above lives in process memory, so a freshly
            # restarted server reports nothing wrong until its first failed
            # call. This count is written to the row when the script is made,
            # so it survives a restart and says what actually shipped.
            "offline_scripts": _offline_script_count(),
        },
        "paused": flags.paused(),
        "pause_reason": flags.pause_reason(),
        "dry_run": flags.dry_run(),
        "autopilot": _autopilot_enabled(accounts),
        "ad_dry_run": flags.ad_dry_run(),
        "ad_autopilot": flags.ad_autopilot(),
        "llm_provider": settings().llm_provider,
        "scheduler": scheduler.status(),
        "memory": memory.snapshot(),
        "config_gaps": _live_readiness_gaps(accounts),
        "version": __import__("cadence").__version__,
    }


def _account_gaps(accounts: list[dict[str, Any]]) -> list[str]:
    """Accounts that would fail the moment publishing went live.

    Without this, "Go live" is clickable with no credentials connected and
    every post fails one by one with an auth error.
    """
    active = [a for a in accounts if a.get("status") == "active"]
    gaps: list[str] = []
    if not active:
        gaps.append("Activate and connect an Instagram account before starting automatic publishing.")
    for a in active:
        handle = str(a.get("handle") or "account")
        if (a.get("adapter") or "graph") != "graph":
            gaps.append(f"@{handle} must use the official Instagram Graph connection for live publishing.")
            continue
        if not a.get("ig_user_id"):
            gaps.append(f"@{handle} is not connected to Instagram — open Settings → Connection.")
        if not a.get("token_enc"):
            gaps.append(f"@{handle} has no saved Instagram access token — reconnect it in Settings.")
        else:
            expires = int(a.get("token_expires_at") or 0)
            if expires == 0:
                gaps.append(f"@{handle}'s token expiry is unknown — reconnect it so Cadence can monitor renewal.")
            elif expires != -1 and expires <= now() + 7 * 86400:
                gaps.append(f"@{handle}'s access token expires within 7 days — reconnect it before going live.")
    return gaps


def _live_readiness_gaps(accounts: list[dict[str, Any]] | None = None) -> list[str]:
    if accounts is None:
        accounts = rows_to_dicts(q("SELECT * FROM accounts ORDER BY id"))
    gaps = settings().is_production_ready() + _account_gaps(accounts)
    if not scheduler.status().get("running"):
        gaps.append("The scheduler is stopped; automatic publishing cannot run.")
    return gaps


def _autopilot_enabled(accounts: list[dict[str, Any]] | None = None) -> bool:
    """Honor the system switch and any legacy account-level setting."""
    if flags.autopilot():
        return True
    if accounts is None:
        accounts = rows_to_dicts(q("SELECT status,autopilot FROM accounts"))
    return any(a.get("status") == "active" and bool(a.get("autopilot")) for a in accounts)


# ── accounts ────────────────────────────────────────────────────────────────
@app.post("/api/accounts")
def api_create_account(payload: dict = Body(...), _: bool = Auth) -> Any:
    handle = str(payload.get("handle", "")).strip().lstrip("@")
    if not handle:
        raise HTTPException(400, "handle required")
    if q1("SELECT 1 FROM accounts WHERE handle=?", (handle,)):
        raise HTTPException(409, "that handle already exists")

    brand = Brand(
        name=payload.get("display_name") or handle,
        handle=handle,
        palette=payload.get("palette") or "auto",
        niche=payload.get("niche") or "wellness",
    )
    account_id = ex(
        """INSERT INTO accounts(handle,display_name,adapter,timezone,posts_per_day,
               brand_json,status,created_at)
           VALUES(?,?,?,?,?,?,'draft',?)""",
        (handle, payload.get("display_name") or handle,
         payload.get("adapter") or "graph",
         payload.get("timezone") or "UTC",
         max(0.25, min(MAX_POSTS_PER_DAY, float(payload.get("posts_per_day") or DEFAULT_POSTS_PER_DAY))),
         jdump(brand.to_json()), now()),
    )

    if payload.get("blog_url"):
        ingest.add_source(account_id, payload["blog_url"], label="blog")

    return {"id": account_id, "handle": handle}


@app.patch("/api/accounts/{account_id}")
def api_update_account(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    allowed = {"display_name", "status", "timezone",
               "posts_per_day", "adapter", "use_trending_audio", "trial_rate",
               "facebook_crosspost"}
    existing = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not existing:
        raise HTTPException(404, "no such account")
    if payload.get("status") == "active" and not flags.dry_run():
        candidates = rows_to_dicts(q("SELECT * FROM accounts ORDER BY id"))
        for candidate in candidates:
            if int(candidate["id"]) == account_id:
                candidate["status"] = "active"
        gaps = _live_readiness_gaps(candidates)
        if gaps:
            raise HTTPException(409, "Account cannot go live: " + " ".join(gaps))
    sets, params = [], []
    if payload.get("handle"):
        new_handle = str(payload["handle"]).lstrip("@").strip().lower()
        if new_handle and not q1("SELECT 1 FROM accounts WHERE handle=? AND id!=?", (new_handle, account_id)):
            sets.append("handle=?")
            params.append(new_handle)
    for key, value in payload.items():
        if key in allowed:
            sets.append(f"{key}=?")
            if key in ("use_trending_audio", "facebook_crosspost"):
                params.append(int(bool(value)))
            elif key == "trial_rate":
                params.append(max(0.0, min(1.0, float(value))))
            elif key == "posts_per_day":
                params.append(max(0.25, min(MAX_POSTS_PER_DAY, float(value))))
            else:
                params.append(value)
    if sets:
        params.append(account_id)
        ex(f"UPDATE accounts SET {','.join(sets)} WHERE id=?", params)

    if "facebook_crosspost" in payload:
        from .. import facebook
        if bool(payload["facebook_crosspost"]):
            facebook.requeue_blocked(account_id)
        else:
            facebook.pause_pending(account_id)

    if "brand" in payload and isinstance(payload["brand"], dict):
        current = q1("SELECT brand_json FROM accounts WHERE id=?", (account_id,))
        before = jload(current["brand_json"] if current else "", {})
        merged = {**before, **payload["brand"]}
        ex("UPDATE accounts SET brand_json=? WHERE id=?", (jdump(merged), account_id))

        # A look change makes already-rendered media stale, so anything still
        # in the queue goes back for a re-render in the new style.
        if (merged.get("palette") != before.get("palette")
                or merged.get("layout") != before.get("layout")):
            ex(
                "UPDATE posts SET status='planned', media_json='[]' "
                "WHERE account_id=? AND status IN "
                "('ready','awaiting_approval','approved')",
                (account_id,),
            )

    invalidate(account_id)
    from .. import mongo_sync

    mongo_sync.push_async("account_update")
    return {"ok": True}


def _instagram_ids_in_use(account_id: int) -> dict[str, str]:
    return {str(r["ig_user_id"]): str(r["handle"]) for r in q(
        "SELECT ig_user_id,handle FROM accounts WHERE id!=? AND COALESCE(ig_user_id,'')!=''", (account_id,))}


@app.post("/api/accounts/{account_id}/connect")
def api_connect(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    """Store credentials and verify them against Instagram."""
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")

    adapter_name = payload.get("adapter") or account["adapter"]
    updates: list[tuple[str, Any]] = [("adapter", adapter_name)]

    if adapter_name == "graph":
        if payload.get("ig_user_id"):
            owner = _instagram_ids_in_use(account_id).get(str(payload["ig_user_id"]).strip())
            if owner:
                raise HTTPException(409, f"That Instagram account is already connected to @{owner} in Cadence.")
            updates.append(("ig_user_id", str(payload["ig_user_id"]).strip()))
        if payload.get("fb_page_id"):
            updates.append(("fb_page_id", str(payload["fb_page_id"]).strip()))
        if payload.get("access_token"):
            updates.append(("token_enc", encrypt(str(payload["access_token"]).strip())))
    elif adapter_name == "private":
        if not settings().enable_private_adapter:
            raise HTTPException(
                400,
                "The private adapter is disabled. It violates the Instagram Terms of "
                "Use and risks the account — see docs/ADAPTERS.md. Set "
                "CADENCE_ENABLE_PRIVATE_ADAPTER=true to override.",
            )
        if payload.get("password"):
            updates.append(("token_enc", encrypt(str(payload["password"]))))

    ex(
        f"UPDATE accounts SET {','.join(f'{k}=?' for k, _v in updates)} WHERE id=?",
        [v for _k, v in updates] + [account_id],
    )
    invalidate(account_id)

    fresh = dict(q1("SELECT * FROM accounts WHERE id=?", (account_id,)))  # type: ignore[arg-type]
    try:
        stats = for_account(fresh, fresh=True).verify()
    except AuthError as exc:
        ex("UPDATE accounts SET status='error', last_error=? WHERE id=?",
           (str(exc)[:300], account_id))
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(400, f"Could not verify: {exc}")

    # Long-lived Graph tokens last 60 days; System User tokens never expire (0).
    expires = now() + 60 * 86400 if adapter_name == "graph" else 0
    if adapter_name == "graph" and payload.get("access_token"):
        s = settings()
        if s.meta_app_id and s.meta_app_secret:
            try:
                import httpx as _hx

                dbg = _hx.get(
                    f"https://graph.facebook.com/{s.graph_version}/debug_token",
                    params={
                        "input_token": str(payload["access_token"]).strip(),
                        "access_token": f"{s.meta_app_id}|{s.meta_app_secret}",
                    },
                    timeout=8.0,
                ).json().get("data") or {}
                if dbg.get("is_valid") and "expires_at" in dbg:
                    expiries = [
                        int(dbg.get(key) or 0)
                        for key in ("expires_at", "data_access_expires_at")
                        if int(dbg.get(key) or 0) > 0
                    ]
                    expires = min(expiries) if expiries else -1
            except Exception:
                pass
    ex("UPDATE accounts SET status='active', last_error='', token_expires_at=? WHERE id=?",
       (expires, account_id))
    ex(
        """INSERT INTO account_metrics(account_id,captured_at,followers,following,
               media_count,reach_28d) VALUES(?,?,?,?,?,?)""",
        (account_id, now(), stats.followers, stats.following,
         stats.media_count, stats.reach_28d),
    )
    if adapter_name == "graph":
        from .. import facebook
        facebook.requeue_blocked(account_id)
    from .. import mongo_sync

    mongo_sync.push_async("connect")
    return {"ok": True, "followers": stats.followers,
            "media_count": stats.media_count,
            "conversion_webhook": f"{settings().public_url.rstrip('/')}/c/"
                                  f"{flinks.conversion_token(account_id)}"}


@app.post("/api/accounts/{account_id}/connect-token")
def api_connect_token(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    """Connect from one token, discovering the rest.

    The manual endpoint above needs an Instagram Business account id that Meta
    only hands out after three chained Graph calls, and a token the caller has
    already upgraded by hand. Every one of those steps fails the same opaque
    way. This takes the token straight out of Graph API Explorer and works the
    rest out, refusing to store anything if a permission Cadence depends on is
    missing - a connection that looks fine and cannot publish is worse than no
    connection at all.
    """
    from ..instagram import onboard

    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")

    token = str(payload.get("access_token") or "").strip()
    if not token:
        raise HTTPException(400, "access_token required")

    username = str(payload.get("username") or account["handle"] or "")
    found = onboard.connect(token, handle=username)
    if found.error:
        raise HTTPException(400, found.error)
    if found.missing:
        raise HTTPException(400, "The token is missing permissions Cadence needs: "
                                 + ", ".join(found.missing))

    chosen, problem = onboard.choose(found, username=username, ig_user_id=str(account["ig_user_id"] or ""),
                                     taken=_instagram_ids_in_use(account_id))
    if chosen is None:
        raise HTTPException(409, problem)
    new_h = chosen.username.lstrip("@").strip().lower() if chosen.username else ""
    if new_h and not q1("SELECT 1 FROM accounts WHERE handle=? AND id!=?", (new_h, account_id)):
        ex("UPDATE accounts SET handle=? WHERE id=?", (new_h, account_id))
    # Keep the Page unless discovery actually found one. onboard builds a
    # candidate with page_id=str(page.get("id") or ""), so a reconnect whose
    # response omits the Page would otherwise blank a working link - and
    # queue_for_post turns an empty fb_page_id into a 'blocked' row for every
    # Reel from then on, with cross-posting still showing as on. Reels that
    # went out before the reconnect, and none after it, is what that looks
    # like from the outside.
    from .. import facebook as _fb
    existing_page = str(account["fb_page_id"] or "").strip()
    page_id = _fb.page_after_reconnect(existing_page, chosen.page_id)
    if existing_page and not str(chosen.page_id or "").strip():
        log_event(
            "the reconnected token reported no Facebook Page; keeping the one "
            "already linked so cross-posting is not silently blocked",
            level="warn", scope="facebook", account_id=account_id,
        )
    ex("""UPDATE accounts SET adapter='graph', ig_user_id=?, fb_page_id=?, token_enc=?,
              token_expires_at=?, status='active', last_error='' WHERE id=?""",
       (chosen.ig_user_id, page_id, encrypt(found.token),
        found.expires_at or -1, account_id))
    invalidate(account_id)

    fresh = dict(q1("SELECT * FROM accounts WHERE id=?", (account_id,)))  # type: ignore[arg-type]
    try:
        stats = for_account(fresh, fresh=True).verify()
    except AuthError as exc:
        ex("UPDATE accounts SET status='error', last_error=? WHERE id=?",
           (str(exc)[:300], account_id))
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(400, f"Could not verify: {exc}")

    ex(
        """INSERT INTO account_metrics(account_id,captured_at,followers,following,
               media_count,reach_28d) VALUES(?,?,?,?,?,?)""",
        (account_id, now(), stats.followers, stats.following,
         stats.media_count, stats.reach_28d),
    )
    from .. import facebook
    facebook.requeue_blocked(account_id)
    from .. import mongo_sync

    mongo_sync.push_async("connect_token")
    return {
        "ok": True,
        "username": chosen.username,
        "ig_user_id": chosen.ig_user_id,
        "followers": stats.followers,
        "media_count": stats.media_count,
        "long_lived": found.long_lived,
        "expires_at": found.expires_at,
        "audio_ok": found.audio_ok,
        "audio_note": found.audio_note,
        "facebook_crosspost_ready": bool(
            chosen.page_id and "pages_manage_posts" not in found.missing_optional
        ),
        "missing_optional": found.missing_optional,
        "other_accounts": [c.username for c in found.candidates[1:]],
        "conversion_webhook": f"{settings().public_url.rstrip('/')}/c/"
                              f"{flinks.conversion_token(account_id)}",
    }


@app.delete("/api/accounts/{account_id}")
def api_delete_account(account_id: int, _: bool = Auth) -> Any:
    ex("DELETE FROM accounts WHERE id=?", (account_id,))
    invalidate(account_id)
    from .. import mongo_sync

    mongo_sync.push_async("account_update")
    return {"ok": True}


# ── sources & library ───────────────────────────────────────────────────────
@app.get("/api/accounts/{account_id}/sources")
def api_sources(account_id: int, _: bool = Auth) -> Any:
    return {
        "sources": rows_to_dicts(q("SELECT * FROM sources WHERE account_id=?", (account_id,))),
        "library": atomizer.library_stats(account_id),
    }


@app.post("/api/accounts/{account_id}/sources")
def api_add_source(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    url = str(payload.get("url", "")).strip()
    if not url:
        raise HTTPException(400, "url required")
    source_id = ingest.add_source(account_id, url, label=payload.get("label", ""))
    source = dict(q1("SELECT * FROM sources WHERE id=?", (source_id,)))  # type: ignore[arg-type]
    result = ingest.poll_source(source)
    if payload.get("backfill"):
        result["backfilled"] = ingest.backfill_source(source, max_pages=6)
    atoms = atomizer.atomise_pending(account_id, limit=60 if payload.get("backfill") else 30)
    catalog = ingest.sync_account_catalog(account_id, blog_url=url) if payload.get("backfill") else {}
    from .. import mongo_sync

    mongo_sync.push_async("source")
    return {"ok": True, "source_id": source_id, "atoms": atoms, "catalog": catalog, **result}


@app.post("/api/accounts/{account_id}/sync-catalog")
def api_sync_catalog(account_id: int, _: bool = Auth) -> Any:
    if not q1("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(404, "no such account")
    return {"ok": True, **ingest.sync_account_catalog(account_id)}


@app.post("/api/accounts/{account_id}/atomise")
def api_atomise(account_id: int, _: bool = Auth) -> Any:
    created = atomizer.atomise_pending(account_id, limit=40)
    enriched = atomizer.enrich_with_llm(account_id, batch=12)
    return {"atoms": created, "enriched": enriched,
            "library": atomizer.library_stats(account_id)}


@app.get("/api/accounts/{account_id}/atoms")
def api_atoms(account_id: int, kind: str = "", limit: int = 60, _: bool = Auth) -> Any:
    sql = "SELECT * FROM atoms WHERE account_id=?"
    params: list[Any] = [account_id]
    if kind:
        sql += " AND kind=?"
        params.append(kind)
    sql += " ORDER BY quality DESC, id DESC LIMIT ?"
    params.append(limit)
    return {"atoms": rows_to_dicts(q(sql, params))}


# ── posts ───────────────────────────────────────────────────────────────────
@app.get("/api/accounts/{account_id}/posts")
def api_posts(account_id: int, status: str = "", limit: int = 60, _: bool = Auth) -> Any:
    sql = "SELECT * FROM posts WHERE account_id=?"
    params: list[Any] = [account_id]
    if status:
        sql += " AND status IN (" + ",".join("?" * len(status.split(","))) + ")"
        params.extend(status.split(","))
    sql += """ ORDER BY
        CASE
            WHEN status='awaiting_approval' THEN 0
            WHEN status IN ('approved','ready','rendering','publishing') THEN 1
            WHEN status='planned' THEN 2
            ELSE 3
        END ASC,
        CASE
            WHEN status IN ('published','failed','skipped') THEN -scheduled_at
            ELSE scheduled_at
        END ASC LIMIT ?"""
    params.append(limit)

    posts = []
    for row in q(sql, params):
        post = dict(row)
        source = q1("SELECT title,url FROM articles WHERE id=?", (post.get("article_id"),)) if post.get("article_id") else None
        post["source_title"] = source["title"] if source else ""
        post["source_url"] = source["url"] if source else ""
        post["hashtags"] = jload(post.pop("hashtags_json"), [])
        post["slides"] = jload(post.pop("slides_json"), [])
        post["audio"] = jload(post.pop("audio_json", ""), {})
        media = jload(post.pop("media_json"), [])
        post["media"] = [_media_url(m) for m in media]
        gp = str(post.get("gif_path") or "")
        post["gif_url"] = _media_url(gp) if gp else ""
        metric = q1(
            "SELECT * FROM metrics WHERE post_id=? ORDER BY captured_at DESC LIMIT 1",
            (post["id"],),
        )
        post["metrics"] = row_to_dict(metric)
        crosspost = q1(
            "SELECT status,error,facebook_post_id FROM facebook_crossposts WHERE post_id=?",
            (post["id"],),
        )
        post["facebook_crosspost_status"] = str(crosspost["status"]) if crosspost else ""
        post["facebook_crosspost_error"] = str(crosspost["error"] or "") if crosspost else ""
        post["facebook_post_id"] = str(crosspost["facebook_post_id"] or "") if crosspost else ""
        rev = q1("SELECT COALESCE(SUM(value),0) v FROM conversions WHERE post_id=?",
                 (post["id"],))
        post["revenue"] = round(float(rev["v"]) if rev else 0.0, 2)
        posts.append(post)
    return {"posts": posts}


@app.post("/api/posts/{post_id}/approve")
def api_approve(post_id: int, payload: dict = Body(default={}), _: bool = Auth) -> Any:
    post = q1("SELECT status,review_note,error FROM posts WHERE id=?", (post_id,))
    if not post:
        raise HTTPException(404, "no such post")
    if str(post["error"] or "").startswith("PUBLISH_UNCERTAIN:"):
        raise HTTPException(409, "Check Instagram first; use the confirmed retry action only if this post is absent.")
    if post["review_note"] and not payload.get("source_reviewed"):
        raise HTTPException(409, "Review the source and confirm before approving this post.")
    if post["status"] not in ("awaiting_approval", "ready", "failed"):
        raise HTTPException(409, "This post is not waiting for approval.")
    with tx() as conn:
        changed = conn.execute(
            """UPDATE posts SET status='approved', error=''
                 WHERE id=? AND status IN ('awaiting_approval','ready','failed')""",
            (post_id,),
        ).rowcount
    if changed != 1:
        raise HTTPException(409, "This post changed while you were reviewing it.")
    from .. import mongo_sync
    mongo_sync.push_async("post_approve")
    return {"ok": True}


@app.post("/api/posts/{post_id}/retry-uncertain")
def api_retry_uncertain(post_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    if not payload.get("confirmed_not_published"):
        raise HTTPException(400, "Confirm that you checked Instagram and this post is not live.")
    post = q1("SELECT status,error FROM posts WHERE id=?", (post_id,))
    if not post:
        raise HTTPException(404, "no such post")
    if post["status"] != "failed" or not str(post["error"] or "").startswith("PUBLISH_UNCERTAIN:"):
        raise HTTPException(409, "This post is not waiting on a publish-outcome check.")
    with tx() as conn:
        claimed = conn.execute(
            """UPDATE posts SET status='approved', scheduled_at=?, attempts=0,
                      error='', review_note='', publish_started_at=0
                 WHERE id=? AND status='failed' AND error GLOB 'PUBLISH_UNCERTAIN:*'""",
            (now(), post_id),
        )
        if claimed.rowcount != 1:
            raise HTTPException(409, "This post changed while you were reviewing it.")
    ok = publish_post(post_id)
    current = row_to_dict(q1("SELECT status,error,permalink FROM posts WHERE id=?", (post_id,)))
    return {"ok": ok, **current}


@app.post("/api/posts/{post_id}/skip")
def api_skip(post_id: int, _: bool = Auth) -> Any:
    ex("UPDATE posts SET status='skipped' WHERE id=?", (post_id,))
    from .. import mongo_sync
    mongo_sync.push_async("post_skip")
    return {"ok": True}


@app.post("/api/posts/{post_id}/publish")
def api_publish_now(post_id: int, _: bool = Auth) -> Any:
    post = q1("SELECT status,review_note,account_id FROM posts WHERE id=?", (post_id,))
    if not post:
        raise HTTPException(404, "no such post")
    if post["review_note"] and post["status"] != "approved":
        raise HTTPException(409, "This post needs a source review. Approve it after reviewing, then publish it.")
    if post["status"] not in ("approved", "ready", "awaiting_approval"):
        raise HTTPException(409, "This post is not ready to publish.")
    if flags.dry_run():
        raise HTTPException(409, "Live publishing is off. Resolve setup items and enable it first.")
    if flags.paused():
        raise HTTPException(409, "Publishing is paused. Resume the system first.")
    gaps = _live_readiness_gaps()
    if gaps:
        raise HTTPException(409, "Live publishing is blocked: " + " ".join(gaps))
    account = q1("SELECT status FROM accounts WHERE id=?", (post["account_id"],))
    if not account or account["status"] != "active":
        raise HTTPException(409, "Activate this account before publishing.")
    ex(
        """UPDATE posts SET scheduled_at=? WHERE id=?
             AND status IN ('approved','ready','awaiting_approval')""",
        (now(), post_id),
    )
    ok = publish_post(post_id)
    post = row_to_dict(q1("SELECT status,error,permalink FROM posts WHERE id=?", (post_id,)))
    return {"ok": ok, **post}


@app.post("/api/posts/{post_id}/render")
def api_render(post_id: int, background: int = Query(default=0), _: bool = Auth) -> Any:
    row = q1("SELECT format,status,error FROM posts WHERE id=?", (post_id,))
    if not row:
        raise HTTPException(404, "no such post")
    if str(row["error"] or "").startswith("PUBLISH_UNCERTAIN:"):
        raise HTTPException(409, "Check Instagram first; re-rendering could create a duplicate post.")
    ex("UPDATE posts SET status='planned', error='' WHERE id=?", (post_id,))
    if background:
        import threading

        threading.Thread(target=render_post, args=(post_id,), daemon=True).start()
        return {"ok": True, "status": "rendering", "async": True, "media": []}
    ok = render_post(post_id)
    post = row_to_dict(q1("SELECT status,error,media_json FROM posts WHERE id=?", (post_id,)))
    media = jload(post.pop("media_json", ""), [])
    return {"ok": ok, **post, "media": [_media_url(m) for m in media]}


@app.patch("/api/posts/{post_id}")
def api_edit_post(post_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
    if not post:
        raise HTTPException(404, "no such post")
    if post["status"] in ("published", "skipped", "rendering", "publishing"):
        raise HTTPException(409, "This post can no longer be edited in the queue.")
    if str(post["error"] or "").startswith("PUBLISH_UNCERTAIN:"):
        raise HTTPException(409, "Check Instagram and resolve the uncertain publish before editing this post.")
    sets, params = [], []
    caption = str(payload.get("caption", post["caption"]))[:2200]
    slides = payload.get("slides", jload(post["slides_json"], []))
    if "caption" in payload:
        sets.append("caption=?")
        params.append(caption)
    if "scheduled_at" in payload:
        sets.append("scheduled_at=?")
        params.append(int(payload["scheduled_at"]))
    if "slides" in payload:
        sets.append("slides_json=?")
        params.append(jdump(slides))
        sets.append("status=?")
        params.append("planned")      # slides changed → needs a re-render
    if "caption" in payload or "slides" in payload:
        reviewed_text = "\n".join((str(post["title"]), caption, jdump(slides)))
        claim_flags = captions.content_review_flags(reviewed_text)
        account = q1("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
        banned = brand_for(dict(account)).banned_words if account else []
        _, changed = captions.scrub_claims(reviewed_text, banned)
        if claim_flags:
            review_note = "Health or results wording needs a source check: " + ", ".join(claim_flags[:4])
        elif any(word in banned for word in changed):
            review_note = "Caption wording includes a brand-restricted term; review before publishing."
        else:
            review_note = ""
        sets.append("review_note=?")
        params.append(review_note)
        if "slides" not in payload and post["status"] in (
            "ready", "approved", "awaiting_approval"
        ):
            sets.append("status=?")
            params.append("awaiting_approval")
    if not sets:
        return {"ok": False, "detail": "nothing to update"}
    params.append(post_id)
    ex(f"UPDATE posts SET {','.join(sets)} WHERE id=?", params)
    return {"ok": True}


@app.post("/api/accounts/{account_id}/plan")
def api_plan(account_id: int, payload: dict = Body(default={}), _: bool = Auth) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    brand = brand_for(dict(account))
    if payload.get("count"):
        mode = str(payload.get("mode") or payload.get("format") or "reel").lower()
        if mode not in ("reel", "carousel", "mixed"):
            mode = "reel"
        lock = _batch_lock(account_id)
        if not lock.acquire(blocking=False):
            raise HTTPException(
                409,
                "A batch is already being prepared for this account. Wait for it to finish, then refresh Posts.",
            )
        try:
            try:
                out = strategy.generate_batch(
                    account_id, brand,
                    count=int(payload["count"]),
                    days=int(payload.get("days", 1)),
                    mode=mode,
                    until_ts=(int(payload["until_ts"]) if payload.get("until_ts") else None),
                )
            except Exception as exc:
                log_event(
                    f"{mode} batch planning failed ({type(exc).__name__}): {exc}\n"
                    f"{traceback.format_exc()[:1800]}",
                    level="error", scope="planner", account_id=account_id,
                )
                raise HTTPException(
                    500,
                    "Cadence could not prepare this batch. The cause is recorded in Results → Events.",
                ) from exc

            if out.get("created", 0):
                # Render now when the server has room. If a worker thread cannot
                # start, leave rows planned; the regular scheduler will render
                # them on its next pass instead of turning a saved batch into a
                # misleading HTTP 500.
                try:
                    threading.Thread(
                        target=pipeline.job_render,
                        kwargs={"limit": min(4, int(out["created"]))},
                        daemon=True,
                        name="cadence-batch-render",
                    ).start()
                except Exception as exc:
                    out["render_deferred"] = True
                    log_event(
                        f"batch created but immediate render could not start: {exc}",
                        level="warn", scope="planner", account_id=account_id,
                    )
            from .. import mongo_sync

            try:
                mongo_sync.push_async("batch_plan")
            except Exception as exc:
                log_event(
                    f"batch created but snapshot sync could not start: {exc}",
                    level="warn", scope="persistence", account_id=account_id,
                )
            return out
        finally:
            lock.release()
    created = strategy.plan_ahead(
        account_id, brand,
        days=int(payload.get("days", 3)),
    )
    from .. import mongo_sync

    mongo_sync.push_async("plan")
    return {"planned": created}


# ── links, funnel, analytics ────────────────────────────────────────────────
@app.get("/api/accounts/{account_id}/links")
def api_links(account_id: int, _: bool = Auth) -> Any:
    acct = q1("SELECT handle FROM accounts WHERE id=?", (account_id,))
    handle = str(acct["handle"]) if acct else ""
    base_url = settings().public_url.rstrip("/")
    return {
        "links": flinks.link_stats(account_id),
        "bio_url": flinks.bio_url(handle),
        "books_url": f"{base_url}/books/{handle.lstrip('@')}" if handle else f"{base_url}/books",
        "conversion_webhook": f"{base_url}/c/{flinks.conversion_token(account_id)}",
    }


@app.get("/api/accounts/{account_id}/blog/latest")
def api_blog_latest(account_id: int, _: bool = Auth) -> Any:
    """The newest blog post, and the link that always points at it.

    This is what the dashboard polls to raise the "new on the blog" alert, so
    it carries `announced_at` — the timestamp of the event the ingest job
    wrote — rather than only the article's own publication date. A post the
    blog backdates should still read as new the day Cadence first saw it.
    """
    article = flinks.latest_article(account_id)
    link = flinks.latest_link(account_id)
    ev = q1(
        "SELECT ts, message FROM events WHERE scope='blog' AND level='info' "
        "ORDER BY id DESC LIMIT 1"
    )
    return {
        "article": article,
        "link": link,
        "sticker_url": link["short_url"] if link else "",
        "announced_at": int(ev["ts"]) if ev else 0,
        "pointing_at_latest": bool(
            article and link and link.get("target_url") == article.get("url")
        ),
    }


@app.post("/api/accounts/{account_id}/blog/latest/refresh")
def api_blog_latest_refresh(account_id: int, _: bool = Auth) -> Any:
    """Point the sticker link at the newest post now, without waiting 3 hours.

    Creates the link the first time, which is how the owner gets a URL to
    paste into the Story sticker and the bio in the first place.
    """
    article = flinks.latest_article(account_id)
    if not article or not article.get("url"):
        raise HTTPException(
            400,
            "No blog posts have been ingested yet. Run the ingest job first, "
            "or add the blog under Settings as a source.",
        )
    link = flinks.point_latest_link(
        account_id, url=str(article["url"]), title=str(article.get("title") or ""),
    )
    return {
        "ok": True,
        "link": link,
        "sticker_url": flinks.short_url(str(link["slug"])),
        "title": article.get("title") or "",
    }


@app.get("/api/accounts/{account_id}/landing-html")
def api_landing_html(account_id: int, _: bool = Auth) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    brand = brand_for(dict(account))
    handle = str(account["handle"])
    base_url = settings().public_url.rstrip("/")
    html = flinks.build_landing_page_html(account_id, brand, handle, standalone=True)
    return {
        "html": html,
        "live_url": flinks.bio_url(handle),
        "books_url": f"{base_url}/books/{handle.lstrip('@')}",
    }


@app.post("/api/accounts/{account_id}/funnel/sync")
def api_sync_funnel(account_id: int, _: bool = Auth) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    brand = brand_for(dict(account))
    dm.reconcile_book_rules(account_id, brand)
    from .. import mongo_sync
    mongo_sync.push_async("funnel_sync")
    return {"ok": True, **dm.funnel_stats(account_id)}


@app.post("/api/accounts/{account_id}/links")
def api_create_link(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    url = str(payload.get("target_url", "")).strip()
    if not url:
        raise HTTPException(400, "target_url required")
    return flinks.create_link(
        account_id, url,
        label=payload.get("label", ""),
        product=payload.get("product", ""),
        price=float(payload.get("price") or 0),
        in_bio=bool(payload.get("in_bio")),
        bio_order=int(payload.get("bio_order") or 0),
    )


@app.delete("/api/links/{link_id}")
def api_delete_link(link_id: int, _: bool = Auth) -> Any:
    ex("DELETE FROM links WHERE id=?", (link_id,))
    return {"ok": True}


@app.get("/api/accounts/{account_id}/funnel")
def api_funnel(account_id: int, _: bool = Auth) -> Any:
    return {
        **dm.funnel_stats(account_id),
        "engagement": engage.engagement_stats(account_id),
        "needs_attention": engage.needs_attention(account_id),
    }


@app.post("/api/accounts/{account_id}/dm-rules")
def api_create_rule(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    keyword = str(payload.get("keyword", "")).strip()
    reply = str(payload.get("reply_text", "")).strip()
    if not keyword or not reply:
        raise HTTPException(400, "keyword and reply_text required")
    rule_id = dm.create_rule(
        account_id, keyword, reply_text=reply,
        link_id=payload.get("link_id"),
        cap_per_day=int(payload.get("cap_per_day") or 150),
    )
    return {"id": rule_id}


@app.delete("/api/dm-rules/{rule_id}")
def api_delete_rule(rule_id: int, _: bool = Auth) -> Any:
    ex("DELETE FROM dm_rules WHERE id=?", (rule_id,))
    return {"ok": True}


@app.post("/api/comments/{comment_id}/handled")
def api_mark_handled(comment_id: int, _: bool = Auth) -> Any:
    engage.mark_handled(comment_id)
    return {"ok": True}


@app.get("/api/accounts/{account_id}/audio")
def api_audio(account_id: int, _: bool = Auth) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    caps = effective_capabilities(dict(account))
    tracks = rows_to_dicts(q(
        """SELECT audio_id,title,artist,duration_ms,trending_rank,used_count,
                  trials, (CASE WHEN trials>0 THEN reward_sum/trials ELSE 0 END) AS est
             FROM audio_tracks WHERE account_id=?
            ORDER BY trending_rank ASC LIMIT 40""",
        (account_id,),
    ))
    return {
        **audio.library_status(account_id),
        "tracks": tracks,
        "viral": audio.viral_now(account_id),
        "top": audio.top_tracks(account_id),
        "supported": caps.get("trending_audio", False),
        "use_trending_audio": bool(account["use_trending_audio"]),
        "trial_rate": float(account["trial_rate"]),
        "trial_supported": caps.get("trial_reels", False),
    }


@app.post("/api/accounts/{account_id}/audio/refresh")
def api_audio_refresh(account_id: int, _: bool = Auth) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    try:
        if len(audio.load_local_library()) < 2:
            audio.sync_free_viral_tracks()
    except Exception:
        pass
    try:
        adapter = for_account(dict(account))
    except Exception as exc:
        raise HTTPException(400, f"adapter unavailable: {exc}")
    cached = audio.refresh_trending(dict(account), adapter, force=True)
    return {"cached": cached, **audio.library_status(account_id)}


@app.get("/api/accounts/{account_id}/audio/search")
def api_audio_search(
    account_id: int, q_str: str = "", audio_type: str = "", limit: int = 24,
    q: str = "", _: bool = Auth,
) -> Any:
    account = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not account:
        raise HTTPException(404, "no such account")
    try:
        adapter = for_account(dict(account))
    except Exception:
        adapter = None
    query = q or q_str
    tracks = audio.search_viral_zone(
        account_id, adapter, query=query, audio_type=audio_type, limit=limit,
    )
    return {"tracks": tracks, "query": query}


@app.post("/api/posts/{post_id}/audio")
def api_assign_post_audio(post_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    audio_id = str(payload.get("audio_id") or "").strip()
    if not audio_id:
        raise HTTPException(400, "audio_id required")
    mix_mode = str(payload.get("mix_mode") or "voice_bed")
    try:
        assigned = audio.assign_post_audio(post_id, audio_id, mix_mode=mix_mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "audio": assigned}


@app.get("/api/posts/{post_id}/music-preview")
def api_post_music_preview(post_id: int, _: bool = Auth) -> Any:
    """Serve cached IG track preview or commercial-safe bed for Studio Screening Room."""
    row = q1("SELECT topic, audio_json FROM posts WHERE id=?", (post_id,))
    if not row:
        raise HTTPException(404, "post not found")
    choice = audio.AudioChoice.from_json(jload(row["audio_json"], {}) or {})
    path_str, _title = audio.preview_bed_path(choice, topic=str(row["topic"] or "general"))
    if not path_str or not pathlib.Path(path_str).exists():
        raise HTTPException(404, "no preview audio available")
    ctype = mimetypes.guess_type(path_str)[0] or "audio/mp4"
    return FileResponse(path_str, media_type=ctype, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/accounts/{account_id}/analytics")
def api_analytics(account_id: int, days: int = 30, _: bool = Auth) -> Any:
    days = max(1, min(90, int(days)))
    since = now() - days * 86400
    growth = rows_to_dicts(q(
        """SELECT captured_at, followers, reach_28d FROM account_metrics
            WHERE account_id=? AND captured_at > ? ORDER BY captured_at""",
        (account_id, since),
    ))
    # Insights are cumulative snapshots. Use only each post's newest snapshot,
    # otherwise frequently measured posts are counted several times.
    by_format = rows_to_dicts(q(
        """WITH latest AS (
                 SELECT m.* FROM metrics m
                  WHERE m.id=(SELECT id FROM metrics WHERE post_id=m.post_id
                               ORDER BY captured_at DESC, id DESC LIMIT 1)
             )
             SELECT p.format,
                    COUNT(DISTINCT p.id) posts,
                    COUNT(m.id) measured_posts,
                    AVG(m.reach) avg_reach,
                    AVG(m.saves) avg_saves,
                    AVG(m.shares) avg_shares,
                    AVG(m.skip_rate) avg_skip_rate,
                    COUNT(m.skip_rate) skip_samples,
                    SUM(m.reach) reach,
                    SUM(CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END) plays,
                    COUNT(CASE WHEN p.format='reel' AND m.views_available=1 THEN 1 END) measured_reels,
                    MAX(m.captured_at) metrics_updated_at
               FROM posts p LEFT JOIN latest m ON m.post_id=p.id
              WHERE p.account_id=? AND p.status='published' AND p.published_at > ?
              GROUP BY p.format""",
        (account_id, since),
    ))
    performance = q1(
        """WITH latest AS (
                 SELECT m.* FROM metrics m
                  WHERE m.id=(SELECT id FROM metrics WHERE post_id=m.post_id
                               ORDER BY captured_at DESC, id DESC LIMIT 1)
             )
             SELECT COUNT(DISTINCT p.id) published_posts,
                    COUNT(m.id) measured_posts,
                    COALESCE(SUM(m.reach),0) reach,
                    COALESCE(SUM(CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END),0) plays,
                    COUNT(CASE WHEN p.format='reel' AND m.views_available=1 THEN 1 END) measured_reels,
                    COALESCE(SUM(m.likes),0) likes,
                    COALESCE(SUM(m.comments),0) comments,
                    COALESCE(SUM(m.saves),0) saves,
                    COALESCE(SUM(m.shares),0) shares,
                    AVG(m.skip_rate) skip_rate,
                    COUNT(m.skip_rate) skip_samples,
                    AVG(CASE WHEN p.format='reel' AND m.watch_s>0 THEN m.watch_s END) avg_watch_s,
                    COUNT(CASE WHEN p.format='reel' AND m.watch_s>0 THEN 1 END) watch_samples,
                    COALESCE(SUM(m.follows),0) follows,
                    COALESCE(SUM(m.profile_taps),0) profile_taps,
                    MAX(m.captured_at) metrics_updated_at
               FROM posts p LEFT JOIN latest m ON m.post_id=p.id
              WHERE p.account_id=? AND p.status='published' AND p.published_at > ?""",
        (account_id, since),
    )
    return {
        "days": days,
        "growth": growth,
        "by_format": by_format,
        "performance": row_to_dict(performance) or {},
        "arms": strategy.leaderboard(account_id),
        "creative_tests": strategy.treatment_results(account_id),
        "format_mix": strategy.current_format_mix(account_id),
        "revenue": flinks.revenue_summary(account_id, days),
        "top_posts": flinks.top_earning_posts(account_id),
        "rate_limits": ratelimit.usage(account_id),
    }


def _hydrate_studio_post(row: Any, tz: Any, curve_map: dict[int, dict[str, Any]]) -> dict[str, Any]:
    post = dict(row)
    post["hashtags"] = jload(post.pop("hashtags_json", ""), [])
    post["slides"] = jload(post.pop("slides_json", ""), [])
    post["audio"] = jload(post.pop("audio_json", ""), {})
    media = jload(post.pop("media_json", ""), [])
    post["media"] = [_media_url(m) for m in media]
    gp = str(post.get("gif_path") or "")
    post["gif_url"] = _media_url(gp) if gp else ""
    sched = int(post.get("scheduled_at") or 0)
    if sched > 0:
        local_dt = dt.datetime.fromtimestamp(sched, tz=tz)
        h = local_dt.hour
        slot_info = curve_map.get(h, {})
        post["local_hour"] = h
        post["local_time"] = local_dt.strftime("%H:%M")
        post["local_day"] = local_dt.strftime("%a %b %d")
        post["slot_pct"] = int(slot_info.get("pct", 70))
        post["slot_tier"] = str(slot_info.get("tier", "good"))
        post["slot_window"] = str(slot_info.get("window", ""))
    else:
        post["local_hour"] = None
        post["local_time"] = ""
        post["local_day"] = ""
        post["slot_pct"] = 0
        post["slot_tier"] = "offpeak"
        post["slot_window"] = ""
    return post


@app.get("/api/accounts/{account_id}/studio")
def api_studio(account_id: int, _: bool = Auth) -> Any:
    acct = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acct:
        raise HTTPException(404, "no such account")

    tz = strategy._account_tz(account_id)
    hours = strategy.hour_attention_scores(account_id)
    curve_map = {int(h["hour"]): h for h in hours}

    # Count upcoming scheduled posts pinned on each local hour (next 48h + active queue)
    sched_rows = q(
        """SELECT id, title, format, status, scheduled_at
             FROM posts
            WHERE account_id=?
              AND status IN ('planned','rendering','ready','awaiting_approval','approved','publishing')
            ORDER BY scheduled_at ASC LIMIT 40""",
        (account_id,),
    )
    pinned_by_hour: dict[int, list[dict[str, Any]]] = {h: [] for h in range(24)}
    for r in sched_rows:
        ts = int(r["scheduled_at"] or 0)
        if ts <= 0:
            continue
        ldt = dt.datetime.fromtimestamp(ts, tz=tz)
        pinned_by_hour[ldt.hour].append({
            "id": int(r["id"]),
            "title": r["title"],
            "format": r["format"],
            "status": r["status"],
            "time": ldt.strftime("%H:%M"),
            "day": ldt.strftime("%b %d"),
        })
    for h in hours:
        h["pinned"] = pinned_by_hour.get(int(h["hour"]), [])

    counts_rows = q(
        "SELECT status, COUNT(*) n FROM posts WHERE account_id=? GROUP BY status",
        (account_id,),
    )
    counts = {str(r["status"]): int(r["n"]) for r in counts_rows}

    rendered_rows = q(
        """SELECT * FROM posts
            WHERE account_id=? AND status IN ('ready','awaiting_approval','approved')
              AND media_json IS NOT NULL AND media_json != '' AND media_json != '[]'
            ORDER BY scheduled_at ASC, id ASC LIMIT 12""",
        (account_id,),
    )
    upcoming_rows = q(
        """SELECT * FROM posts
            WHERE account_id=? AND status IN ('planned','rendering','publishing')
            ORDER BY scheduled_at ASC LIMIT 8""",
        (account_id,),
    )
    seen_ids: set[int] = set()
    showcase: list[dict[str, Any]] = []
    for row in list(rendered_rows) + list(upcoming_rows):
        pid = int(row["id"])
        if pid in seen_ids:
            continue
        seen_ids.add(pid)
        showcase.append(_hydrate_studio_post(row, tz, curve_map))

    trials_row = q1("SELECT COALESCE(SUM(trials),0) t FROM arms WHERE account_id=?", (account_id,))
    total_trials = int(trials_row["t"] or 0) if trials_row else 0
    confidence = (
        "Locked In" if total_trials >= 25 else "Exploring" if total_trials >= 5 else "Warming Up"
    )

    raw_events = rows_to_dicts(q("SELECT * FROM events ORDER BY id DESC LIMIT 60"))
    events: list[dict[str, Any]] = []
    for e in raw_events:
        d = jload(e["data"], {})
        if isinstance(d, dict) and d.get("account_id") not in (None, account_id):
            continue
        e["data"] = d
        events.append(e)
        if len(events) >= 25:
            break

    sched_status = scheduler.status()
    return {
        "account": {k: acct[k] for k in ("id", "handle", "display_name", "timezone", "posts_per_day", "autopilot", "status")},
        "timezone": str(tz),
        "brain": {
            "hours": hours,
            "best_windows": strategy.best_posting_windows(account_id, limit=3),
            "top_arms": strategy.leaderboard(account_id, limit=8),
            "creative_tests": strategy.treatment_results(account_id),
            "format_mix": strategy.current_format_mix(account_id),
            "total_trials": total_trials,
            "confidence": confidence,
        },
        "shield": ratelimit.health_status(account_id),
        "pipeline": {
            "counts": counts,
            "showcase": showcase,
            "next_runs": sched_status.get("next_runs", {}),
            "running": sched_status.get("running", False),
            "events": events,
        },
    }


@app.post("/api/accounts/{account_id}/brain/optimize-times")
def api_optimize_times(account_id: int, _: bool = Auth) -> Any:
    if not q1("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(404, "no such account")
    return {"ok": True, **strategy.rebalance_schedule(account_id)}


@app.post("/api/accounts/{account_id}/shield/clear")
def api_clear_shield(account_id: int, payload: dict = Body(default={}), _: bool = Auth) -> Any:
    if not q1("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(404, "no such account")
    kind = str((payload or {}).get("kind") or "").strip()
    ratelimit.clear_cooldown(account_id, kind=kind)
    log_event(
        f"anti-spam cooldown cleared{' for ' + kind if kind else ''}",
        scope="ratelimit",
        account_id=account_id,
    )
    return {"ok": True, "shield": ratelimit.health_status(account_id)}


# ── system ──────────────────────────────────────────────────────────────────
@app.get("/api/events")
def api_events(limit: int = 80, level: str = "", _: bool = Auth) -> Any:
    sql = "SELECT * FROM events"
    params: list[Any] = []
    if level:
        sql += " WHERE level=?"
        params.append(level)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(min(limit, 300))
    events = rows_to_dicts(q(sql, params))
    for e in events:
        e["data"] = jload(e["data"], {})
    return {"events": events}


def _asset_pool_status() -> dict[str, Any]:
    """Clip-pool size per topic, which providers are configured, and reuse pressure."""
    from ..content import asset_ledger, video_library

    try:
        pools = video_library.pool_sizes()
    except Exception:
        pools = {}
    try:
        ledger = asset_ledger.stats()
    except Exception:
        ledger = {}
    providers = {
        "coverr": bool(settings().coverr_api_key.strip()),
        "pexels": bool(settings().pexels_api_key.strip()),
        "mixkit": True,   # keyless
    }
    # A Reel needs four scenes; a pool below eight clips will visibly repeat.
    starved = sorted(t for t, n in pools.items() if int(n or 0) < 8)
    return {
        "providers": providers,
        "provider_count": sum(1 for v in providers.values() if v),
        "pools": pools,
        "starved_topics": starved,
        "ledger": ledger,
    }


@app.get("/api/system")
def api_system(_: bool = Auth) -> Any:
    from ..content.brand import fonts_available
    from ..content.render_video import ffmpeg_available
    from .. import llm, mongo_sync, persistence

    return {
        "memory": memory.snapshot(),
        "scheduler": scheduler.status(),
        # Whether the data directory is on a volume is the single question
        # behind "my account disappeared again", and until now it could only
        # be answered by shelling into the container. Put it on the dashboard.
        "persistence": persistence.status(),
        "mongo": mongo_sync.status(),
        "dry_run": flags.dry_run(),
        "autopilot": _autopilot_enabled(),
        "ffmpeg": ffmpeg_available(),
        "fonts": fonts_available(),
        # "live" only says a key is present. When the configured model is
        # overloaded every Reel quietly falls back to the offline template
        # weaver, which is indistinguishable from working unless the benched
        # models are visible — so send them.
        "llm": {
            "provider": settings().llm_provider,
            "live": llm.available(),
            **llm.model_health(),
        },
        # How much genuinely distinct footage the Reel pipeline can draw on.
        # Thin pools are the root cause of recycled visuals, and the number is
        # not knowable from the dashboard without this.
        "assets": _asset_pool_status(),
        "private_adapter_enabled": settings().enable_private_adapter,
        "public_url": settings().public_url,
        "config_gaps": _live_readiness_gaps(),
        "palettes": list(PALETTES.keys()),
        "topics": hashtags.topics_available(),
        # The dashboard used to hard-code the pace ceiling in three places, so
        # changing it here changed nothing the owner could see. Send it.
        "max_posts_per_day": MAX_POSTS_PER_DAY,
        "default_posts_per_day": DEFAULT_POSTS_PER_DAY,
    }


@app.post("/api/flags")
def api_set_flags(payload: dict = Body(...), _: bool = Auth) -> Any:
    """Flip dry run / autopilot / ad flags without editing .env or restarting."""
    if "paused" in payload:
        flags.set_paused(bool(payload["paused"]), str(payload.get("reason") or ""))
    if "dry_run" in payload and not bool(payload["dry_run"]):
        gaps = _live_readiness_gaps()
        if gaps:
            raise HTTPException(409, "Live mode is blocked: " + " ".join(gaps))
    if "autopilot" in payload and bool(payload["autopilot"]) and not flags.dry_run():
        gaps = _live_readiness_gaps()
        if gaps:
            raise HTTPException(409, "Autopilot is blocked: " + " ".join(gaps))
    if (payload.get("paused") is False and not flags.dry_run()
            and _autopilot_enabled()):
        gaps = _live_readiness_gaps()
        if gaps:
            raise HTTPException(409, "System cannot resume automatic publishing: " + " ".join(gaps))
    if "dry_run" in payload:
        flags.set_dry_run(bool(payload["dry_run"]))
    if "autopilot" in payload:
        enabled = bool(payload["autopilot"])
        flags.set_autopilot(enabled)
        if enabled:
            ex("""UPDATE posts SET status='approved'
                   WHERE status IN ('ready','awaiting_approval')
                     AND COALESCE(review_note,'')=''
                     AND account_id IN (SELECT id FROM accounts WHERE status='active')""")
        else:
            # The system switch is the single publishing control. Clear legacy
            # per-account overrides so none can keep publishing behind it.
            ex("UPDATE accounts SET autopilot=0")
    if "ad_dry_run" in payload:
        flags.set_ad_dry_run(bool(payload["ad_dry_run"]))
    if "ad_autopilot" in payload:
        flags.set_ad_autopilot(bool(payload["ad_autopilot"]))
    return {"ok": True, **flags.snapshot()}


@app.post("/api/jobs/{job_id}/run")
def api_run_job(job_id: str, _: bool = Auth) -> Any:
    return scheduler.run_now(job_id)


@app.post("/api/system/mongo-sync")
def api_mongo_sync(force: bool = True, _: bool = Auth) -> Any:
    """Manually trigger an immediate SQLite -> MongoDB snapshot sync."""
    from .. import mongo_sync

    return mongo_sync.push_snapshot(reason="manual", force=force)


# ── maintenance the owner can trigger ───────────────────────────────────────────────────
# Two operations that previously existed only as CLI commands, which meant the
# one person who actually looks at this dashboard could see a problem and do
# nothing about it. Both report progress rather than returning a bare ok,
# because both take minutes and a button with no feedback reads as broken.

# Deliberately lower than the renderer's exposure floor, and matching
# `python run.py rerender`: the lift is gamma-clamped, so the darkest sources
# come up short of the floor on purpose — better dim than chalky. Detecting at
# the floor would re-list posts that are already as bright as they will ever
# get and re-render them on every run forever. 55 is where a frame stops being
# readable at arm's length outdoors.
DARK_OPENER_LUMA = 55.0

# Only posts still in the queue may be re-rendered. `render_post` sets a post
# to 'rendering' before it starts and to 'ready'/'approved' when it finishes,
# and that final write only checks the status is still 'planned' or
# 'rendering' — so handing it an already-published post walks that post back
# into the publish queue and Instagram gets a second copy. The CLI sweep has
# the same shape and gets away with it because a person chooses each run; a
# button on a dashboard does not get that excuse.
# 'failed' is included: a post that failed to render or publish never reached
# Instagram, so remaking it is the repair, not a duplicate. The one exception
# is PUBLISH_UNCERTAIN, where we genuinely do not know, and that is excluded
# by name below. 'published' and 'publishing' are never in this list.
_RERENDERABLE = ("planned", "rendering", "ready", "awaiting_approval",
                 "approved", "failed")

_RERENDER: dict[str, Any] = {
    "running": False, "phase": "idle", "scanned": 0, "total": 0, "dark": 0,
    "locked": 0, "rerendered": 0, "lifted": 0, "failed": 0, "unreadable": 0,
    "check_only": False, "message": "", "started_at": 0, "finished_at": 0,
}
_RERENDER_GUARD = threading.Lock()


def _opener_luma(media_first: str) -> float | None:
    """Mean luminance of the first thing a viewer sees, or None if unreadable."""
    import io
    import os
    import subprocess

    if not media_first or not os.path.exists(media_first):
        return None
    try:
        from PIL import Image, ImageStat

        if media_first.lower().endswith(".mp4"):
            probe = subprocess.run(
                [settings().ffmpeg_bin, "-v", "error", "-ss", "0.04", "-i", media_first,
                 "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, timeout=90,
            )
            if not probe.stdout:
                return None
            img = Image.open(io.BytesIO(probe.stdout))
        else:
            img = Image.open(media_first)
        return round(ImageStat.Stat(img.convert("L")).mean[0], 1)
    except Exception:
        return None


def _rerender_worker(limit: int, check_only: bool) -> None:
    try:
        # Everything already rendered is measured, so the check tells the truth
        # about the whole library; only queue-stage posts are remade.
        rows = q(
            """SELECT id, status, error, media_json FROM posts
                WHERE media_json IS NOT NULL AND media_json NOT IN ('', '[]')
                ORDER BY id DESC"""
        )
        _RERENDER.update(phase="scanning", total=len(rows))
        stale: list[tuple[int, float]] = []
        locked = 0
        for row in rows:
            media = jload(row["media_json"], [])
            luma = _opener_luma(media[0] if media else "")
            _RERENDER["scanned"] += 1
            if luma is None:
                _RERENDER["unreadable"] += 1
                continue
            if luma >= DARK_OPENER_LUMA:
                continue
            safe = (
                str(row["status"]) in _RERENDERABLE
                and not str(row["error"] or "").startswith("PUBLISH_UNCERTAIN:")
            )
            if safe:
                stale.append((int(row["id"]), luma))
                _RERENDER["dark"] = len(stale)
            else:
                locked += 1
                _RERENDER["locked"] = locked

        tail = (f" {locked} more open too dark but have already published or are "
                f"mid-flight, so they are left alone." if locked else "")
        if not stale:
            _RERENDER.update(
                phase="done",
                message=(f"Nothing in the queue opens too dark to read "
                         f"({len(rows)} rendered post(s) measured).{tail}"),
            )
            return
        if check_only:
            _RERENDER.update(
                phase="done",
                message=(f"{len(stale)} queued post(s) of {len(rows)} rendered open below "
                         f"the readable floor.{tail} Nothing was changed — this was a check."),
            )
            return

        if limit > 0:
            stale = stale[:limit]
        _RERENDER.update(phase="rendering", dark=len(stale))
        for pid, before in stale:
            try:
                render_post(pid)
            except Exception as exc:
                _RERENDER["failed"] += 1
                log_event(f"re-render of post {pid} failed: {exc}",
                          level="warn", scope="render")
                continue
            _RERENDER["rerendered"] += 1
            row = q1("SELECT media_json FROM posts WHERE id=?", (pid,))
            media = jload(row["media_json"], []) if row else []
            after = _opener_luma(media[0] if media else "")
            if after is not None and after > before + 1:
                _RERENDER["lifted"] += 1
        _RERENDER.update(
            phase="done",
            message=(f"Re-rendered {_RERENDER['rerendered']} queued post(s); "
                     f"{_RERENDER['lifted']} came out brighter, "
                     f"{_RERENDER['failed']} failed.{tail}"),
        )
        log_event(_RERENDER["message"], scope="render")
    except Exception as exc:
        _RERENDER.update(phase="error", message=str(exc)[:300])
        log_event(f"media brightness sweep failed: {exc}", level="error", scope="render")
    finally:
        _RERENDER.update(running=False, finished_at=now())


@app.get("/api/system/rerender")
def api_rerender_state(_: bool = Auth) -> Any:
    """Progress of the media brightness sweep, for the dashboard to poll."""
    return dict(_RERENDER)


@app.post("/api/system/rerender")
def api_rerender(payload: dict = Body(default={}), _: bool = Auth) -> Any:
    """Find media whose opening frame is too dark to read, and remake it.

    `check` measures and reports without changing anything, so the owner can
    see how bad it is before committing the box to a long render run.

    Only posts still in the queue are remade; see _RERENDERABLE for why.
    """
    body = payload or {}
    check_only = bool(body.get("check"))
    limit = max(0, min(200, int(body.get("limit") or 0)))
    with _RERENDER_GUARD:
        if _RERENDER["running"]:
            raise HTTPException(409, "A media check is already running. Wait for it to finish.")
        _RERENDER.update(
            running=True, phase="starting", scanned=0, total=0, dark=0, locked=0,
            rerendered=0, lifted=0, failed=0, unreadable=0, check_only=check_only,
            message="", started_at=now(), finished_at=0,
        )
    try:
        threading.Thread(
            target=_rerender_worker, args=(limit, check_only),
            daemon=True, name="cadence-rerender",
        ).start()
    except Exception as exc:
        _RERENDER.update(running=False, phase="error", message=str(exc)[:200])
        raise HTTPException(503, "The server could not start a worker for this right now.") from exc
    return {"ok": True, **_RERENDER}


@app.post("/api/accounts/{account_id}/posts/approve-all")
def api_approve_all(account_id: int, _: bool = Auth) -> Any:
    """Approve every waiting post that raised no source-check flag.

    Posts carrying a review_note are left alone on purpose. Those are exactly
    the ones a person has to read, and a bulk button must never become a way
    to wave a health claim through without looking at it.
    """
    if not q1("SELECT 1 FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(404, "no such account")
    held = q1(
        """SELECT COUNT(*) n FROM posts WHERE account_id=? AND status='awaiting_approval'
             AND COALESCE(review_note,'')!=''""",
        (account_id,),
    )
    with tx() as conn:
        approved = conn.execute(
            """UPDATE posts SET status='approved', error=''
                 WHERE account_id=? AND status='awaiting_approval'
                   AND COALESCE(review_note,'')=''
                   AND NOT (COALESCE(error,'') GLOB 'PUBLISH_UNCERTAIN:*')""",
            (account_id,),
        ).rowcount
    if approved:
        from .. import mongo_sync

        mongo_sync.push_async("post_approve_all")
        log_event(f"{approved} post(s) approved together from the dashboard",
                  scope="review", account_id=account_id)
    return {
        "ok": True,
        "approved": int(approved),
        "held_for_review": int(held["n"]) if held else 0,
    }


# ── autonomous paid ads ─────────────────────────────────────────────────────
@app.get("/api/accounts/{account_id}/ads")
def api_ads_overview(account_id: int, _: bool = Auth) -> Any:
    from ..ads import planner as ad_planner

    ad_acc = ad_planner.get_ad_account(account_id)
    if ad_acc:
        ad_acc.pop("access_token_enc", None)
        ad_acc.pop("capi_token_enc", None)

    campaigns = rows_to_dicts(q(
        "SELECT * FROM ad_campaigns WHERE account_id=? ORDER BY id ASC", (account_id,),
    ))
    ad_sets = rows_to_dicts(q(
        "SELECT * FROM ad_sets WHERE account_id=? ORDER BY id ASC", (account_id,),
    ))
    audiences = rows_to_dicts(q(
        "SELECT * FROM ad_audiences WHERE account_id=? ORDER BY id ASC", (account_id,),
    ))
    creatives = []
    for cr in rows_to_dicts(q(
        "SELECT * FROM ad_creatives WHERE account_id=? ORDER BY id DESC LIMIT 40", (account_id,),
    )):
        cr["gif_url"] = _media_url(cr["gif_path"]) if cr.get("gif_path") else ""
        cr["video_url"] = _media_url(cr["video_path"]) if cr.get("video_path") else ""
        creatives.append(cr)

    ads_list = []
    tot = {"impressions": 0, "clicks": 0, "lpv": 0, "spend_cents": 0, "purchases": 0, "rev_cents": 0}
    for ad in rows_to_dicts(q("SELECT * FROM ads WHERE account_id=? ORDER BY id DESC", (account_id,))):
        latest = q1("SELECT * FROM ad_metrics WHERE ad_id=? ORDER BY id DESC LIMIT 1", (ad["id"],))
        m = dict(latest) if latest else {}
        ad["metrics"] = m
        tot["impressions"] += int(m.get("impressions") or 0)
        tot["clicks"] += int(m.get("clicks") or 0)
        tot["lpv"] += int(m.get("landing_page_views") or 0)
        tot["spend_cents"] += int(m.get("spend_cents") or 0)
        tot["purchases"] += int(m.get("purchases") or 0)
        tot["rev_cents"] += int(m.get("purchase_value_cents") or 0)
        ads_list.append(ad)

    tot["ctr"] = round(tot["clicks"] / tot["impressions"], 4) if tot["impressions"] else 0.0
    tot["roas"] = round(tot["rev_cents"] / tot["spend_cents"], 2) if tot["spend_cents"] else 0.0

    decisions = rows_to_dicts(q(
        "SELECT * FROM ad_decisions WHERE account_id=? ORDER BY id DESC LIMIT 30", (account_id,),
    ))
    capi = rows_to_dicts(q(
        "SELECT id, event_id, event_name, value_cents, currency, status, created_at "
        "FROM capi_events WHERE account_id=? ORDER BY id DESC LIMIT 20", (account_id,),
    ))
    return {
        "ad_account": ad_acc,
        "summary": tot,
        "audiences": audiences,
        "campaigns": campaigns,
        "ad_sets": ad_sets,
        "creatives": creatives,
        "ads": ads_list,
        "decisions": decisions,
        "capi_events": capi,
    }


@app.post("/api/accounts/{account_id}/ads/connect")
def api_ads_connect(account_id: int, payload: dict = Body(...), _: bool = Auth) -> Any:
    from ..ads import planner as ad_planner

    row = ad_planner.ensure_ad_account(
        account_id,
        ad_account_id=payload.get("ad_account_id"),
        pixel_id=payload.get("pixel_id"),
        page_id=payload.get("page_id"),
        ig_user_id=payload.get("ig_user_id"),
        access_token=payload.get("access_token"),
        capi_token=payload.get("capi_token"),
        daily_budget_cap_cents=payload.get("daily_budget_cap_cents"),
        blog_share=payload.get("blog_share"),
        target_cpa_cents=payload.get("target_cpa_cents"),
        target_roas=payload.get("target_roas"),
        autopilot=payload.get("autopilot"),
        mode=payload.get("mode"),
    )
    row.pop("access_token_enc", None)
    row.pop("capi_token_enc", None)
    return {"ok": True, "ad_account": row}


@app.post("/api/accounts/{account_id}/ads/plan")
def api_ads_plan(account_id: int, payload: dict = Body(default={}), _: bool = Auth) -> Any:
    from ..ads import planner as ad_planner

    if flags.paused():
        raise HTTPException(409, "Ad changes are paused. Resume sending first.")
    return ad_planner.plan_funnel_campaigns(
        account_id,
        blog_share=payload.get("blog_share"),
        render_media=bool(payload.get("render_media", False)),
        activate=payload.get("activate"),
    )


@app.post("/api/accounts/{account_id}/ads/sync")
def api_ads_sync(account_id: int, _: bool = Auth) -> Any:
    from ..ads import optimizer as ad_opt

    return ad_opt.sync_ad_metrics(account_id)


@app.post("/api/accounts/{account_id}/ads/optimize")
def api_ads_optimize(account_id: int, payload: dict = Body(default={}), _: bool = Auth) -> Any:
    from ..ads import optimizer as ad_opt

    ad_opt.sync_ad_metrics(account_id)
    return ad_opt.evaluate_and_optimize(
        account_id,
        apply_changes=payload.get("apply_changes"),
    )


@app.post("/api/accounts/{account_id}/ads/campaign/{campaign_id}/status")
def api_ads_campaign_status(
    account_id: int, campaign_id: int, payload: dict = Body(...), _: bool = Auth,
) -> Any:
    from ..ads import meta_ads, planner as ad_planner

    status = str(payload.get("status") or "PAUSED").upper()
    if status not in ("ACTIVE", "PAUSED"):
        raise HTTPException(400, "status must be ACTIVE or PAUSED")
    if status == "ACTIVE" and flags.paused():
        raise HTTPException(409, "Ad changes are paused. Resume sending first.")
    cmp_row = q1(
        "SELECT * FROM ad_campaigns WHERE id=? AND account_id=?",
        (campaign_id, account_id),
    )
    if not cmp_row:
        raise HTTPException(404, "campaign not found")

    ad_acc = ad_planner.ensure_ad_account(account_id)
    client = meta_ads.for_ad_account(ad_acc)
    if cmp_row["meta_campaign_id"]:
        client.update_campaign(str(cmp_row["meta_campaign_id"]), status=status)
    ex("UPDATE ad_campaigns SET status=?, updated_at=? WHERE id=?", (status, now(), campaign_id))
    ex("UPDATE ad_sets SET status=? WHERE campaign_id=?", (status, campaign_id))
    ex(
        "UPDATE ads SET status=? WHERE ad_set_id IN (SELECT id FROM ad_sets WHERE campaign_id=?)",
        (status, campaign_id),
    )
    return {"ok": True, "status": status}


@app.post("/api/accounts/{account_id}/ads/creative/{creative_id}/render")
def api_ads_render_creative(account_id: int, creative_id: int, _: bool = Auth) -> Any:
    from ..content import brand as bmod, render_hyperframes, render_image, render_video

    cr = q1("SELECT * FROM ad_creatives WHERE id=? AND account_id=?", (creative_id, account_id))
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not cr or not acc:
        raise HTTPException(404, "creative not found")
    brand = brand_for(dict(acc))
    prod = brand.primary_product()
    slides = [
        {"type": "cover", "kicker": "BALANCE BODY BLUEPRINT", "text": cr["headline"], "support": cr["primary_text"][:90]},
        {"type": "body", "index": 1, "label": "GUIDE", "text": cr["primary_text"][:100], "support": ""},
        {"type": "cta", "text": "Tap to read & unlock the guide", "product": prod or {}},
    ]
    video_path = ""
    if render_hyperframes.enabled():
        try:
            video_path = render_hyperframes.render(
                slides, brand, "general", name=f"adcr{creative_id}", archetype=cr["archetype"],
            )
        except Exception:
            video_path = ""
    if not video_path:
        frames = render_image.render_reel_frames(slides, brand, "general")
        video_path = render_video.render_reel(frames, [s["text"] for s in slides], loop=True)
    gif_path = render_video.mp4_to_gif(
        video_path, out_path=str(settings().media_path / f"adcr{creative_id}.gif"),
        width=540, fps=15,
    )
    ex("UPDATE ad_creatives SET video_path=?, gif_path=? WHERE id=?", (video_path, gif_path, creative_id))
    return {
        "ok": True,
        "video_url": _media_url(video_path),
        "gif_url": _media_url(gif_path),
    }


@app.get("/api/accounts/{account_id}/ads/blogger-snippet")
def api_ads_blogger_snippet(account_id: int, _: bool = Auth) -> Any:
    from ..ads import planner as ad_planner

    return ad_planner.blogger_snippet(account_id)


# ── executive pitch & shareable results report ─────────────────────────────
@app.get("/api/accounts/{account_id}/report")
def api_report(account_id: int, days: int = 30, format: str = "json", _: bool = Auth) -> Any:
    from .. import report as rpt

    try:
        if format.lower() in ("md", "markdown"):
            return PlainTextResponse(rpt.render_report_markdown(account_id))
        return rpt.build_pitch_report(account_id, days=days)
    except ValueError as exc:
        raise HTTPException(404, str(exc))


@app.get("/r/{token}", response_class=HTMLResponse)
def public_pitch_report(token: str) -> Any:
    from .. import report as rpt

    acct = rpt.resolve_report_account(token)
    if not acct:
        raise HTTPException(404, "report link not found")
    return HTMLResponse(rpt.render_report_html(int(acct["id"])))


# ── static ──────────────────────────────────────────────────────────────────
_web = settings().web_path
if _web.exists():
    app.mount("/static", StaticFiles(directory=str(_web)), name="static")
