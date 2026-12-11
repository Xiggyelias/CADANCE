"""Official Facebook Page Reel cross-posting, isolated from Instagram publish."""
from __future__ import annotations

import json
import os
from typing import Any

import httpx

from .config import decrypt, settings
from .db import ex, log_event, now, q, q1, tx


class CrosspostError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, uncertain: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.uncertain = uncertain


def _api_request(method: str, path: str, token: str, *, phase: str = "", **params: Any) -> dict[str, Any]:
    url = f"https://graph.facebook.com/{settings().graph_version}/{path.lstrip('/')}"
    params["access_token"] = token
    try:
        with httpx.Client(timeout=httpx.Timeout(45.0, connect=15.0)) as client:
            response = client.request(
                method, url,
                params=params if method == "GET" else None,
                data=params if method != "GET" else None,
            )
    except httpx.RequestError as exc:
        raise CrosspostError(
            "Facebook could not be reached.", retryable=phase != "finish",
            uncertain=phase == "finish",
        ) from exc

    try:
        payload = response.json()
    except ValueError as exc:
        raise CrosspostError(
            f"Facebook returned a non-JSON response (HTTP {response.status_code}).",
            retryable=response.status_code >= 500 and phase != "finish",
            uncertain=phase == "finish",
        ) from exc

    if response.status_code >= 400 or "error" in payload:
        error = payload.get("error") or {}
        code = error.get("code")
        message = str(error.get("message") or f"HTTP {response.status_code}")
        if code in (190, 102, 463, 467):
            raise CrosspostError("Facebook connection expired; reconnect the Page.")
        if code in (10, 200):
            raise CrosspostError(
                "Facebook permissions are missing. Reconnect with pages_manage_posts, "
                "pages_read_engagement, and pages_show_list."
            )
        if code in (4, 17, 32, 613) or response.status_code == 429:
            raise CrosspostError("Facebook rate limit reached; Cadence will retry later.", retryable=True)
        if response.status_code >= 500 or code in (1, 2):
            raise CrosspostError(
                f"Facebook had a temporary error: {message[:180]}",
                retryable=phase != "finish", uncertain=phase == "finish",
            )
        raise CrosspostError(f"Facebook rejected the Reel: {message[:180]}")
    return payload


def _page_token(page_id: str, user_token: str) -> str:
    data = _api_request("GET", page_id, user_token, fields="access_token")
    token = str(data.get("access_token") or "")
    if not token:
        raise CrosspostError("Facebook did not return a Page token. Reconnect the linked Page.")
    return token


def publish_reel(account: dict[str, Any], video_path: str, title: str, caption: str) -> dict[str, str]:
    """Upload a rendered Reel to its linked Facebook Page via Page Video Reels."""
    account_id = int(account.get("id") or 0)
    if account_id <= 0:
        raise CrosspostError("The linked Instagram account could not be identified.")
    current = q1("SELECT fb_page_id,facebook_crosspost FROM accounts WHERE id=?", (account_id,))
    if not current:
        raise CrosspostError("The linked Instagram account no longer exists.")
    if not bool(current["facebook_crosspost"]):
        raise CrosspostError("Facebook cross-posting is disabled in account Settings.")
    page_id = str(current["fb_page_id"] or "").strip()
    user_token = decrypt(str(account.get("token_enc") or ""))
    if not page_id:
        raise CrosspostError("No Facebook Page is linked to this account.")
    if not user_token:
        raise CrosspostError("The Instagram connection is missing. Reconnect the account.")
    if not os.path.isfile(video_path):
        raise CrosspostError("The rendered Reel file is missing; render it again before cross-posting.")

    page_token = _page_token(page_id, user_token)
    start = _api_request("POST", f"{page_id}/video_reels", page_token,
                         phase="start", upload_phase="START")
    video_id = str(start.get("video_id") or "")
    upload_url = str(start.get("upload_url") or "")
    if not video_id or not upload_url:
        raise CrosspostError("Facebook did not create a Reel upload session.")

    size = os.path.getsize(video_path)
    try:
        with open(video_path, "rb") as video, httpx.Client(
            timeout=httpx.Timeout(240.0, connect=20.0)
        ) as client:
            uploaded = client.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {page_token}",
                    "offset": "0",
                    "file_size": str(size),
                    "Content-Type": "application/octet-stream",
                },
                content=video,
            )
    except httpx.RequestError as exc:
        raise CrosspostError("Facebook video upload failed before publishing.", retryable=True) from exc
    if uploaded.status_code >= 400:
        raise CrosspostError(
            f"Facebook video upload failed (HTTP {uploaded.status_code}).",
            retryable=uploaded.status_code >= 500 or uploaded.status_code == 429,
        )
    try:
        uploaded_payload = uploaded.json()
    except ValueError:
        uploaded_payload = {}
    if uploaded_payload.get("success") is False:
        raise CrosspostError("Facebook did not accept the video upload.", retryable=True)

    # FINISH can succeed while its response is lost. Mark that case uncertain
    # so a retry cannot create a second Facebook Reel.
    finished = _api_request(
        "POST", f"{page_id}/video_reels", page_token, phase="finish",
        video_id=video_id, upload_phase="FINISH", video_state="PUBLISHED",
        description=str(caption or "")[:2000], title=str(title or "")[:255],
    )
    if finished.get("success") is False:
        raise CrosspostError("Facebook did not confirm the Reel publish.", uncertain=True)
    return {"video_id": video_id, "post_id": str(finished.get("post_id") or "")}


def page_after_reconnect(existing: str, discovered: str) -> str:
    """Which Page id survives a reconnect.

    onboard builds a candidate with page_id=str(page.get("id") or ""), so a
    token whose response omits the Page yields an empty one. Writing that over
    a working link is silent and expensive: queue_for_post turns an empty
    fb_page_id into a 'blocked' row for every Reel from then on while the
    settings page still shows cross-posting as on. Reels that went out before
    a reconnect and none after it is exactly that failure seen from outside.

    A discovered Page always wins - that is how a Page is changed - but an
    absent one never clears what is already there.
    """
    found = str(discovered or "").strip()
    return found or str(existing or "").strip()


def queue_for_post(post: dict[str, Any], account: dict[str, Any]) -> None:
    """Queue one Facebook copy only after Instagram confirms a Reel is live."""
    if post.get("format") != "reel":
        return
    post_id, account_id = int(post.get("id") or 0), int(account.get("id") or 0)
    if post_id <= 0 or account_id <= 0:
        return
    page_id = str(account.get("fb_page_id") or "").strip()
    status = "queued" if page_id else "blocked"
    error = "" if page_id else "Link a Facebook Page to cross-post Reels."
    ex(
        """INSERT OR IGNORE INTO facebook_crossposts
               (post_id,account_id,page_id,status,error,created_at,updated_at)
           VALUES(?,?,?,?,?,?,?)""",
        (post_id, account_id, page_id, status, error, now(), now()),
    )
    log_event(
        f"Reel {post_id} queued for Facebook" if page_id
        else f"Reel {post_id} needs a linked Facebook Page before cross-posting",
        scope="facebook", level="info" if page_id else "warn",
        account_id=account_id, post_id=post_id,
    )


def requeue_blocked(account_id: int) -> None:
    """Resume Facebook copies when a Page is linked again."""
    account = q1("SELECT fb_page_id,facebook_crosspost FROM accounts WHERE id=?", (account_id,))
    if not account or not bool(account["facebook_crosspost"]):
        return
    page_id = str(account["fb_page_id"] or "") if account else ""
    if not page_id:
        return
    ex(
        """UPDATE facebook_crossposts SET page_id=?,status='queued',error='',retry_at=0,updated_at=?
             WHERE account_id=? AND status IN ('blocked','paused')""",
        (page_id, now(), account_id),
    )


def pause_pending(account_id: int) -> None:
    """Keep queued Page uploads from appearing active after cross-posting is off."""
    ex(
        """UPDATE facebook_crossposts SET status='paused',
                  error='Cross-posting is off in account Settings.',retry_at=0,updated_at=?
             WHERE account_id=? AND status IN ('queued','retry')""",
        (now(), account_id),
    )


def process_due(limit: int = 1) -> dict[str, int]:
    """Publish queued Page Reels without delaying the Instagram worker."""
    # The previous publisher raised NameError before its first Facebook API
    # call because it referenced an undefined account_id. Those rows are
    # certainly unpublished: the failure happened before any external effect.
    # Recover only that exact one-attempt signature, and only if the same Page
    # is still linked, so a corrected worker can finish the user's request.
    with tx() as conn:
        recovered = conn.execute(
            """UPDATE facebook_crossposts
                  SET status='queued',error='',attempts=0,retry_at=0,updated_at=?
                WHERE status='uncertain' AND attempts=1
                  AND error='Cross-post stopped unexpectedly: NameError'
                  AND EXISTS (
                      SELECT 1 FROM accounts a
                       WHERE a.id=facebook_crossposts.account_id
                         AND a.facebook_crosspost=1
                         AND TRIM(COALESCE(a.fb_page_id,''))!=''
                         AND a.fb_page_id=facebook_crossposts.page_id
                  )""",
            (now(),),
        ).rowcount
    if recovered:
        log_event(
            f"requeued {recovered} Facebook cross-post(s) stopped before upload by the old account-id bug",
            scope="facebook",
        )

    # A worker can stop after Facebook has accepted FINISH but before the DB
    # records its response. Never retry that post automatically: it could make
    # a duplicate on the Page. Surface it for a quick manual check instead.
    stale = q(
        """SELECT id,account_id,post_id FROM facebook_crossposts
             WHERE status='publishing' AND updated_at<?""",
        (now() - 30 * 60,),
    )
    for row in stale:
        ex(
            """UPDATE facebook_crossposts SET status='uncertain',
                      error='Facebook worker stopped mid-publish. Check the Page before retrying.',
                      retry_at=0,updated_at=? WHERE id=? AND status='publishing'""",
            (now(), int(row["id"])),
        )
        log_event("Facebook cross-post stopped mid-publish; check the Page before retrying",
                  level="error", scope="facebook", account_id=int(row["account_id"]),
                  post_id=int(row["post_id"]))

    rows = q(
        """SELECT x.id crosspost_id,x.post_id,x.account_id,x.page_id,x.attempts,
                  p.title,p.caption,p.media_json,a.*
             FROM facebook_crossposts x
             JOIN posts p ON p.id=x.post_id
             JOIN accounts a ON a.id=x.account_id
            WHERE x.status IN ('queued','retry') AND x.retry_at<=?
              AND a.facebook_crosspost=1
            ORDER BY x.created_at LIMIT ?""",
        (now(), max(1, min(4, int(limit)))),
    )
    published = failed = blocked = uncertain = 0
    for row in rows:
        crosspost_id = int(row["crosspost_id"])
        with tx() as conn:
            changed = conn.execute(
                """UPDATE facebook_crossposts SET status='publishing',attempts=attempts+1,updated_at=?
                    WHERE id=? AND status IN ('queued','retry')""",
                (now(), crosspost_id),
            ).rowcount
        if changed != 1:
            continue
        attempt = int(row["attempts"] or 0) + 1
        try:
            media = json.loads(str(row["media_json"] or "[]"))
        except (TypeError, ValueError):
            media = []
        video = str(media[0]) if isinstance(media, list) and media else ""
        try:
            result = publish_reel(dict(row), video, str(row["title"] or ""), str(row["caption"] or ""))
        except CrosspostError as exc:
            if exc.uncertain:
                status, retry_at = "uncertain", 0
                uncertain += 1
            elif exc.retryable and attempt < 4:
                status = "retry"
                retry_at = now() + min(3600, 60 * (2 ** (attempt - 1)))
                failed += 1
            else:
                status = "blocked" if not exc.retryable else "failed"
                retry_at = 0
                blocked += int(status == "blocked")
                failed += int(status == "failed")
            ex(
                """UPDATE facebook_crossposts SET status=?,error=?,retry_at=?,updated_at=? WHERE id=?""",
                (status, str(exc)[:300], retry_at, now(), crosspost_id),
            )
            log_event(f"Facebook Reel cross-post {status}: {str(exc)[:180]}",
                      level="error" if status in ("blocked", "failed", "uncertain") else "warn",
                      scope="facebook", account_id=int(row["account_id"]), post_id=int(row["post_id"]))
        except Exception as exc:
            ex("UPDATE facebook_crossposts SET status='uncertain',error=?,updated_at=? WHERE id=?",
               (f"Cross-post stopped unexpectedly: {type(exc).__name__}", now(), crosspost_id))
            log_event("Facebook Reel cross-post stopped unexpectedly; check the Page before retrying",
                      level="error", scope="facebook", account_id=int(row["account_id"]),
                      post_id=int(row["post_id"]))
            uncertain += 1
        else:
            ex(
                """UPDATE facebook_crossposts SET status='published',video_id=?,facebook_post_id=?,
                       error='',retry_at=0,updated_at=? WHERE id=?""",
                (result["video_id"], result["post_id"], now(), crosspost_id),
            )
            log_event(f"cross-posted Reel {row['post_id']} to Facebook Page",
                      scope="facebook", account_id=int(row["account_id"]), post_id=int(row["post_id"]))
            published += 1
    return {"published": published, "failed": failed, "blocked": blocked, "uncertain": uncertain}
