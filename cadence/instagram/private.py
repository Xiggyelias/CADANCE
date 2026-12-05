"""Private (unofficial) adapter, built on instagrapi.

────────────────────────────────────────────────────────────────────────────────
READ THIS BEFORE ENABLING.

This adapter signs in with your username and password and drives Instagram's
internal mobile API. That is a breach of the Instagram Terms of Use. Realistic
consequences, in rough order of likelihood: a temporary action block (hours to
days), a feature block on following or DMs, forced re-verification, shadow
limiting of reach, and — for repeat or high-volume use — permanent disablement
of the account with no appeal that works.

You do not need it. Everything that earns money in Cadence runs on the Graph
API: Reels, carousels, Stories, insights, public comment replies, and the
comment-to-DM funnel. This adapter exists for three things the official API
genuinely cannot do:

  * cold DMs to people who never messaged you
  * programmatic follow / unfollow
  * writing the link in your bio

The first two are also the three fastest routes to a disabled account, and
follow/unfollow churn buys you followers who never buy anything. Cadence
therefore ships with them capped hard and off by default. If you turn this on,
do it on a secondary account first.
────────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

import json
import pathlib
from typing import Any, Callable

from ..config import settings
from ..db import log_event
from .base import (
    Adapter,
    AuthError,
    IncomingComment,
    Insights,
    MediaSpec,
    ProfileStats,
    PublishError,
    PublishResult,
)

_WARNED = False


def _warn_once() -> None:
    global _WARNED
    if not _WARNED:
        log_event(
            "private adapter active — this violates the Instagram ToS and risks the account",
            level="warn",
            scope="private",
        )
        _WARNED = True


class PrivateAdapter(Adapter):
    name = "private"

    def __init__(
        self,
        username: str,
        password: str = "",
        session_blob: str = "",
        *,
        on_session_update: Callable[[str], None] | None = None,
        challenge_code_handler: Callable[[str, str], str] | None = None,
        proxy: str = "",
    ):
        if not settings().enable_private_adapter:
            raise AuthError(
                "The private adapter is disabled. Set CADENCE_ENABLE_PRIVATE_ADAPTER=true "
                "only after reading docs/ADAPTERS.md — it violates the Instagram ToS."
            )
        try:
            from instagrapi import Client  # type: ignore
        except ImportError as exc:
            raise AuthError(
                "instagrapi is not installed. `pip install -r requirements-private.txt`. "
                "Note that doing so opts you into ToS-violating behaviour."
            ) from exc

        _warn_once()
        self.username = username
        self._on_session_update = on_session_update
        self.client = Client()
        self.client.delay_range = [2, 6]          # instagrapi's own inter-call pacing
        if proxy:
            self.client.set_proxy(proxy)
        if challenge_code_handler:
            self.client.challenge_code_handler = challenge_code_handler

        # Load the saved session BEFORE login, or instagrapi regenerates the
        # device fingerprint and Instagram treats it as a brand-new device —
        # which is what triggers most checkpoint loops.
        loaded = False
        if session_blob:
            try:
                self.client.set_settings(json.loads(session_blob))
                loaded = True
            except Exception as exc:
                log_event(f"stored session unusable: {exc}", level="warn", scope="private")

        try:
            if loaded:
                self.client.login(username, password) if password else None
                self.client.get_timeline_feed()     # cheap liveness probe
            else:
                if not password:
                    raise AuthError("No stored session and no password supplied.")
                self.client.login(username, password)
        except AuthError:
            raise
        except Exception as exc:
            name = type(exc).__name__
            if "Challenge" in name or "TwoFactor" in name:
                raise AuthError(
                    f"Instagram asked for verification ({name}). Resolve it in the app, "
                    "then reconnect."
                ) from exc
            raise AuthError(f"Private login failed ({name}): {exc}") from exc

        self._persist_session()

    def _persist_session(self) -> None:
        if self._on_session_update:
            try:
                self._on_session_update(json.dumps(self.client.get_settings()))
            except Exception:
                pass

    # ── profile ─────────────────────────────────────────────────────────────
    def verify(self) -> ProfileStats:
        return self.profile()

    def profile(self) -> ProfileStats:
        try:
            info = self.client.account_info()
            return ProfileStats(
                followers=int(getattr(info, "follower_count", 0) or 0),
                following=int(getattr(info, "following_count", 0) or 0),
                media_count=int(getattr(info, "media_count", 0) or 0),
            )
        except Exception as exc:
            raise PublishError(f"profile fetch failed: {exc}", retryable=True) from exc

    def remaining_publish_quota(self) -> int:
        return -1   # no such endpoint; the local ledger is all we have

    # ── publishing ──────────────────────────────────────────────────────────
    def publish(self, spec: MediaSpec) -> PublishResult:
        paths = [pathlib.Path(p) for p in spec.files]
        for p in paths:
            if not p.exists():
                raise PublishError(f"media missing: {p}", retryable=False)
        try:
            if spec.format == "reel":
                media = self.client.clip_upload(paths[0], spec.caption[:2200])
            elif spec.format == "carousel":
                media = self.client.album_upload(paths[:10], spec.caption[:2200])
            elif spec.format == "story":
                media = (
                    self.client.video_upload_to_story(paths[0])
                    if paths[0].suffix.lower() in (".mp4", ".mov")
                    else self.client.photo_upload_to_story(paths[0])
                )
            elif spec.format == "image":
                media = self.client.photo_upload(paths[0], spec.caption[:2200])
            else:
                raise PublishError(f"unsupported format {spec.format!r}", retryable=False)
        except PublishError:
            raise
        except Exception as exc:
            name = type(exc).__name__
            retryable = any(k in name for k in ("Rate", "Timeout", "Network", "Throttle"))
            raise PublishError(f"private upload failed ({name}): {exc}", retryable=retryable) from exc

        self._persist_session()
        pk = str(getattr(media, "pk", "") or "")
        code = getattr(media, "code", "") or ""
        return PublishResult(
            media_id=pk,
            permalink=f"https://www.instagram.com/p/{code}/" if code else "",
        )

    # ── insights ────────────────────────────────────────────────────────────
    def insights(self, media_id: str) -> Insights:
        out = Insights()
        try:
            info = self.client.media_info(int(media_id))
            out.likes = int(getattr(info, "like_count", 0) or 0)
            out.comments = int(getattr(info, "comment_count", 0) or 0)
            raw_plays = getattr(info, "play_count", None)
            if raw_plays is not None:
                out.plays = int(raw_plays or 0)
                out.views_available = True
            out.reach = out.plays or out.likes * 12   # crude, but better than zero
            out.impressions = out.reach
        except Exception as exc:
            log_event(f"private insights failed: {exc}", level="warn", scope="private")
        return out

    # ── comments & DMs ──────────────────────────────────────────────────────
    def fetch_comments(self, media_id: str, since: int = 0) -> list[IncomingComment]:
        out: list[IncomingComment] = []
        try:
            for c in self.client.media_comments(int(media_id), amount=50):
                ts = int(c.created_at_utc.timestamp()) if getattr(c, "created_at_utc", None) else 0
                if since and ts <= since:
                    continue
                out.append(
                    IncomingComment(
                        comment_id=str(c.pk),
                        media_id=str(media_id),
                        from_user=getattr(c.user, "username", ""),
                        text=c.text or "",
                        ts=ts,
                    )
                )
        except Exception as exc:
            log_event(f"private comment fetch failed: {exc}", level="warn", scope="private")
        return out

    def reply_to_comment(self, comment_id: str, text: str) -> bool:
        try:
            # instagrapi threads a reply by passing the parent comment pk.
            media_pk = self.client.comment_info(int(comment_id)).media_id  # type: ignore[attr-defined]
            self.client.media_comment(int(media_pk), text[:2200], replied_to_comment_id=int(comment_id))
            return True
        except Exception as exc:
            log_event(f"private comment reply failed: {exc}", level="warn", scope="private")
            return False

    def private_reply(self, comment_id: str, text: str) -> bool:
        try:
            info = self.client.comment_info(int(comment_id))  # type: ignore[attr-defined]
            uid = int(info.user.pk)
            self.client.direct_send(text[:900], user_ids=[uid])
            return True
        except Exception as exc:
            log_event(f"private DM failed: {exc}", level="warn", scope="private")
            return False

    def send_dm(self, ig_user_id: str, text: str) -> bool:
        try:
            self.client.direct_send(text[:900], user_ids=[int(ig_user_id)])
            return True
        except Exception as exc:
            log_event(f"private DM failed: {exc}", level="warn", scope="private")
            return False

    def update_bio_link(self, url: str) -> bool:
        try:
            self.client.account_edit(external_url=url)
            self._persist_session()
            return True
        except Exception as exc:
            log_event(f"bio link update failed: {exc}", level="warn", scope="private")
            return False

    # ── the risky extras, deliberately capped ───────────────────────────────
    def follow(self, user_id: str) -> bool:
        try:
            return bool(self.client.user_follow(int(user_id)))
        except Exception as exc:
            log_event(f"follow failed: {exc}", level="warn", scope="private")
            return False

    def unfollow(self, user_id: str) -> bool:
        try:
            return bool(self.client.user_unfollow(int(user_id)))
        except Exception as exc:
            log_event(f"unfollow failed: {exc}", level="warn", scope="private")
            return False
