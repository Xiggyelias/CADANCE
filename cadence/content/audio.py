"""Choosing audio for a Reel.

There are exactly three legitimate ways to put sound on a Reel, and Cadence
supports all three in this order of preference:

1. **Instagram's Audio API** (June 2026) — search Meta's catalogue and attach a
   track by id at publish time. Instagram mixes it server-side, so nothing
   licensed is ever embedded in the file we upload. This is the only way to get
   a *trending* sound on an API-published Reel, and the only way that is both
   legal and sanctioned. Requires the Facebook Login or Unified Login auth
   path; apps on Instagram Login cannot call it.

2. **A local royalty-free track**, mixed into the file by ffmpeg. Works
   everywhere, including the Instagram Login path and the private adapter.
   You supply the files and their licences (see assets/music/README.md).

3. **Silence.** Honest fallback. A silent Reel still publishes; it just gives
   up the audio signal.

What we will never do: embed a commercial track we have no licence for. It gets
the audio muted or the post pulled, it can land a repeat-infringement strike on
the account, and on a monetised account it is simply theft. Every automation
tool that promises "trending audio on autopilot" without the Audio API is doing
exactly this.

── Which track, though ──────────────────────────────────────────────────────
For text-led educational Reels the rules are unusually clear:

* **Instrumental, or near enough.** Lyrics compete with on-screen text for the
  same language-processing attention. A viewer reading your hook cannot also
  parse a chorus.
* **Steady, low-drama.** No big drops. The viewer should finish the sentence,
  not the song.
* **Trending beats perfect.** A merely-fine trending sound generally
  out-distributes an ideal obscure one, because the sound page is its own
  discovery surface.
* **Rotate.** The same track on twenty posts makes a feed feel like a
  template. Cadence enforces a cooldown.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import random
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from ..config import settings
from ..db import ex, jdump, jload, log_event, now, q, q1

TRENDING_TTL = 6 * 3600          # refresh the cached trending list this often
TRACK_COOLDOWN_DAYS = 10         # don't reuse a track inside this window

# How fast "trending" goes stale. A sound at the top of the charts today is
# ordinary in a week and embarrassing in three, so the viral term in the score
# halves roughly every 2.5 days and is worthless past about a week. This is the
# single most important constant in this file: cache trending audio without
# decay and you end up riding sounds that died a month ago.
TRENDING_HALFLIFE_H = 60.0
TRENDING_DEAD_H = 24 * 10

# Rank assigned to tracks found by catalogue search rather than a trending
# pull. They are usable and on-brand, but they are not viral, and the scoring
# must not pretend otherwise.
CATALOGUE_RANK = 500

# Search terms spanning mainstream viral & wellness factions: Afrobeat, Amapiano,
# Hip-Hop, Pop, R&B, and warm chill grooves that pull diverse audiences in.
GENRE_QUERIES: tuple[str, ...] = (
    "afrobeat",
    "afrobeats",
    "amapiano",
    "noma",
    "hip hop",
    "pop",
    "r&b",
    "afro chill",
    "afropop",
)

MOOD_QUERIES: dict[str, tuple[str, ...]] = {
    "skincare":    ("afro chill", "r&b chill", "lofi chill", "soft pop", "warm piano"),
    "weight_loss": ("afrobeat", "hip hop", "pop", "amapiano", "uplifting beat"),
    "nutrition":   ("afrobeats", "pop", "r&b groove", "afro groove", "warm acoustic"),
    "fitness":     ("hip hop", "afrobeat", "amapiano", "noma", "pop workout", "workout beat"),
    "energy":      ("pop", "amapiano", "afrobeat", "hip hop", "afro chill"),
    "wellbeing":   ("r&b", "afro chill", "soft pop", "peaceful ambient", "warm acoustic"),
    "general":     ("pop", "hip hop", "afrobeat", "amapiano", "noma", "uplifting instrumental"),
}

TOPIC_VIBE_HINTS: dict[str, tuple[str, ...]] = {
    "fitness":     ("afrobeat", "amapiano", "hip hop", "noma", "workout", "beat", "energetic", "pop", "drive", "pulse", "afro"),
    "weight_loss": ("afrobeat", "amapiano", "pop", "hip hop", "noma", "uplifting", "beat", "groove", "afro", "motivation"),
    "energy":      ("amapiano", "pop", "afrobeat", "hip hop", "afro", "noma", "morning", "bounce", "groove", "uplifting"),
    "nutrition":   ("afrobeats", "afrobeat", "pop", "r&b", "afro", "groove", "warm", "acoustic", "kitchen", "chill"),
    "skincare":    ("afro chill", "r&b", "chill", "lofi", "soft", "pop", "piano", "ambient", "warm"),
    "wellbeing":   ("afro chill", "r&b", "chill", "peaceful", "acoustic", "warm", "ambient", "calm", "pop"),
    "general":     ("pop", "hip hop", "afrobeat", "amapiano", "noma", "afro", "groove", "uplifting", "chill"),
}


@dataclass
class AudioChoice:
    """The audio decision for one post, stored on the post row."""

    source: str = "silent"          # ig_audio | local | silent
    audio_id: str = ""              # Instagram audio id (source=ig_audio)
    title: str = ""
    artist: str = ""
    audio_type: str = "music"       # music | original_sound
    is_viral: bool = False          # currently trending, not just catalogue
    duration_s: float = 0.0
    local_path: str = ""            # source=local
    licence: str = ""
    attribution: str = ""           # text we must put in the caption, if any
    audio_volume: int = 100
    video_volume: int = 0
    baked_music: bool = False
    preview_url: str = ""
    preview_title: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Any) -> "AudioChoice":
        if not isinstance(data, dict):
            return cls()
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    def describe(self) -> str:
        if self.source == "ig_audio":
            who = f" — {self.artist}" if self.artist else ""
            kind = "trending" if self.is_viral else "catalogue"
            if self.audio_type == "original_sound":
                kind += " original sound"
            return f"{self.title or self.audio_id}{who} ({kind})"
        if self.source == "local":
            return f"{self.title or pathlib.Path(self.local_path).stem} ({self.licence or 'local'})"
        return "no audio"


# ── Instagram Audio API ─────────────────────────────────────────────────────
def _live_mode() -> bool:
    try:
        from ..flags import dry_run

        return not dry_run()
    except Exception:
        return False


def _upsert_track(
    account_id: int,
    t: Any,
    rank: int,
    ts: int,
    *,
    trending: bool,
    tag: str = "",
) -> bool:
    """Upsert one Instagram audio track, keeping current rank & merged genre tags."""
    try:
        clean_tag = re.sub(r"[^a-z0-9_]+", "_", tag.lower()).strip("_") if tag else ""
        existing = q1(
            "SELECT tags FROM audio_tracks WHERE account_id=? AND audio_id=?",
            (account_id, t.audio_id),
        )
        old_raw = existing["tags"] if (existing and "tags" in existing.keys()) else ""
        old_tags = [x for x in str(old_raw or "").split(",") if x]
        if clean_tag and clean_tag not in old_tags:
            old_tags.append(clean_tag)
        merged_tags = ",".join(old_tags[-8:])
        ex(
            """INSERT INTO audio_tracks(account_id,audio_id,audio_type,title,
                   artist,duration_ms,is_ads_eligible,download_url,trending_rank,
                   last_trending_at,peak_rank,discovered_at,fetched_at,tags)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(account_id,audio_id) DO UPDATE SET
                   title=excluded.title,
                   artist=excluded.artist,
                   duration_ms=excluded.duration_ms,
                   download_url=COALESCE(NULLIF(excluded.download_url, ''), audio_tracks.download_url),
                   trending_rank=excluded.trending_rank,
                   last_trending_at=MAX(audio_tracks.last_trending_at,
                                        excluded.last_trending_at),
                   peak_rank=MIN(audio_tracks.peak_rank, excluded.peak_rank),
                   fetched_at=excluded.fetched_at,
                   tags=excluded.tags""",
            (
                account_id, t.audio_id, t.audio_type, t.title, t.artist,
                t.duration_ms, 1 if t.is_ads_eligible else 0,
                str(getattr(t, "download_url", "") or ""), rank,
                ts if trending else 0, rank, ts, ts, merged_tags,
            ),
        )
        return True
    except Exception:
        return False


def purge_mock_tracks(account_id: int | None = None) -> int:
    """Remove simulated dry-run mock_* tracks before live Meta selection."""
    try:
        if account_id is not None:
            row = q1(
                "SELECT COUNT(*) AS n FROM audio_tracks WHERE account_id=? AND audio_id LIKE 'mock_%'",
                (account_id,),
            )
            count = int(row["n"] or 0) if row else 0
            if count:
                ex(
                    "DELETE FROM audio_tracks WHERE account_id=? AND audio_id LIKE 'mock_%'",
                    (account_id,),
                )
            return count
        row = q1("SELECT COUNT(*) AS n FROM audio_tracks WHERE audio_id LIKE 'mock_%'")
        count = int(row["n"] or 0) if row else 0
        if count:
            ex("DELETE FROM audio_tracks WHERE audio_id LIKE 'mock_%'")
        return count
    except Exception:
        return 0


def refresh_trending(account: dict[str, Any], adapter, *, force: bool = False) -> int:
    """Populate the audio cache from Instagram. Returns tracks stored."""
    account_id = int(account["id"])
    is_mock_adapter = getattr(adapter, "name", "") == "mock"
    if not is_mock_adapter:
        purge_mock_tracks(account_id)

    if not force:
        newest = q1(
            "SELECT MAX(fetched_at) t FROM audio_tracks WHERE account_id=?",
            (account_id,),
        )
        if newest and newest["t"] and now() - int(newest["t"]) < TRENDING_TTL:
            return 0

    search = getattr(adapter, "search_audio", None)
    if not callable(search):
        return 0

    stored = 0
    seen: set[str] = set()
    ts = now()

    def store(t, rank: int, trending: bool, tag: str = "") -> bool:
        """Upsert one track; still merges tags if seen under a later genre query."""
        if not is_mock_adapter and str(t.audio_id).startswith("mock_"):
            return False
        already = t.audio_id in seen
        seen.add(t.audio_id)
        if already:
            if tag:
                # Merge the newly discovered genre/topic tag without overwriting trending rank.
                clean_tag = re.sub(r"[^a-z0-9_]+", "_", tag.lower()).strip("_")
                row = q1("SELECT tags FROM audio_tracks WHERE account_id=? AND audio_id=?", (account_id, t.audio_id))
                old = [x for x in str(row["tags"] if row and "tags" in row.keys() else "").split(",") if x]
                if clean_tag and clean_tag not in old:
                    ex("UPDATE audio_tracks SET tags=? WHERE account_id=? AND audio_id=?",
                       (",".join((old + [clean_tag])[-8:]), account_id, t.audio_id))
            return False
        return _upsert_track(account_id, t, rank, ts, trending=trending, tag=tag)

    # ── 1. What is actually trending ────────────────────────────────────────
    for audio_type in ("music", "original_sound"):
        try:
            tracks = search("", audio_type=audio_type, limit=30)
        except Exception as exc:
            log_event(f"trending {audio_type} unavailable: {exc}",
                      level="warn", scope="audio")
            continue
        for rank, t in enumerate(tracks):
            if store(t, rank, trending=True, tag="trending"):
                stored += 1

    # ── 2. Genre & topic catalogue fill (Afrobeat, Amapiano, Noma, moods) ───
    # Deduplicate search queries while tagging each matched topic & vibe.
    queries: list[tuple[str, str]] = [(gq, gq) for gq in GENRE_QUERIES]
    for topic, terms in MOOD_QUERIES.items():
        if topic == "general":
            continue
        for term in terms[:2]:
            queries.append((term, f"{topic}_{term}"))

    queried_terms: set[str] = set()
    for offset, (term, tag) in enumerate(queries):
        norm = term.strip().lower()
        if not norm or norm in queried_terms:
            continue
        queried_terms.add(norm)
        try:
            tracks = search(term, audio_type="music", limit=10)
        except Exception:
            continue
        for i, t in enumerate(tracks):
            if store(t, CATALOGUE_RANK + offset * 10 + i, trending=False, tag=tag):
                stored += 1

    # Tracks absent from this pull keep their old last_trending_at, so the
    # freshness term decays them out on its own. Nothing is deleted — a track
    # that falls off the charts is still perfectly usable background music.
    if stored:
        log_event(f"cached {stored} audio track(s)", scope="audio",
                  account_id=account_id)
    return stored


def trending_freshness(last_trending_at: int) -> float:
    """How trending a track still is, in [0, 1].

    Exponential decay from when it was last seen on a trending pull. A track
    never seen trending scores 0 — it is catalogue music, not a viral sound.
    """
    if not last_trending_at:
        return 0.0
    hours = (now() - int(last_trending_at)) / 3600.0
    if hours >= TRENDING_DEAD_H:
        return 0.0
    return 0.5 ** (hours / TRENDING_HALFLIFE_H)


def _position_score(rank: int) -> float:
    """Top of the chart is worth more than the bottom, with a gentle falloff."""
    if rank >= CATALOGUE_RANK:
        return 0.0
    return 1.0 / (1.0 + rank / 8.0)


# How the three terms trade off. Virality leads, because riding a sound while
# it is climbing is most of the reason to use Instagram audio at all — the
# audio page is its own discovery surface and people browse it.
W_VIRAL, W_PERFORMANCE, W_NOVELTY = 0.50, 0.32, 0.18


def _topic_fit(row: dict[str, Any], topic: str, *, has_voiceover: bool = False) -> float:
    """Measure how well a track's genre tags / title fit the Reel's topic."""
    hints = TOPIC_VIBE_HINTS.get(topic, TOPIC_VIBE_HINTS["general"])
    blob = " ".join((
        str(row.get("tags") or ""),
        str(row.get("title") or ""),
        str(row.get("artist") or ""),
    )).lower()
    if not blob.strip():
        return 0.0
    hits = sum(1 for h in hints if h.replace(" ", "_") in blob or h in blob)
    fit = min(1.0, 0.45 + 0.25 * hits) if hits else (0.15 if topic.lower() in blob else 0.0)
    if has_voiceover and any(k in blob for k in ("instrumental", "beat", "lofi", "chill", "piano", "acoustic", "groove")):
        fit = min(1.0, fit + 0.25)
    return fit


def score_track(
    row: dict[str, Any],
    *,
    duration_s: float = 0.0,
    topic: str = "general",
    has_voiceover: bool = False,
) -> float:
    """Score one cached track for use on the next Reel.

    Balances viral velocity, historical performance, novelty, and topic/genre fit
    (e.g. Afrobeat / Amapiano / Noma grooves vs calm skincare beds).
    """
    viral = trending_freshness(row.get("last_trending_at", 0)) * _position_score(
        int(row.get("trending_rank", CATALOGUE_RANK))
    )

    trials = float(row.get("trials") or 0)
    reward = float(row.get("reward_sum") or 0.0)
    performance = random.betavariate(
        max(0.05, 1.0 + reward), max(0.05, 1.0 + trials - reward)
    )

    novelty = 1.0 / (1.0 + float(row.get("used_count") or 0))
    fit = _topic_fit(row, topic, has_voiceover=has_voiceover)

    score = W_VIRAL * viral + W_PERFORMANCE * performance + W_NOVELTY * novelty + 0.16 * fit

    # Length fit. Instagram loops a short track under a longer Reel and the
    # seam is audible, so a track that cannot cover the Reel is penalised —
    # but not excluded, because the most viral sounds are often the shortest
    # and the renderer can trim the deck to fit instead.
    if duration_s > 0:
        track_s = float(row.get("duration_ms") or 0) / 1000.0
        if track_s and track_s < duration_s:
            shortfall = (duration_s - track_s) / duration_s
            score *= max(0.45, 1.0 - shortfall)

    return score


def pick_instagram_audio(
    account_id: int,
    *,
    topic: str = "general",
    min_duration_s: float = 0.0,
    prefer_instrumental: bool = False,
) -> AudioChoice | None:
    """Choose a cached Instagram track, weighted toward what is actually viral."""
    acct = q1("SELECT posts_per_day FROM accounts WHERE id=?", (account_id,))
    ppd = float(acct["posts_per_day"] if acct else 6.0)
    eff_cooldown = max(1, min(TRACK_COOLDOWN_DAYS, round(18.0 / max(1.0, ppd))))
    cutoff = now() - eff_cooldown * 86400

    # Tracks already assigned to posts that haven't gone out yet. Usage is only
    # recorded at publish, so without this every Reel rendered in one batch got
    # the same sound — the cooldown couldn't see work still in the queue.
    spoken_for = {
        str(r["audio_id"]) for r in q(
            """SELECT json_extract(audio_json, '$.audio_id') AS audio_id
                 FROM posts
                WHERE account_id = ? AND status != 'published'
                  AND json_extract(audio_json, '$.audio_id') IS NOT NULL""",
            (account_id,),
        ) if r["audio_id"]
    }

    mock_guard = " AND audio_id NOT LIKE 'mock_%'" if _live_mode() else ""
    rows = [dict(r) for r in q(
        f"""SELECT * FROM audio_tracks
            WHERE account_id = ?{mock_guard}
              AND (last_used_at = 0 OR last_used_at < ?)""",
        (account_id, cutoff),
    )]
    fresh = [r for r in rows if r["audio_id"] not in spoken_for]
    if fresh:
        rows = fresh
    if not rows:
        # Cooldown may have excluded everything in the four-Reel daily plan; keep trending ahead of dead catalogue.
        rows = [dict(r) for r in q(
            f"""SELECT * FROM audio_tracks
                WHERE account_id=?{mock_guard}
                ORDER BY (CASE WHEN last_trending_at > 0 THEN 0 ELSE 1 END),
                         last_trending_at DESC, trending_rank ASC, used_count ASC
                LIMIT 30""",
            (account_id,),
        )]
    if not rows:
        return None

    # Never bake someone else's speech underneath our own. An Instagram
    # "original sound" is the audio track of a real video, which is very often
    # a person talking, in whatever language they happened to be speaking.
    # Ducked to 6% under a voiceover it does not disappear — it becomes faint
    # unintelligible chatter behind the narration, and a viewer hears that as a
    # broken video rather than as background music.
    #
    # Weighting was not enough. prefer_instrumental only tilted the score, so
    # whenever every cached track was an original sound the best-scoring one
    # still won. Under a voiceover this has to be a refusal: with nothing
    # instrumental cached, return None and let `choose` fall back to the local
    # library, which is instrumental by construction.
    if prefer_instrumental:
        instrumental = [
            r for r in rows
            if str(r.get("audio_type") or "music") != "original_sound"
        ]
        if not instrumental:
            return None
        rows = instrumental

    best = max(
        rows,
        key=lambda r: score_track(
            r,
            duration_s=min_duration_s,
            topic=topic,
            has_voiceover=prefer_instrumental,
        ),
    )
    return AudioChoice(
        source="ig_audio",
        audio_id=best["audio_id"],
        title=best["title"],
        artist=best["artist"],
        audio_type=best.get("audio_type", "music"),
        is_viral=trending_freshness(best.get("last_trending_at", 0)) > 0.35,
        duration_s=round(float(best.get("duration_ms") or 0) / 1000.0, 1),
        audio_volume=100,
        video_volume=0,
        preview_url=str(best.get("download_url") or ""),
    )


def mark_track_used(account_id: int, audio_id: str) -> None:
    ex(
        """UPDATE audio_tracks SET used_count = used_count + 1, last_used_at = ?
            WHERE account_id=? AND audio_id=?""",
        (now(), account_id, audio_id),
    )


def record_track_reward(account_id: int, audio_id: str, reward: float) -> None:
    """Fold a post's reward back into the track, so audio that works gets used
    more. Audio is a genuine lever on reach and deserves its own memory."""
    ex(
        """UPDATE audio_tracks
              SET trials = trials + 1, reward_sum = reward_sum + ?
            WHERE account_id=? AND audio_id=?""",
        (reward, account_id, audio_id),
    )


# ── local & curated viral-style library ─────────────────────────────────────
def music_dir() -> pathlib.Path:
    d = settings().assets_path / "music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_music_dir() -> pathlib.Path:
    d = settings().media_path.parent / "music"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _library_dirs() -> list[pathlib.Path]:
    """Scan data/music and bundled assets unless a caller/test overrode music_dir()."""
    cur = music_dir()
    default_assets = settings().assets_path / "music"
    if cur != default_assets:
        return [cur]
    data_dir = settings().media_path.parent / "music"
    return [data_dir, cur] if data_dir.exists() else [cur]


def _manifest_path() -> pathlib.Path:
    return music_dir() / "library.json"


def load_local_library() -> list[dict[str, Any]]:
    """Read licensed music manifests across runtime data/music and assets/music.

    The manifest is the licence record. A track with no `licence` is refused —
    if you cannot say why you are allowed to use it, Cadence will not publish
    it for you.
    """
    usable: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for base in _library_dirs():
        path = base / "library.json"
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            log_event(f"music library.json unreadable: {exc}", level="warn", scope="audio")
            continue

        tracks = data.get("tracks") if isinstance(data, dict) else data
        if not isinstance(tracks, list):
            continue

        for t in tracks:
            if not isinstance(t, dict):
                continue
            filename = str(t.get("file") or "")
            if not filename or filename in seen_files:
                continue
            full = base / filename
            if not full.exists():
                continue
            if not t.get("licence") and not t.get("license"):
                log_event(
                    f"skipping {filename}: no licence recorded in library.json",
                    level="warn", scope="audio",
                )
                continue
            seen_files.add(filename)
            usable.append({**t, "path": str(full),
                           "licence": t.get("licence") or t.get("license")})
    return usable


_FREE_CURATED_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "file": "complicated_tension.mp3",
        "url": "https://assets.mixkit.co/music/281/281.mp3",
        "title": "Complicated",
        "artist": "Arulo",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["nutrition", "weight_loss", "energy"],
        "volume": 36,
    },
    {
        "file": "sleepy_cat_lofi.mp3",
        "url": "https://assets.mixkit.co/music/135/135.mp3",
        "title": "Sleepy Cat",
        "artist": "Alejandro Magana",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["skincare", "wellbeing", "nutrition"],
        "volume": 34,
    },
    {
        "file": "sweet_september_chill.mp3",
        "url": "https://assets.mixkit.co/music/282/282.mp3",
        "title": "Sweet September",
        "artist": "Arulo",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["nutrition", "wellbeing", "skincare"],
        "volume": 34,
    },
    {
        "file": "hip_hop_02_drive.mp3",
        "url": "https://assets.mixkit.co/music/738/738.mp3",
        "title": "Hip Hop 02",
        "artist": "Lily J",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["fitness", "weight_loss", "energy"],
        "volume": 35,
    },
    {
        "file": "curiosity_pulse.mp3",
        "url": "https://assets.mixkit.co/music/480/480.mp3",
        "title": "Curiosity",
        "artist": "Diego Nava",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["nutrition", "energy", "fitness"],
        "volume": 35,
    },
    {
        "file": "serene_view_ambient.mp3",
        "url": "https://assets.mixkit.co/music/443/443.mp3",
        "title": "Serene View",
        "artist": "Arulo",
        "licence": "Mixkit Stock Music Free License",
        "source": "https://mixkit.co/free-stock-music/",
        "attribution": "",
        "topics": ["skincare", "wellbeing", "energy"],
        "volume": 32,
    },
)


def sync_free_viral_tracks(target_dir: pathlib.Path | None = None) -> int:
    """Download curated Mixkit commercial-free instrumentals into data/music."""
    import httpx

    dst_dir = target_dir or data_music_dir()
    dst_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    downloaded = 0
    for item in _FREE_CURATED_CATALOG:
        dst = dst_dir / item["file"]
        if not dst.exists() or dst.stat().st_size < 10_000:
            r = httpx.get(item["url"], timeout=30, follow_redirects=True)
            r.raise_for_status()
            dst.write_bytes(r.content)
            downloaded += 1
        entries.append({k: v for k, v in item.items() if k != "url"})
    (dst_dir / "library.json").write_text(
        json.dumps({"tracks": entries}, indent=2), encoding="utf-8"
    )
    return downloaded


def preview_bed_path(
    choice: AudioChoice, *, topic: str = "general"
) -> tuple[str, str]:
    """Resolve an audible soundtrack file + display title for rendered Reel previews.

    Precedence:
      1. Explicit local licensed choice
      2. Transient preview downloaded from Meta Audio API `download_url`
      3. Best topic-matched track from `data/music` / `assets/music`
      4. Bundled stereo groove `ambient_warm.m4a`
    """
    if choice.source == "local" and choice.local_path and pathlib.Path(choice.local_path).exists():
        label = choice.title or pathlib.Path(choice.local_path).stem
        if choice.artist:
            label = f"{label} — {choice.artist}"
        return choice.local_path, label

    if choice.source == "ig_audio" and choice.preview_url.startswith("http"):
        cache_dir = settings().media_path / ".audio_preview"
        cache_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(choice.audio_id.encode()).hexdigest()[:16]
        cached = cache_dir / f"{digest}.m4a"
        if not (cached.exists() and cached.stat().st_size > 4096):
            try:
                import httpx

                resp = httpx.get(choice.preview_url, timeout=15, follow_redirects=True)
                if resp.status_code == 200 and len(resp.content) > 4096:
                    cached.write_bytes(resp.content)
            except Exception:
                pass
        if cached.exists() and cached.stat().st_size > 4096:
            label = choice.title or choice.audio_id
            if choice.artist:
                label = f"{label} — {choice.artist}"
            return str(cached), label

    local = pick_local_audio(topic=topic)
    if local and local.local_path and pathlib.Path(local.local_path).exists():
        label = local.title
        if local.artist:
            label = f"{label} — {local.artist}"
        return local.local_path, label

    fallback = settings().assets_path / "music" / "ambient_warm.m4a"
    return (str(fallback), "Warm Editorial Groove") if fallback.exists() else ("", "")


def pick_local_audio(topic: str = "general",
                     min_duration_s: float = 0.0) -> AudioChoice | None:
    library = load_local_library()
    if not library:
        return None

    tagged = [t for t in library
              if topic in [str(x).lower() for x in (t.get("topics") or [])]]
    pool = tagged or library
    track = random.choice(pool)

    return AudioChoice(
        source="local",
        local_path=track["path"],
        title=str(track.get("title") or pathlib.Path(track["path"]).stem),
        artist=str(track.get("artist") or ""),
        licence=str(track.get("licence") or ""),
        attribution=str(track.get("attribution") or ""),
        audio_volume=int(track.get("volume") or 70),
        video_volume=0,
    )


# ── the decision ────────────────────────────────────────────────────────────
def choose(
    account: dict[str, Any],
    *,
    topic: str = "general",
    duration_s: float = 0.0,
    adapter=None,
    has_voiceover: bool = False,
) -> AudioChoice:
    """Pick audio for one Reel, best available source first."""
    account_id = int(account["id"])

    if not int(account.get("use_trending_audio", 1) or 0):
        local = pick_local_audio(topic, duration_s)
        return _duck(local, has_voiceover) if local else AudioChoice()

    caps = {}
    try:
        from ..instagram import effective_capabilities

        caps = effective_capabilities(account)
    except Exception:
        pass

    if caps.get("trending_audio", False) and adapter is not None:
        try:
            refresh_trending(account, adapter)
        except Exception as exc:
            log_event(f"trending refresh skipped: {exc}", level="warn", scope="audio")
        choice = pick_instagram_audio(
            account_id,
            topic=topic,
            min_duration_s=duration_s,
            prefer_instrumental=has_voiceover,
        )
        if choice is None:
            for q_term in (*MOOD_QUERIES.get(topic, ())[:2], "afrobeat", "hip hop", "pop", "amapiano"):
                try:
                    search_viral_zone(account_id, adapter, query=q_term, audio_type="music", limit=8)
                except Exception:
                    continue
            choice = pick_instagram_audio(
                account_id,
                topic=topic,
                min_duration_s=duration_s,
                prefer_instrumental=has_voiceover,
            )
        if choice:
            return _duck(choice, has_voiceover)

    local = pick_local_audio(topic, duration_s)
    if local:
        return _duck(local, has_voiceover)

    return AudioChoice()


def _duck(choice: AudioChoice, has_voiceover: bool) -> AudioChoice:
    """Whisper-duck IG audio under AI speech (~6%) so Instagram boosts reach
    via the trending track while the spoken message stays crystal clear."""
    if has_voiceover:
        choice.audio_volume = min(choice.audio_volume, 6)
        choice.video_volume = 100
    return choice


def library_status(account_id: int) -> dict[str, Any]:
    mock_guard = " AND audio_id NOT LIKE 'mock_%'" if _live_mode() else ""
    cached = q1(
        f"SELECT COUNT(*) n, MAX(fetched_at) t FROM audio_tracks WHERE account_id=?{mock_guard}",
        (account_id,),
    )
    rows = q(
        f"SELECT last_trending_at, audio_type FROM audio_tracks WHERE account_id=?{mock_guard}",
        (account_id,),
    )
    live = [r for r in rows if trending_freshness(r["last_trending_at"]) > 0.35]
    local = load_local_library()
    return {
        "instagram_tracks": int(cached["n"]) if cached else 0,
        "trending_now": len(live),
        "original_sounds": sum(1 for r in rows if r["audio_type"] == "original_sound"),
        "last_refreshed": int(cached["t"] or 0) if cached else 0,
        "local_tracks": len(local),
        "local_titles": [t.get("title") or t["file"] for t in local[:12]],
        "music_dir": str(music_dir()),
    }


def viral_now(account_id: int, limit: int = 12) -> list[dict[str, Any]]:
    """Tracks still genuinely trending, best first."""
    mock_guard = " AND audio_id NOT LIKE 'mock_%'" if _live_mode() else ""
    rows = [dict(r) for r in q(
        f"SELECT * FROM audio_tracks WHERE account_id=?{mock_guard} AND last_trending_at > 0",
        (account_id,),
    )]
    for r in rows:
        r["freshness"] = round(trending_freshness(r["last_trending_at"]), 3)
        r["viral_score"] = round(r["freshness"] * _position_score(r["trending_rank"]), 4)
    rows = [r for r in rows if r["freshness"] > 0]
    rows.sort(key=lambda r: -r["viral_score"])
    return rows[:limit]


def search_viral_zone(
    account_id: int,
    adapter=None,
    *,
    query: str = "",
    audio_type: str = "",
    limit: int = 24,
) -> list[dict[str, Any]]:
    """Query Instagram's Viral Sound Zone (`ig_audio`) and merge fresh cached tracks."""
    q_clean = (query or "").strip()
    is_mock_adapter = getattr(adapter, "name", "") == "mock"
    if adapter is not None and callable(getattr(adapter, "search_audio", None)):
        types = [audio_type] if audio_type in ("music", "original_sound") else ["music", "original_sound"]
        ts = now()
        for atype in types:
            try:
                found = adapter.search_audio(q_clean, audio_type=atype, limit=limit)
            except Exception:
                continue
            for rank, t in enumerate(found):
                if not is_mock_adapter and str(t.audio_id).startswith("mock_"):
                    continue
                _upsert_track(
                    account_id,
                    t,
                    rank if not q_clean else CATALOGUE_RANK + rank,
                    ts,
                    trending=not q_clean,
                    tag=q_clean or "trending",
                )

    mock_guard = " AND audio_id NOT LIKE 'mock_%'" if _live_mode() else ""
    sql = f"SELECT * FROM audio_tracks WHERE account_id=?{mock_guard}"
    params: list[Any] = [account_id]
    if audio_type in ("music", "original_sound"):
        sql += " AND audio_type=?"
        params.append(audio_type)
    if q_clean:
        like = f"%{q_clean}%"
        sql += " AND (LOWER(title) LIKE LOWER(?) OR LOWER(artist) LIKE LOWER(?))"
        params.extend([like, like])
    rows = [dict(r) for r in q(sql, params)]
    for r in rows:
        r["freshness"] = round(trending_freshness(r.get("last_trending_at", 0)), 3)
        r["viral_score"] = round(r["freshness"] * _position_score(r.get("trending_rank", CATALOGUE_RANK)), 4)
    rows.sort(key=lambda r: (-r["viral_score"], r.get("trending_rank", CATALOGUE_RANK)))
    return rows[:limit]


def assign_post_audio(
    post_id: int, audio_id: str, *, mix_mode: str = "voice_bed"
) -> dict[str, Any]:
    """Pin an Instagram trending sound directly onto a queued Reel."""
    post = q1("SELECT id, account_id, format, audio_json FROM posts WHERE id=?", (post_id,))
    if not post:
        raise ValueError(f"post {post_id} not found")
    if post["format"] != "reel":
        raise ValueError("audio assignment applies only to Reels")
    row = q1(
        "SELECT * FROM audio_tracks WHERE account_id=? AND audio_id=?",
        (post["account_id"], audio_id),
    )
    if not row:
        raise ValueError(f"audio track {audio_id!r} not in account library")
    if _live_mode() and str(audio_id).startswith("mock_"):
        raise ValueError("simulated mock_* tracks cannot be assigned in live mode")

    if mix_mode == "viral_lead":
        aud_vol, vid_vol = 85, 50
    else:
        aud_vol, vid_vol = 22, 100

    existing = jload(post["audio_json"], {}) or {}
    choice = AudioChoice(
        source="ig_audio",
        audio_id=str(row["audio_id"]),
        title=str(row["title"] or ""),
        artist=str(row["artist"] or ""),
        audio_type=str(row["audio_type"] or "music"),
        is_viral=trending_freshness(row["last_trending_at"]) > 0.35,
        duration_s=round(float(row["duration_ms"] or 0) / 1000.0, 1),
        audio_volume=aud_vol,
        video_volume=vid_vol,
        baked_music=bool(existing.get("baked_music", False)),
        preview_url=str(row["download_url"] if "download_url" in row.keys() else ""),
        preview_title=str(existing.get("preview_title", "")),
    )
    ex("UPDATE posts SET audio_json=? WHERE id=?", (jdump(choice.to_json()), post_id))
    return choice.to_json()


def top_tracks(account_id: int, limit: int = 10) -> list[dict[str, Any]]:
    rows = q(
        """SELECT *, (CASE WHEN trials > 0 THEN reward_sum/trials ELSE 0 END) AS est
             FROM audio_tracks WHERE account_id=? AND trials > 0
            ORDER BY est DESC, trials DESC LIMIT ?""",
        (account_id, limit),
    )
    return [dict(r) for r in rows]
