"""Bridge to the game studio in prototypes/pick_one.

The studio makes finished Reels; Cadence publishes them and measures the result.
`sync()` moves both ways: finished weeks in, Instagram results back out for the
studio's brain to learn from. A studio post is marked archetype='studio', and the
pipeline never rewrites or re-renders one.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import random
import shutil
import subprocess
import sys
from typing import Any

from . import flags
from .config import settings
from .db import ex, jdump, jload, log_event, now, q, q1

ROOT = pathlib.Path(__file__).resolve().parent.parent
STUDIO = ROOT / "prototypes" / "pick_one"
OUTPUT = ROOT / settings().studio_dir      # an absolute setting replaces ROOT
MARK = "studio"
LATE_S = 12 * 3600          # a Reel missed by more than this is dropped, not posted days late in a burst
SONG_VOLUME, GAME_VOLUME = 85, 60        # out of 100; the knocks and blasts stay audible under the song
SETTLE_S = 20 * 3600        # results are read once a Reel has been up this long


def is_studio(post: Any) -> bool:
    return str(post["archetype"] or "") == MARK


def studio_id(account: Any) -> str:
    """Which studio account this Cadence account is ('' for an ordinary one). Survives a change of handle."""
    return str(jload(account["brand_json"], {}).get(MARK) or "") if account else ""


def is_studio_account(account_id: int) -> bool:
    """Game accounts get no written posts, book messages or automatic comment replies."""
    return bool(studio_id(q1("SELECT brand_json FROM accounts WHERE id=?", (account_id,))))


def hands_off(account: Any) -> bool:
    """Reels go out without approval: the dashboard's system switch, or a per-account one."""
    return bool(account["autopilot"]) or flags.autopilot()


def studio_accounts() -> list[dict[str, Any]]:
    path = STUDIO / "accounts.json"
    if not path.exists():
        return []
    return [e for e in json.loads(path.read_text(encoding="utf-8"))["accounts"] if e.get("enabled")]


def ensure_account(entry: dict[str, Any]) -> dict[str, Any]:
    """The Cadence account for a studio entry. If missing, it is added as a draft at one post a day.

    Until Instagram is connected its handle is a stand-in; connecting replaces it with the real one.
    It stays a draft until then, so a preview run cannot use up Reels and it never blocks "Go live".
    """
    row = next((r for r in q("SELECT * FROM accounts") if studio_id(r) == entry["id"]), None)
    if row is None:
        handle = (str(entry.get("handle") or "").strip("@ ") or entry["id"]).lower()
        if q1("SELECT 1 FROM accounts WHERE lower(handle)=?", (handle,)) is None:
            ex("INSERT INTO accounts(handle,display_name,adapter,brand_json,status,created_at) VALUES(?,?,'graph',?,'draft',?)",
               (handle, entry["name"], jdump({"name": entry["name"], "handle": handle}), now()))
            log_event(f"added studio account @{handle}, waiting for Instagram to be connected", scope="studio")
        row = q1("SELECT * FROM accounts WHERE lower(handle)=?", (handle,))
        brand = {**jload(row["brand_json"], {}), MARK: entry["id"]}
        ex("UPDATE accounts SET brand_json=?, timezone='UTC', posts_per_day=1.0, facebook_crosspost=0 WHERE id=?", (jdump(brand), row["id"]))
        row = q1("SELECT * FROM accounts WHERE id=?", (row["id"],))
    return dict(row)


def drop_late(account_id: int) -> int:
    """Retire Reels that missed their day, so a pause is never followed by a burst of old ones."""
    late = q("""SELECT id FROM posts WHERE account_id=? AND archetype=? AND scheduled_at<?
                AND status IN ('planned','ready','awaiting_approval','approved')""", (account_id, MARK, now() - LATE_S))
    for row in late:
        ex("UPDATE posts SET status='skipped', error='Missed its day, so it was left out.' WHERE id=?", (row["id"],))
    if late:
        log_event(f"left out {len(late)} studio Reel(s) that missed their day", scope="studio", account_id=account_id)
    return len(late)


def import_queue(entry: dict[str, Any], output: pathlib.Path = OUTPUT) -> int:
    """Queue every finished Reel that is not in Cadence yet."""
    account = ensure_account(entry)
    account_id, added = int(account["id"]), 0
    media_dir = settings().media_path
    media_dir.mkdir(parents=True, exist_ok=True)
    for queue in sorted((output / entry["id"]).glob("week_*/queue.json")):
        for item in json.loads(queue.read_text(encoding="utf-8")):
            fingerprint = f"{MARK}:{item['id']}"
            if q1("SELECT 1 FROM posts WHERE account_id=? AND story_fp=?", (account_id, fingerprint)):
                continue
            when = int(dt.datetime.fromisoformat(item["publish_at"].replace("Z", "+00:00")).timestamp())
            if when < now() - LATE_S:
                continue
            source = queue.parent / item["video"]
            if not source.exists():
                log_event(f"studio video missing: {source.name}", level="warn", scope="studio", account_id=account_id)
                continue
            video = media_dir / f"studio_{item['id']}.mp4"
            shutil.copy2(source, video)
            shutil.copy2(queue.parent / item["cover"], video.with_suffix(".cover.jpg"))
            if item.get("song_video") and (queue.parent / item["song_video"]).exists():
                shutil.copy2(queue.parent / item["song_video"], video.with_suffix(".song.mp4"))
            ex(
                """INSERT INTO posts(account_id,format,topic,hook_style,title,caption,media_json,status,scheduled_at,
                       created_at,story_fp,archetype,audio_json) VALUES(?,'reel','game','game',?,?,?,?,?,?,?,?,?)""",
                (account_id, f"{entry['name']} {item['id']}", item["caption"], jdump([str(video)]),
                 "approved" if hands_off(account) else "awaiting_approval", when, now(), fingerprint, MARK,
                 jdump({"song": item.get("song", "hits"), "seconds": item["seconds"]})),
            )
            added += 1
    drop_late(account_id)
    if hands_off(account):       # Reels queued before the switch was turned on
        ex("""UPDATE posts SET status='approved' WHERE account_id=? AND archetype=? AND status='awaiting_approval'
              AND COALESCE(review_note,'')=''""", (account_id, MARK))
    return added


def choose_song(post: Any, account: dict[str, Any], adapter: Any) -> dict[str, Any] | None:
    """The trending song for a Reel, picked at the moment it is published so it is never last week's hit.

    Only Instagram's own trending list counts, and only music: an "original sound" is often somebody
    talking. The brain says which end of the list to use: "hits" takes the biggest songs, "rising" the
    newest arrivals. Within that, songs that did well on this account before are preferred, and a song
    used by either game account in the last week is left alone.
    """
    video = pathlib.Path(jload(post["media_json"], [""])[0]).with_suffix(".song.mp4")
    if not int(account.get("use_trending_audio", 1) or 0) or not video.exists():
        return None
    from .content import audio
    from .instagram import effective_capabilities
    if not effective_capabilities(account).get("trending_audio"):
        return None
    try:
        audio.refresh_trending(account, adapter)
    except Exception as exc:
        log_event(f"trending songs could not be refreshed: {exc}", level="warn", scope="studio", account_id=account["id"])
    players = [int(a["id"]) for a in q("SELECT id,brand_json FROM accounts") if studio_id(a)]
    recent = {r["song"] for r in q(
        f"""SELECT json_extract(audio_json,'$.audio_id') song FROM posts WHERE status='published' AND published_at>?
            AND account_id IN ({",".join("?" * len(players))})""", (now() - 7 * 86400, *players))}
    seconds = float(jload(post["audio_json"], {}).get("seconds") or 15)
    songs = [dict(r) for r in q(
        "SELECT * FROM audio_tracks WHERE account_id=? AND audio_type='music' AND last_trending_at>? AND trending_rank<?",
        (account["id"], now() - 2 * 86400, audio.CATALOGUE_RANK))]
    songs = [s for s in songs if s["audio_id"] not in recent and not (s["duration_ms"] and s["duration_ms"] < seconds * 1000)
             and (flags.dry_run() or not str(s["audio_id"]).startswith("mock_"))]
    if not songs:
        return None
    rising = jload(post["audio_json"], {}).get("song") == "rising"
    songs.sort(key=lambda s: (-int(s["discovered_at"] or 0), s["trending_rank"]) if rising else (s["trending_rank"],))
    best = max(enumerate(songs[:10]), key=lambda n_s: _song_belief(n_s[1]) - .03 * n_s[0])[1]
    return {**jload(post["audio_json"], {}), "source": "ig_audio", "audio_id": best["audio_id"], "title": best["title"], "artist": best["artist"],
            "is_viral": True, "audio_volume": SONG_VOLUME, "video_volume": GAME_VOLUME, "file": str(video)}


def _song_belief(song: dict[str, Any]) -> float:
    """How well a song is likely to do: unsure for a new one, firmer the more often it has been used here."""
    good, tries = float(song["reward_sum"] or 0), float(song["trials"] or 0)
    return random.betavariate(max(.05, 2 + good), max(.05, 2 + tries - good))


def learn_songs(account_id: int) -> int:
    """Credit each settled Reel's result to the song it used. Cadence's own learner skips game Reels."""
    from .content import audio, strategy
    learned = 0
    for p in q("""SELECT id,audio_json FROM posts WHERE account_id=? AND archetype=? AND status='published' AND published_at<?
                  AND ig_media_id NOT LIKE 'mock%' AND json_extract(audio_json,'$.audio_id') IS NOT NULL
                  AND json_extract(audio_json,'$.credited') IS NULL""", (account_id, MARK, now() - SETTLE_S)):
        reward = strategy.reward_for_post(int(p["id"]))
        if reward is not None:
            song = jload(p["audio_json"], {})
            audio.record_track_reward(account_id, song["audio_id"], reward)
            ex("UPDATE posts SET audio_json=? WHERE id=?", (jdump({**song, "credited": True}), p["id"]))
            learned += 1
    return learned


def restore(post: Any) -> bool:
    """A studio Reel cannot be re-rendered here. Put its finished file back in line, or fail it plainly."""
    video = settings().media_path / f"studio_{str(post['story_fp']).split(':', 1)[1]}.mp4"
    if video.exists():
        account = q1("SELECT autopilot FROM accounts WHERE id=?", (post["account_id"],))
        ex("UPDATE posts SET media_json=?, status=?, render_started_at=0 WHERE id=?",
           (jdump([str(video)]), "approved" if account and hands_off(account) else "awaiting_approval", post["id"]))
        return True
    ex("UPDATE posts SET status='failed', error='The finished studio video is missing.', render_started_at=0 WHERE id=?", (post["id"],))
    log_event(f"studio video missing for post {post['id']}", level="error", scope="studio", post_id=int(post["id"]))
    return False


def export_results(entry: dict[str, Any], output: pathlib.Path = OUTPUT) -> int:
    """Write measured results where the studio's brain looks for them."""
    account = ensure_account(entry)
    lengths = {}
    for queue in (output / entry["id"]).glob("week_*/queue.json"):
        lengths.update({i["id"]: i["seconds"] for i in json.loads(queue.read_text(encoding="utf-8"))})
    rows = []
    for p in q("SELECT id,story_fp,published_at,audio_json FROM posts WHERE account_id=? AND archetype=? AND status='published' AND ig_media_id NOT LIKE 'mock%'",
               (int(account["id"]), MARK)):
        m = q1("SELECT * FROM metrics WHERE post_id=? AND captured_at>=? ORDER BY captured_at LIMIT 1",
               (p["id"], int(p["published_at"]) + SETTLE_S))
        name = str(p["story_fp"]).split(":", 1)[1]
        if m is None or name not in lengths:
            continue
        rows.append(dict(id=name, reach=int(m["reach"] or 0), sends=int(m["shares"] or 0), saves=int(m["saves"] or 0),
                         likes=int(m["likes"] or 0), follows=int(m["follows"] or 0), avg_watch_s=float(m["watch_s"] or 0),
                         duration_s=lengths[name], song=str(jload(p["audio_json"], {}).get("title") or ""), age_h=(int(m["captured_at"]) - int(p["published_at"])) / 3600))
    learn_songs(int(account["id"]))
    home = output / entry["id"]
    home.mkdir(parents=True, exist_ok=True)
    (home / "results.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return len(rows)


def sync(output: pathlib.Path = OUTPUT) -> dict[str, Any]:
    """Both directions, for every studio account."""
    report = {"accounts": 0, "queued": 0, "results": 0}
    for entry in studio_accounts():
        try:
            report["queued"] += import_queue(entry, output)
            report["results"] += export_results(entry, output)
            report["accounts"] += 1
        except Exception as exc:        # one account's fault must not stop the other
            log_event(f"studio sync failed for {entry['id']}: {exc}", level="error", scope="studio")
    return report


def job_studio() -> dict[str, Any]:
    """Results out, new Reels made, new Reels in. Off unless CADENCE_STUDIO=true."""
    if not settings().studio or not studio_accounts():
        return {}
    sync()
    done = subprocess.run([sys.executable, str(STUDIO / "autopilot.py"), "--minutes", "90"], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8", "CADENCE_STUDIO_DIR": str(OUTPUT)}, timeout=2 * 3600)
    if done.returncode:
        log_event(f"studio autopilot reported a problem: {(done.stdout + done.stderr)[-400:]}", level="error", scope="studio")
    return sync()
