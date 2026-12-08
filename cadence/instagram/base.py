"""The adapter contract.

Cadence never calls Instagram directly. It calls an adapter, so the risky
surface is isolated in one swappable file:

  GraphAdapter   — Instagram's official Graph API. Sanctioned, stable, and
                   capable of everything that makes money here: Reels,
                   carousels, images, Stories, insights, public comment
                   replies, and (the important one) Private Replies, which let
                   you DM a person who commented. Default.

  PrivateAdapter — instagrapi against the internal mobile API. Violates the
                   Instagram ToS. Off by default, and the scheduler refuses to
                   use it unless you explicitly opt in per account.

  MockAdapter    — logs what it *would* have done. What DRY_RUN uses, and what
                   the test suite runs against.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class PublishError(RuntimeError):
    """Raised when a publish fails. `retryable` drives the backoff policy."""

    def __init__(self, message: str, *, retryable: bool = False, code: str = ""):
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class AuthError(PublishError):
    def __init__(self, message: str):
        super().__init__(message, retryable=False, code="auth")


@dataclass
class AudioTrack:
    """A track from Instagram's Audio API.

    `audio_id` is what gets attached at publish time. `download_url` is a
    preview that expires after roughly 36 hours, so it is never persisted as a
    way of obtaining the audio — Instagram mixes the real track server-side.
    """

    audio_id: str
    title: str = ""
    artist: str = ""
    audio_type: str = "music"          # music | original_sound
    duration_ms: int = 0
    is_ads_eligible: bool = False
    download_url: str = ""


@dataclass
class MediaSpec:
    """What to publish. `files` are LOCAL paths; the adapter is responsible for
    making them reachable by Instagram (the Graph API pulls from a public URL,
    so GraphAdapter maps local paths onto CADENCE_PUBLIC_URL)."""

    format: str                       # reel | carousel | image | story
    files: list[str] = field(default_factory=list)
    caption: str = ""
    cover_file: str | None = None
    share_to_feed: bool = True

    # Instagram-hosted audio, attached at publish time (Audio API, June 2026).
    # Volumes are 1-100. For a silent typographic Reel we want the music at
    # full and the video muted; with a voiceover baked in, the music ducks.
    audio_id: str = ""
    audio_volume: int = 100
    video_volume: int = 0

    # Trial Reels: delivered to non-followers only, so a format can be tested
    # cold without spending it on the existing audience.
    trial: bool = False

    # Meta's AI-content disclosure flag. Cadence generates its own imagery, so
    # this is set honestly rather than left off.
    is_ai_generated: bool = False


@dataclass
class PublishResult:
    media_id: str
    permalink: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class Insights:
    reach: int = 0
    impressions: int = 0
    likes: int = 0
    comments: int = 0
    saves: int = 0
    shares: int = 0
    plays: int = 0
    views_available: bool = False
    watch_s: float = 0.0
    skip_rate: float | None = None
    follows: int = 0
    profile_taps: int = 0
    replays: int = 0        # a looping Reel earns these, and they are watch time


@dataclass
class ProfileStats:
    followers: int = 0
    following: int = 0
    media_count: int = 0
    reach_28d: int = 0


@dataclass
class IncomingComment:
    comment_id: str
    media_id: str
    from_user: str
    text: str
    ts: int


class Adapter(Protocol):
    name: str

    def verify(self) -> ProfileStats: ...
    def publish(self, spec: MediaSpec) -> PublishResult: ...
    def insights(self, media_id: str) -> Insights: ...
    def profile(self) -> ProfileStats: ...
    def remaining_publish_quota(self) -> int: ...
    def fetch_comments(self, media_id: str, since: int = 0) -> list[IncomingComment]: ...
    def reply_to_comment(self, comment_id: str, text: str) -> bool: ...
    def private_reply(self, comment_id: str, text: str) -> bool: ...
    def update_bio_link(self, url: str) -> bool: ...


def capabilities(adapter_name: str) -> dict[str, bool]:
    """What each adapter can actually do. The UI reads this to grey out
    controls instead of letting you queue something that will fail."""
    if adapter_name == "graph":
        return {
            "publish_reel": True,
            "publish_carousel": True,
            "publish_image": True,
            "publish_story": True,
            "insights": True,
            "comment_reply": True,
            "private_reply": True,     # DM a commenter — ToS-compliant
            "cold_dm": False,          # unsolicited DMs: not possible, by design
            "follow_unfollow": False,
            "hashtag_search": True,    # limited: 30 hashtags / 7 days
            "update_bio_link": False,  # Instagram exposes no write API for bio
            # Audio API, June 2026. Requires Facebook Login or Unified Login —
            # NOT available on the Instagram Login auth path.
            "trending_audio": True,
            "trial_reels": True,       # Trial Reels, December 2025
        }
    if adapter_name == "private":
        return {
            "publish_reel": True,
            "publish_carousel": True,
            "publish_image": True,
            "publish_story": True,
            "insights": True,
            "comment_reply": True,
            "private_reply": True,
            "cold_dm": True,
            "follow_unfollow": True,
            "hashtag_search": True,
            "update_bio_link": True,
            "trending_audio": False,   # no sanctioned audio catalogue here
            "trial_reels": False,
        }
    return {k: True for k in (
        "publish_reel", "publish_carousel", "publish_image", "publish_story",
        "insights", "comment_reply", "private_reply", "cold_dm",
        "follow_unfollow", "hashtag_search", "update_bio_link",
        "trending_audio", "trial_reels",
    )}
