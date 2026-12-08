"""Mock adapter — what DRY_RUN and the smoke test run against.

It accepts everything, records what it was asked to do, and invents plausible
metrics so the learner and the dashboard have something to chew on before you
connect a real account. Nothing leaves the machine.
"""
from __future__ import annotations

import hashlib
import random
import time

from ..db import log_event
from .base import (
    Adapter,
    AudioTrack,
    IncomingComment,
    Insights,
    MediaSpec,
    ProfileStats,
    PublishResult,
)


class MockAdapter(Adapter):
    name = "mock"

    def __init__(self, handle: str = "demo", seed_followers: int = 412):
        self.handle = handle
        self._followers = seed_followers
        self.published: list[MediaSpec] = []

    def verify(self) -> ProfileStats:
        return self.profile()

    def profile(self) -> ProfileStats:
        # Drift upward so the growth chart isn't flat in the demo.
        self._followers += random.randint(0, 4)
        return ProfileStats(
            followers=self._followers,
            following=287,
            media_count=len(self.published),
            reach_28d=self._followers * random.randint(4, 11),
        )

    def remaining_publish_quota(self) -> int:
        return 25 - len(self.published)

    def publish(self, spec: MediaSpec) -> PublishResult:
        self.published.append(spec)
        fake = hashlib.sha1(
            f"{spec.format}{spec.caption[:40]}{time.time()}".encode()
        ).hexdigest()[:17]
        extras = []
        if spec.audio_id:
            extras.append(f"audio={spec.audio_id} "
                          f"({spec.audio_volume}/{spec.video_volume} mix)")
        if spec.trial:
            extras.append("TRIAL (non-followers only)")
        log_event(
            f"DRY RUN: would publish {spec.format} with {len(spec.files)} file(s)"
            + (f" — {', '.join(extras)}" if extras else ""),
            scope="mock",
            caption_preview=spec.caption[:120],
            files=[f.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for f in spec.files],
        )
        return PublishResult(
            media_id=f"mock_{fake}",
            permalink=f"https://example.invalid/dry-run/{fake}",
        )

    def insights(self, media_id: str) -> Insights:
        # Format-plausible numbers: reels reach wider, carousels save better.
        reach = random.randint(300, 4200)
        plays = int(reach * random.uniform(1.0, 1.8))
        return Insights(
            reach=reach,
            impressions=int(reach * random.uniform(1.1, 1.6)),
            likes=int(reach * random.uniform(0.02, 0.09)),
            comments=random.randint(0, 24),
            saves=int(reach * random.uniform(0.004, 0.035)),
            shares=int(reach * random.uniform(0.002, 0.028)),
            plays=plays,
            views_available=True,
            watch_s=random.uniform(2.5, 14.0),
            follows=random.randint(0, 19),
            profile_taps=random.randint(0, 60),
            replays=max(0, plays - reach),
        )

    def search_audio(self, query: str = "", *, audio_type: str = "music",
                     limit: int = 25) -> list[AudioTrack]:
        """Plausible fake tracks so the audio UI and picker work in dry run.

        Licensed music and original sounds are distinct catalogues with
        distinct ids — mirroring that matters, because sharing ids between
        them would silently dedupe one away.
        """
        if audio_type == "original_sound":
            titles = [
                ("the one about seed oils", "@nutritionhonestly"),
                ("barrier repair pov", "@skin.notes"),
                ("5am vs 7am", "@slowmornings"),
                ("original audio", "@quietfitness"),
                ("walking is underrated", "@dailysteps"),
            ]
            # Original sounds are typically short — that is the whole point of
            # the Reel-pacing path, so make the fixture exercise it.
            dur = lambda: random.randint(8_000, 22_000)   # noqa: E731
        else:
            titles = [
                ("Soft Focus", "Lumen Hale"), ("Slow Morning", "Ada Ness"),
                ("Quiet Hours", "Fenwick"), ("Open Window", "Marrow & Vale"),
                ("Even Light", "Juniper Sky"), ("Low Tide", "Coastal Theory"),
                ("Paper Lanterns", "Ilse Monroe"), ("Warm Static", "North Field"),
            ]
            dur = lambda: random.randint(15_000, 45_000)  # noqa: E731

        random.shuffle(titles)
        return [
            AudioTrack(
                audio_id=f"mock_{audio_type}_{abs(hash((audio_type, t))) % 10**12}",
                title=t, artist=a, audio_type=audio_type,
                duration_ms=dur(),
                is_ads_eligible=random.random() < 0.6,
            )
            for t, a in titles[: min(limit, len(titles))]
        ]

    def audio_info(self, audio_id: str) -> AudioTrack | None:
        return AudioTrack(audio_id=audio_id, title="Mock Track", artist="Mock Artist")

    def fetch_comments(self, media_id: str, since: int = 0) -> list[IncomingComment]:
        if random.random() < 0.55:
            return []
        word = random.choice(["RESET", "ENERGY", "GLOW", "how long does this take?"])
        return [
            IncomingComment(
                comment_id=f"mc_{random.randint(10**6, 10**7)}",
                media_id=media_id,
                from_user=f"demo_user_{random.randint(10, 99)}",
                text=word,
                ts=int(time.time()),
            )
        ]

    def reply_to_comment(self, comment_id: str, text: str) -> bool:
        log_event(f"DRY RUN: would reply publicly: {text[:80]}", scope="mock")
        return True

    def private_reply(self, comment_id: str, text: str) -> bool:
        log_event(f"DRY RUN: would DM commenter: {text[:80]}", scope="mock")
        return True

    def send_dm(self, ig_user_id: str, text: str) -> bool:
        log_event(f"DRY RUN: would DM {ig_user_id}: {text[:80]}", scope="mock")
        return True

    def update_bio_link(self, url: str) -> bool:
        return True
