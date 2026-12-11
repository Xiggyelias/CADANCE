"""Instagram Graph API adapter — the default, sanctioned path.

Publishing through the Graph API is a two-step dance: create a *container*,
then publish it. Video containers need polling until Instagram finishes
transcoding. Carousels need a container per child, then a parent.

One constraint shapes the whole design: **Instagram fetches your media from a
public URL.** It will not accept an upload. So Cadence serves rendered media
from its own `/m/<file>` route and hands Instagram
`CADENCE_PUBLIC_URL/m/<file>`. On a VPS behind nginx+TLS this is free; on
localhost it cannot work, which is why config.is_production_ready() flags it.

Figures that matter, verified against Meta's docs as of Nov 2026:
  * publishing cap  — 25/day enforced locally; Meta says 50 or 100 depending
                      which page you read, so we query content_publishing_limit
  * reels           — 3 s to 15 min, <= 300 MB; only <= 3 min are eligible to be
                      recommended to non-followers, so the renderer caps at 90 s
  * carousels       — 2 to 10 items (Meta's media reference mentions 20; the
                      publishing guide says 10, so we cap at 10)
  * containers      — expire 24 h after creation if never published
  * private replies — exactly one DM per comment, within 7 days of the comment
"""
from __future__ import annotations

from dataclasses import replace
import json
import os
import time
import urllib.parse
from typing import Any

import httpx

from ..config import settings
from ..db import log_event
from .base import (
    AudioTrack,
    AuthError,
    Adapter,
    IncomingComment,
    Insights,
    MediaSpec,
    ProfileStats,
    PublishError,
    PublishResult,
)
from .ratelimit import human_delay

CAROUSEL_MAX = 10
REEL_MAX_SECONDS = 15 * 60
CONTAINER_POLL_TIMEOUT = 420     # Reels can take minutes to transcode.
CONTAINER_POLL_INTERVAL = 6


class GraphAdapter(Adapter):
    name = "graph"

    def __init__(self, ig_user_id: str, access_token: str, *, fb_page_id: str = ""):
        if not ig_user_id or not access_token:
            raise AuthError("Graph adapter needs both an IG user id and an access token.")
        self.ig_user_id = ig_user_id
        self.token = access_token
        self.fb_page_id = fb_page_id
        self.base = f"https://graph.facebook.com/{settings().graph_version}"

    # ── transport ───────────────────────────────────────────────────────────
    def _client(self) -> httpx.Client:
        # No connection pooling across calls on purpose: an idle pool holds
        # sockets and TLS buffers we would rather not keep on a 1 GB box.
        return httpx.Client(timeout=httpx.Timeout(45.0, connect=15.0))

    def _request(self, method: str, path: str, **params) -> dict[str, Any]:
        params.setdefault("access_token", self.token)
        url = f"{self.base}/{path.lstrip('/')}"
        with self._client() as c:
            if method == "GET":
                r = c.get(url, params=params)
            else:
                r = c.post(url, data=params)

        try:
            payload = r.json()
        except ValueError:
            raise PublishError(f"Graph API returned non-JSON ({r.status_code})", retryable=True)

        if "error" in payload:
            err = payload["error"]
            msg = err.get("message", "unknown Graph error")
            code = err.get("code")
            sub = err.get("error_subcode")
            err_user = err.get("error_user_msg") or ""
            # 190 = token problem; 10/200-299 = permission problem. Not retryable.
            if code == 190 or code in (102, 463, 467):
                raise AuthError(f"Instagram token rejected: {msg}")
            if code in (4, 17, 32, 613) or r.status_code == 429:
                raise PublishError(f"Rate limited by Meta: {msg}", retryable=True, code="ratelimit")
            if code in (1, 2) or r.status_code >= 500:
                raise PublishError(f"Transient Graph error: {msg}", retryable=True)
            if code == 10 and (sub == 2207081 or "trial" in err_user.lower()):
                raise PublishError(
                    f"Graph error {code}/{sub}: {err_user or msg}",
                    retryable=False, code="trial_not_eligible",
                )
            raise PublishError(f"Graph error {code}/{sub}: {msg}", retryable=False, code=str(code))

        return payload

    def get(self, path: str, **params) -> dict[str, Any]:
        return self._request("GET", path, **params)

    def post(self, path: str, **params) -> dict[str, Any]:
        return self._request("POST", path, **params)

    # ── media URL mapping ───────────────────────────────────────────────────
    def _public_url(self, local_path: str) -> str:
        """Map a locally rendered file onto the public /m/ route with cache-busting."""
        name = os.path.basename(local_path)
        root = settings().public_url.rstrip("/")
        url = f"{root}/m/{urllib.parse.quote(name)}"
        try:
            st = os.stat(local_path)
            return f"{url}?v={int(st.st_mtime)}"
        except OSError:
            return url

    # ── verification / profile ──────────────────────────────────────────────
    def verify(self) -> ProfileStats:
        # graph.facebook.com IGUser nodes do not expose `account_type` (only
        # graph.instagram.com does); any account reachable here is Business/Creator.
        data = self.get(
            self.ig_user_id,
            fields="id,username,followers_count,follows_count,media_count",
        )
        if "account_type" in data:
            acct = (data.get("account_type") or "").upper()
            if acct not in ("BUSINESS", "MEDIA_CREATOR", "CREATOR"):
                raise AuthError(
                    f"Account type is {acct or 'UNKNOWN'}. Instagram's publishing API only "
                    "works on Business or Creator accounts — convert it in the Instagram app "
                    "(Settings → Account type) and link it to a Facebook Page."
                )
        return ProfileStats(
            followers=int(data.get("followers_count", 0)),
            following=int(data.get("follows_count", 0)),
            media_count=int(data.get("media_count", 0)),
        )

    def profile(self) -> ProfileStats:
        data = self.get(
            self.ig_user_id, fields="followers_count,follows_count,media_count"
        )
        stats = ProfileStats(
            followers=int(data.get("followers_count", 0)),
            following=int(data.get("follows_count", 0)),
            media_count=int(data.get("media_count", 0)),
        )
        try:
            ins = self.get(
                f"{self.ig_user_id}/insights", metric="reach", period="days_28"
            )
            vals = ins.get("data", [{}])[0].get("values", [{}])
            stats.reach_28d = int(vals[-1].get("value", 0))
        except PublishError:
            pass
        return stats

    def remaining_publish_quota(self) -> int:
        """Ask Instagram how many API posts this account has left today."""
        try:
            data = self.get(f"{self.ig_user_id}/content_publishing_limit",
                            fields="config,quota_usage")
            entry = (data.get("data") or [{}])[0]
            used = int(entry.get("quota_usage", 0))
            cap = int((entry.get("config") or {}).get("quota_total", 50))
            return max(0, cap - used)
        except PublishError:
            return -1   # unknown; the local ledger still applies

    # ── publishing ──────────────────────────────────────────────────────────
    def publish(self, spec: MediaSpec) -> PublishResult:
        if not spec.files:
            raise PublishError("Nothing to publish: media list is empty.", retryable=False)

        fmt = spec.format
        if fmt == "reel":
            try:
                container = self._container_reel(spec)
            except PublishError as exc:
                if spec.trial and exc.code == "trial_not_eligible":
                    log_event(
                        "trial reel not eligible on this account; retrying as regular feed reel",
                        level="warn", scope="graph",
                    )
                    container = self._container_reel(replace(spec, trial=False, share_to_feed=True))
                else:
                    raise
        elif fmt == "carousel":
            container = self._container_carousel(spec)
        elif fmt == "story":
            container = self._container_story(spec)
        elif fmt == "image":
            container = self._container_image(spec)
        else:
            raise PublishError(f"Unsupported format {fmt!r}", retryable=False)

        self._await_container(container)
        human_delay(1.5)

        try:
            published = self.post(f"{self.ig_user_id}/media_publish", creation_id=container)
        except httpx.RequestError as exc:
            # The request may have reached Instagram even though the response
            # did not reach us. Retrying with a fresh container could publish
            # the same Reel twice, so leave reconciliation to the operator.
            raise PublishError(
                f"Instagram publish response was lost; container {container} may already be live.",
                retryable=False, code="publish_uncertain",
            ) from exc
        except PublishError as exc:
            if exc.retryable:
                raise PublishError(
                    f"Instagram did not confirm the publish; container {container} may already be live.",
                    retryable=False, code="publish_uncertain",
                ) from exc
            raise
        media_id = published.get("id", "")
        if not media_id:
            raise PublishError(
                f"media_publish returned no id; container {container} may already be live.",
                retryable=False, code="publish_uncertain",
            )

        permalink = ""
        try:
            permalink = self.get(media_id, fields="permalink").get("permalink", "")
        except PublishError:
            pass

        log_event("published to instagram", scope="graph", media_id=media_id, format=fmt)
        return PublishResult(media_id=media_id, permalink=permalink, raw=published)

    def _container_image(self, spec: MediaSpec) -> str:
        res = self.post(
            f"{self.ig_user_id}/media",
            image_url=self._public_url(spec.files[0]),
            caption=spec.caption[:2200],
        )
        return res["id"]

    def _container_reel(self, spec: MediaSpec) -> str:
        params: dict[str, Any] = {
            "media_type": "REELS",
            "video_url": self._public_url(spec.files[0]),
            "caption": spec.caption[:2200],
            "share_to_feed": "true" if spec.share_to_feed else "false",
        }
        # cover_url is a composed still; thumb_offset only picks a frame out
        # of the video. The field existed here but nothing was ever read from
        # it, so every Reel took frame 0 -- the opening shot, before the hook
        # has typed on. Prefer the cover when the renderer made one.
        if spec.cover_file:
            params["cover_url"] = self._public_url(spec.cover_file)
        else:
            params["thumb_offset"] = 0

        # Attach Instagram-hosted audio (Audio API, June 2026). The track is
        # mixed server-side, so nothing copyrighted is ever embedded in the
        # file we upload — which is what keeps this legitimate.
        if spec.audio_id:
            params["audio_configuration"] = json.dumps({
                "audio_id": spec.audio_id,
                "audio_volume": max(1, min(100, int(spec.audio_volume))),
                "video_volume": max(1, min(100, int(spec.video_volume))),
            })

        # Trial Reels go to non-followers only. SS_PERFORMANCE lets Instagram
        # graduate a winner to the main feed on its own.
        if spec.trial:
            params["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})

        if spec.is_ai_generated:
            params["is_ai_generated"] = "true"

        res = self.post(f"{self.ig_user_id}/media", **params)
        return res["id"]

    def _container_story(self, spec: MediaSpec) -> str:
        path = spec.files[0]
        params: dict[str, Any] = {"media_type": "STORIES"}
        if path.lower().endswith((".mp4", ".mov")):
            params["video_url"] = self._public_url(path)
        else:
            params["image_url"] = self._public_url(path)
        # Stories take no caption — Instagram silently drops it.
        res = self.post(f"{self.ig_user_id}/media", **params)
        return res["id"]

    def _container_carousel(self, spec: MediaSpec) -> str:
        files = spec.files[:CAROUSEL_MAX]
        if len(files) < 2:
            raise PublishError("A carousel needs at least 2 items.", retryable=False)

        children: list[str] = []
        for path in files:
            is_video = path.lower().endswith((".mp4", ".mov"))
            params: dict[str, Any] = {"is_carousel_item": "true"}
            if is_video:
                params["media_type"] = "VIDEO"
                params["video_url"] = self._public_url(path)
            else:
                params["image_url"] = self._public_url(path)
            res = self.post(f"{self.ig_user_id}/media", **params)
            children.append(res["id"])
            human_delay(1.2)

        # Children must finish before the parent will accept them.
        for cid in children:
            self._await_container(cid)

        parent = self.post(
            f"{self.ig_user_id}/media",
            media_type="CAROUSEL",
            children=",".join(children),
            caption=spec.caption[:2200],
        )
        return parent["id"]

    def _await_container(self, container_id: str) -> None:
        """Poll until Instagram finishes processing, or give up."""
        deadline = time.time() + CONTAINER_POLL_TIMEOUT
        last = ""
        while time.time() < deadline:
            data = self.get(container_id, fields="status_code,status")
            code = data.get("status_code", "")
            last = data.get("status", code)
            if code == "FINISHED":
                return
            if code == "ERROR":
                raise PublishError(
                    f"Instagram rejected the media: {last}", retryable=False, code="media_error"
                )
            if code == "EXPIRED":
                raise PublishError("Container expired before publish.", retryable=False)
            time.sleep(CONTAINER_POLL_INTERVAL)
        raise PublishError(
            f"Container still processing after {CONTAINER_POLL_TIMEOUT}s (last: {last})",
            retryable=True,
        )

    # ── insights ────────────────────────────────────────────────────────────
    def insights(self, media_id: str) -> Insights:
        """Pull per-post metrics.

        Metric availability varies by media type, and asking for one the media
        does not support fails the whole call — so we ask for the common set,
        then try the Reels-only extras separately.
        """
        out = Insights()
        common = "reach,saved,shares,likes,comments,total_interactions"
        try:
            data = self.get(f"{media_id}/insights", metric=common)
            for item in data.get("data", []):
                name = item.get("name")
                vals = item.get("values") or [{}]
                val = int(vals[0].get("value", 0) or 0)
                if name == "reach":
                    out.reach = val
                elif name == "saved":
                    out.saves = val
                elif name == "shares":
                    out.shares = val
                elif name == "likes":
                    out.likes = val
                elif name == "comments":
                    out.comments = val
        except PublishError as exc:
            log_event(f"insights (common) failed: {exc}", level="warn", scope="graph")

        # Meta deprecated media `plays` for all Graph API versions in April
        # 2025. `views` is its replacement and is available to Reels, feed,
        # and story media. Keep the internal `plays` field for DB compatibility.
        for metric, attr in (("views", "plays"),
                             ("ig_reels_avg_watch_time", "watch_s"),
                             ("reels_skip_rate", "skip_rate")):
            try:
                data = self.get(f"{media_id}/insights", metric=metric)
                points = data.get("data") or []
                if not points:
                    continue
                vals = points[0].get("values") or []
                if not vals or "value" not in vals[0]:
                    continue
                raw = float(vals[0].get("value") or 0)
                # avg_watch_time comes back in milliseconds.
                if attr == "watch_s":
                    out.watch_s = raw / 1000.0
                elif attr == "skip_rate":
                    out.skip_rate = min(1.0, max(0.0, raw / 100.0 if raw > 1 else raw))
                else:
                    out.plays = int(raw)
                    out.views_available = True
            except PublishError:
                continue

        if not out.impressions:
            out.impressions = out.reach

        # Instagram exposes no "replays" metric, but plays beyond reach are by
        # definition repeat views — which is exactly what a seamless loop buys
        # you, and it all counts as watch time.
        if out.plays and out.reach:
            out.replays = max(0, out.plays - out.reach)
        return out

    # ── comments & DMs ──────────────────────────────────────────────────────
    def fetch_comments(self, media_id: str, since: int = 0) -> list[IncomingComment]:
        out: list[IncomingComment] = []
        try:
            data = self.get(
                f"{media_id}/comments",
                fields="id,text,timestamp,username,from",
                limit=50,
            )
        except PublishError as exc:
            log_event(f"comment fetch failed: {exc}", level="warn", scope="graph")
            return out

        for c in data.get("data", []):
            ts = _parse_ts(c.get("timestamp", ""))
            if since and ts <= since:
                continue
            user = c.get("username") or (c.get("from") or {}).get("username", "")
            out.append(
                IncomingComment(
                    comment_id=c.get("id", ""),
                    media_id=media_id,
                    from_user=user,
                    text=c.get("text", ""),
                    ts=ts,
                )
            )
        return out

    def reply_to_comment(self, comment_id: str, text: str) -> bool:
        """Public reply, threaded under the original comment."""
        try:
            self.post(f"{comment_id}/replies", message=text[:2200])
            return True
        except PublishError as exc:
            log_event(f"comment reply failed: {exc}", level="warn", scope="graph")
            return False

    def private_reply(self, comment_id: str, text: str) -> bool:
        """DM the person who left a comment.

        This is the Private Replies feature of the Messenger API for Instagram:
        one message per comment, inside a 7-day window. It is the only
        sanctioned way to put a link in someone's inbox, and it is the engine of
        the comment-to-DM funnel — the viewer asked for it by commenting, so it
        is also the version a recipient actually welcomes.
        """
        try:
            self.post(
                f"{self.ig_user_id}/messages",
                recipient=f'{{"comment_id":"{comment_id}"}}',
                message=f'{{"text":{_json_str(text)}}}',
            )
            return True
        except PublishError as exc:
            log_event(f"private reply failed: {exc}", level="warn", scope="graph",
                      comment_id=comment_id)
            return False

    def send_dm(self, ig_user_id: str, text: str) -> bool:
        """Reply inside an existing conversation (24 h standard messaging window).

        Instagram offers no API for *starting* a conversation with someone who
        has not messaged you, and that is deliberate. Cold DM blasting needs the
        private adapter, and it is the single fastest way to get an account
        restricted — see docs/ADAPTERS.md.
        """
        try:
            self.post(
                f"{self.ig_user_id}/messages",
                recipient=f'{{"id":"{ig_user_id}"}}',
                message=f'{{"text":{_json_str(text)}}}',
            )
            return True
        except PublishError as exc:
            log_event(f"dm failed: {exc}", level="warn", scope="graph")
            return False

    def fetch_dm_messages(self, limit: int = 15) -> list[dict[str, Any]]:
        """Poll recent incoming direct Instagram DMs (requires instagram_manage_messages)."""
        try:
            data = self.get(
                f"{self.ig_user_id}/conversations",
                platform="instagram",
                fields="id,updated_time,messages.limit(6){id,message,from,created_time}",
                limit=max(1, min(25, int(limit))),
            )
        except PublishError as exc:
            msg = str(exc)
            if "permission" in msg.lower() or "capability" in msg.lower() or "100" in msg:
                return []
            log_event(f"DM inbox fetch skipped: {msg[:180]}", level="debug", scope="graph")
            return []

        inbox: list[dict[str, Any]] = []
        for conv in data.get("data") or []:
            msgs = (conv.get("messages") or {}).get("data") or []
            if not msgs:
                continue
            # Inspect the latest message only so we respond once to the open thread turn
            latest = msgs[0]
            sender = latest.get("from") or {}
            sender_id = str(sender.get("id") or "")
            if not sender_id or sender_id == str(self.ig_user_id):
                continue
            text = str(latest.get("message") or "").strip()
            msg_id = str(latest.get("id") or "").strip()
            from_user = str(sender.get("username") or sender_id)
            ts = _parse_ts(str(latest.get("created_time") or ""))
            if not msg_id or not text or from_user.startswith("__deleted__"):
                continue
            # Instagram Messaging rejects replies > 24h after the user's message (code 10/2534022)
            if ts and ts < int(time.time()) - 23 * 3600:
                continue
            inbox.append({
                "message_id": msg_id,
                "conversation_id": str(conv.get("id") or ""),
                "sender_id": sender_id,
                "from_user": from_user,
                "text": text,
                "ts": ts,
            })
        return inbox

    def update_bio_link(self, url: str) -> bool:
        # Instagram exposes no write access to profile fields. The link-in-bio
        # router exists precisely so you only ever paste one URL by hand.
        return False

    # ── audio ───────────────────────────────────────────────────────────────
    def search_audio(
        self, query: str = "", *, audio_type: str = "music", limit: int = 25
    ) -> list[AudioTrack]:
        """Search Instagram's audio catalogue, or get trending with no query.

        Two things to know before relying on this:

        * It is only available on the Facebook Login and Unified Login auth
          paths. An app built on **Instagram Login cannot call it** — Cadence
          falls back to its local royalty-free library in that case.
        * Meta returns only audio "authorized for third party use", so the
          selection is narrower than the in-app picker. A sound you saw
          trending in the app may simply not be here. That is a licensing
          boundary, not a bug, and working around it would mean embedding
          music we have no right to.
        """
        if audio_type not in ("music", "original_sound"):
            audio_type = "music"
        params: dict[str, Any] = {
            "audio_type": audio_type,
            "user_id": self.ig_user_id,
            "limit": max(1, min(50, limit)),
        }
        if query:
            params["search_query"] = query

        try:
            data = self.get("ig_audio", **params)
        except PublishError as exc:
            log_event(f"audio search unavailable: {exc}", level="warn", scope="graph")
            return []

        out: list[AudioTrack] = []
        for item in (data.get("audio") or data.get("data") or []):
            aid = str(item.get("audio_id") or item.get("id") or "")
            if not aid:
                continue
            out.append(
                AudioTrack(
                    audio_id=aid,
                    title=str(item.get("title") or ""),
                    artist=str(item.get("display_artist")
                              or item.get("ig_username") or ""),
                    audio_type=audio_type,
                    duration_ms=int(item.get("duration_in_ms") or 0),
                    is_ads_eligible=bool(item.get("is_ads_eligible")),
                    download_url=str(item.get("download_url") or ""),
                )
            )
        return out

    def audio_info(self, audio_id: str) -> AudioTrack | None:
        try:
            item = self.get(
                audio_id,
                user_id=self.ig_user_id,
                fields="audio_id,title,display_artist,duration_in_ms,is_ads_eligible",
            )
        except PublishError:
            return None
        return AudioTrack(
            audio_id=str(item.get("audio_id") or audio_id),
            title=str(item.get("title") or ""),
            artist=str(item.get("display_artist") or ""),
            duration_ms=int(item.get("duration_in_ms") or 0),
            is_ads_eligible=bool(item.get("is_ads_eligible")),
        )

    # ── research ────────────────────────────────────────────────────────────
    def hashtag_reach(self, tag: str) -> dict[str, Any]:
        """Media volume for a hashtag. Capped by Meta at 30 unique hashtags per
        rolling 7 days per account, so the planner caches aggressively."""
        tag = tag.lstrip("#")
        search = self.get(
            "ig_hashtag_search", user_id=self.ig_user_id, q=tag
        )
        items = search.get("data") or []
        if not items:
            return {"tag": tag, "found": False}
        hid = items[0]["id"]
        top = self.get(
            f"{hid}/top_media",
            user_id=self.ig_user_id,
            fields="id,like_count,comments_count",
            limit=25,
        )
        media = top.get("data", [])
        likes = [int(m.get("like_count", 0) or 0) for m in media]
        avg = sum(likes) / len(likes) if likes else 0
        return {"tag": tag, "found": True, "hashtag_id": hid,
                "top_median_likes": avg, "sampled": len(media)}

    def recent_media(self, limit: int = 50) -> list[dict[str, Any]]:
        """List recent feed/Reel posts published on the connected IG profile."""
        data = self.get(
            f"{self.ig_user_id}/media",
            fields="id,caption,media_type,media_product_type,permalink,timestamp,thumbnail_url,media_url",
            limit=max(1, min(100, int(limit))),
        )
        return [
            {
                "id": str(raw.get("id") or ""),
                "caption": str(raw.get("caption") or "").strip(),
                "media_type": str(raw.get("media_type") or ""),
                "media_product_type": str(raw.get("media_product_type") or ""),
                "permalink": str(raw.get("permalink") or ""),
                "timestamp": _parse_ts(str(raw.get("timestamp") or "")),
            }
            for raw in (data.get("data") or [])
        ]

    def recent_stories(self, limit: int = 25) -> list[dict[str, Any]]:
        """List currently active IG Stories (up to 24h) on the connected profile."""
        try:
            data = self.get(
                f"{self.ig_user_id}/stories",
                fields="id,media_type,timestamp,permalink",
                limit=max(1, min(50, int(limit))),
            )
        except PublishError:
            return []
        return [
            {
                "id": str(raw.get("id") or ""),
                "media_type": str(raw.get("media_type") or ""),
                "permalink": str(raw.get("permalink") or ""),
                "timestamp": _parse_ts(str(raw.get("timestamp") or "")),
            }
            for raw in (data.get("data") or [])
        ]


def _parse_ts(iso: str) -> int:
    """Graph timestamps look like 2026-11-27T09:15:00+0000."""
    if not iso:
        return 0
    import datetime as _dt
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S+0000"):
        try:
            return int(_dt.datetime.strptime(iso, fmt).timestamp())
        except ValueError:
            continue
    return 0


def _json_str(s: str) -> str:
    import json
    return json.dumps(s[:900])
