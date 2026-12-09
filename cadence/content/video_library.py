"""Licensed free HD stock video clip library (Coverr API + local fast-seek cache).

Mirrors `scene_library.py`'s provenance discipline: every downloaded clip carries
its licence, source id, query, and AI-generation metadata in `clips.json` before
any composition mounts it. Normalized once via ffmpeg to compact portrait H.264
(`720x1280`, keyframe every 0.5s `-g 12`, `-an`) so HyperFrames Chromium frame
capture seeks instantaneously without stalls or OOM risk.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import time
from typing import Any

import httpx

from ..config import settings
from ..db import log_event

MANIFEST_NAME = "clips.json"
COVERR_LICENCE = "Coverr Free Licence"
COVERR_SEARCH = "https://api.coverr.co/videos"
MIXKIT_LICENCE = "Mixkit License (free, no attribution required)"
MIXKIT_SEARCH = "https://mixkit.co/free-stock-video/"

# Universal-appeal real-life B-roll queries (both genders, short Coverr-friendly terms first + fallbacks)
TOPIC_VIDEO_QUERIES: dict[str, tuple[str, ...]] = {
    "nutrition": (
        "healthy breakfast",
        "cooking vegetables",
        "green smoothie",
        "salad kitchen",
    ),
    "fitness": (
        "yoga mat",
        "pilates studio",
        "stretching park",
        "gym workout",
    ),
    "energy": (
        "morning coffee",
        "working laptop",
        "tea morning",
        "sunlight bedroom",
    ),
    "skincare": (
        "washing face",
        "skincare routine",
        "drinking water",
        "morning sunlight",
    ),
    "weight_loss": (
        "morning walk",
        "healthy meal",
        "drinking water",
        "stretching home",
    ),
    "wellbeing": (
        "journaling coffee",
        "reading evening",
        "tea window",
        "nature walk",
    ),
    "general": (
        "morning coffee",
        "healthy food",
        "park walking",
        "calm home",
    ),
}


def clips_dir() -> pathlib.Path:
    p = settings().media_path / "clips"
    p.mkdir(parents=True, exist_ok=True)
    return p


def bundled_clips_dir() -> pathlib.Path:
    return settings().assets_path / "clips"


def manifest_path() -> pathlib.Path:
    return clips_dir() / MANIFEST_NAME


def resolve_clip_path(filename: str) -> pathlib.Path | None:
    name = pathlib.Path(str(filename or "")).name
    if not name:
        return None
    for base in (clips_dir(), bundled_clips_dir()):
        cand = base / name
        if cand.exists() and cand.stat().st_size > 4096:
            return cand
    return None


def _read_manifest() -> dict[str, Any]:
    p = manifest_path()
    if not p.exists():
        return {"clips": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        log_event(f"clips.json unreadable, ignoring fetched clip index: {exc}",
                  level="warn", scope="videos")
        return {"clips": []}
    if not isinstance(data, dict) or not isinstance(data.get("clips"), list):
        return {"clips": []}
    return data


def _write_manifest(data: dict[str, Any]) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_library() -> list[dict[str, Any]]:
    """Return all cached video clips that carry valid licence metadata and exist on disk."""
    out: list[dict[str, Any]] = []
    for row in _read_manifest().get("clips", []):
        if not isinstance(row, dict):
            continue
        name = str(row.get("file") or "").strip()
        licence = str(row.get("licence") or "").strip()
        if not name or not licence:
            continue
        if resolve_clip_path(name) is None:
            continue
        out.append(row)
    return out


def topic_clips(topic: str) -> list[dict[str, Any]]:
    want = str(topic or "general").strip().lower()
    rows = [
        r for r in load_library()
        if str(r.get("topic") or "").strip().lower() == want
    ]
    rows.sort(key=lambda r: (bool(r.get("is_ai_generated")), str(r.get("file") or "")))
    return rows


def pool_sizes() -> dict[str, int]:
    sizes: dict[str, int] = {}
    for row in load_library():
        key = str(row.get("topic") or "general").strip().lower()
        sizes[key] = sizes.get(key, 0) + 1
    return sizes


def _safe_name(topic: str, source: str, source_id: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "", str(topic or "general").lower()) or "general"
    sid = re.sub(r"[^A-Za-z0-9_-]+", "", str(source_id))[:48] or str(int(time.time()))
    return f"{stem}_{source}_{sid}.mp4"


def _ffmpeg_bin() -> str:
    cfg_bin = str(getattr(settings(), "ffmpeg_bin", "ffmpeg") or "ffmpeg").strip()
    found = shutil.which(cfg_bin) or cfg_bin
    return found


def _normalize_vertical_clip(raw_path: pathlib.Path, out_path: pathlib.Path, *, max_s: float = 4.8) -> bool:
    """Crop & re-encode downloaded stock footage to compact fast-seek 720x1280 portrait H.264."""
    ff = _ffmpeg_bin()
    if not shutil.which(ff) and not pathlib.Path(ff).exists():
        shutil.copy2(raw_path, out_path)
        return out_path.exists() and out_path.stat().st_size > 4096

    tmp_out = out_path.with_suffix(".tmp.mp4")
    threads = max(1, int(getattr(settings(), "ffmpeg_threads", 1) or 1))
    cmd = [
        ff, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(raw_path),
        "-t", f"{max_s:.2f}",
        "-vf", "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,fps=24",
        "-c:v", "libx264",
        "-g", "12", "-keyint_min", "12",
        "-pix_fmt", "yuv420p",
        "-crf", "24", "-preset", "veryfast",
        "-threads", str(threads),
        "-movflags", "+faststart",
        "-an",
        str(tmp_out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if proc.returncode == 0 and tmp_out.exists() and tmp_out.stat().st_size > 8192:
            tmp_out.replace(out_path)
            return True
    except Exception:
        pass
    tmp_out.unlink(missing_ok=True)
    return False


def _clip_luma(video_path: pathlib.Path) -> float:
    """Measure average frame luminance (0-255) so pitch-dark footage is never used on Frame 0."""
    ff = _ffmpeg_bin()
    if not shutil.which(ff) and not pathlib.Path(ff).exists():
        return 80.0
    tmp_img = video_path.with_suffix(".luma.jpg")
    try:
        proc = subprocess.run(
            [ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", "0.8", "-i", str(video_path), "-frames:v", "1", str(tmp_img)],
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode == 0 and tmp_img.exists():
            from PIL import Image, ImageStat
            with Image.open(tmp_img) as im:
                return round(float(ImageStat.Stat(im.convert("L")).mean[0]), 1)
    except Exception:
        pass
    finally:
        tmp_img.unlink(missing_ok=True)
    return 80.0


def _pick_coverr_url(hit: dict[str, Any]) -> str:
    urls = hit.get("urls") or {}
    for key in ("mp4", "mp4_preview", "mp4_download"):
        val = str(urls.get(key) or "").strip()
        if val:
            return val
    return ""


_OFF_TOPIC_TITLE = re.compile(
    r"(?i)\b(horse|horses|dog|dogs|cat|cats|puppy|kitten|jeep|car|cars|traffic|"
    r"highway|sea|ocean|beach|boat|ship|wedding|bride|casino|cigarette|smoke|beer|wine)\b"
)
_HARD_BLOCK_TITLE = re.compile(
    r"(?i)\b(wedding|bride|casino|cigarette|beer|wine|vodka|whiskey|gambling)\b"
)
_JSON_LD_RE = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.DOTALL | re.IGNORECASE,
)
_MIXKIT_LINK_RE = re.compile(
    r'href=["\'](?:https?://mixkit\.co)?(/free-stock-video/([a-z0-9-]+-(\d+))/)["\']',
    re.IGNORECASE,
)
_MIXKIT_CDN_MP4_RE = re.compile(
    r'https://assets\.mixkit\.co/videos/[^\s"\'<>]+?\.mp4',
    re.IGNORECASE,
)


def _content_url_from_json_ld(html: str) -> str:
    """Extract schema.org ``VideoObject.contentUrl`` from raw HTML without BS4."""
    for block in _JSON_LD_RE.findall(html or ""):
        try:
            payload = json.loads(block)
        except ValueError:
            continue
        pending: list[Any] = payload if isinstance(payload, list) else [payload]
        while pending:
            node = pending.pop(0)
            if isinstance(node, list):
                pending.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            if graph:
                pending.append(graph)
            ntypes = node.get("@type", "")
            if "VideoObject" not in (ntypes if isinstance(ntypes, list) else [ntypes]):
                continue
            url = node.get("contentUrl", "")
            if isinstance(url, list):
                url = next((u for u in url if isinstance(u, str) and u.strip()), "")
            if isinstance(url, str) and url.strip():
                return url.strip()
    return ""


def _extract_mixkit_items(html: str, limit: int = 8) -> list[tuple[str, str, str]]:
    """Return distinct `(source_id, title, detail_url)` tuples parsed from Mixkit HTML."""
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for rel_path, slug_with_id, num_id in _MIXKIT_LINK_RE.findall(html or ""):
        sid = f"mixkit_{num_id}"
        if sid in seen:
            continue
        seen.add(sid)
        title = slug_with_id.rsplit("-", 1)[0].replace("-", " ").strip()
        out.append((sid, title, f"https://mixkit.co{rel_path}"))
        if len(out) >= limit:
            break
    return out


def _cache_video_clip(
    client: Any,
    *,
    topic: str,
    source: str,
    licence: str,
    source_id: str,
    download_url: str,
    source_url: str,
    title: str,
    query: str,
    duration: float = 4.5,
    is_ai_generated: bool = False,
    data: dict[str, Any],
    have: set[str],
    headers: dict[str, str] | None = None,
) -> str | None:
    """Download, fast-seek normalize (`720x1280`, `-g 12`), check luma, and record metadata."""
    cdir = clips_dir()
    name = _safe_name(topic, source, source_id)
    dest = cdir / name
    raw_tmp = cdir / f".raw_{source}_{re.sub(r'[^A-Za-z0-9_-]+', '', source_id)[:24]}.mp4"
    try:
        with client.stream("GET", download_url, timeout=45.0, headers=headers or {}) as resp:
            resp.raise_for_status()
            with raw_tmp.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    fh.write(chunk)
        if not _normalize_vertical_clip(raw_tmp, dest):
            return None
        clip_lum = _clip_luma(dest)
        if clip_lum < 36.0:
            dest.unlink(missing_ok=True)
            return None
    except Exception as exc:
        log_event(f"{source} clip download failed ({source_id}): {exc}",
                  level="warn", scope="videos")
        return None
    finally:
        raw_tmp.unlink(missing_ok=True)

    have.add(source_id)
    try:
        dur_val = min(4.8, max(2.0, float(duration or 4.5)))
    except (TypeError, ValueError):
        dur_val = 4.5
    data["clips"].append({
        "file": name,
        "topic": topic,
        "licence": licence,
        "source": source,
        "source_id": source_id,
        "source_url": str(source_url or download_url),
        "title": str(title or query)[:140],
        "duration": round(dur_val, 2),
        "luma": clip_lum,
        "is_ai_generated": bool(is_ai_generated),
        "query": query,
        "fetched_at": int(time.time()),
    })
    _write_manifest(data)
    return name


def fetch_mixkit_topic(
    topic: str,
    *,
    count: int = 3,
    queries: tuple[str, ...] | list[str] | None = None,
    allow_scenic: bool = False,
    client: Any | None = None,
) -> dict[str, Any]:
    """Pull up to *count* keyless free HD stock videos from Mixkit (`mixkit.co`)."""
    data = _read_manifest()
    have = {str(r.get("source_id")) for r in data["clips"] if isinstance(r, dict)}
    eff_topic = str(topic or "general").strip().lower()
    qs = tuple(queries) if queries else TOPIC_VIDEO_QUERIES.get(eff_topic, TOPIC_VIDEO_QUERIES["general"])
    hdrs = {"User-Agent": "Mozilla/5.0 (compatible; CadenceStudio/1.0)"}

    added: list[str] = []
    owns_client = client is None
    c = client or httpx.Client(timeout=35.0, follow_redirects=True)
    try:
        for query in qs:
            if len(added) >= count:
                break
            slug = re.sub(r"[^a-z0-9]+", "-", str(query).lower()).strip("-")
            if not slug:
                continue
            try:
                r = c.get(f"{MIXKIT_SEARCH}{slug}/", headers=hdrs, timeout=8.0)
                if r.status_code in (403, 429):
                    log_event(f"mixkit rate-limited ({r.status_code}), skipping remaining queries", level="warn", scope="videos")
                    break
                if r.status_code == 404:
                    continue
                r.raise_for_status()
            except Exception as exc:
                log_event(f"mixkit search failed ({slug}): {exc}", level="warn", scope="videos")
                continue

            html_txt = r.text or ""
            items = _extract_mixkit_items(html_txt, limit=max(4, count + 2))
            direct_mp4s = _MIXKIT_CDN_MP4_RE.findall(html_txt)
            for idx, (sid, title, detail_url) in enumerate(items):
                if len(added) >= count:
                    break
                if sid in have:
                    continue
                blocker = _HARD_BLOCK_TITLE if allow_scenic else _OFF_TOPIC_TITLE
                if blocker.search(f"{title} {detail_url}"):
                    continue
                mp4_url = direct_mp4s[idx] if idx < len(direct_mp4s) else ""
                if not mp4_url:
                    try:
                        dr = c.get(detail_url, headers=hdrs, timeout=8.0)
                        if dr.is_success:
                            mp4_url = _content_url_from_json_ld(dr.text or "")
                    except Exception:
                        mp4_url = ""
                if not mp4_url:
                    continue
                saved = _cache_video_clip(
                    c, topic=eff_topic, source="mixkit", licence=MIXKIT_LICENCE,
                    source_id=sid, download_url=mp4_url, source_url=detail_url,
                    title=title, query=str(query), duration=4.5, is_ai_generated=False,
                    data=data, have=have, headers=hdrs,
                )
                if saved:
                    added.append(saved)
    finally:
        if owns_client:
            c.close()

    if added:
        log_event(f"video library: cached {len(added)} Mixkit clip(s) for {eff_topic}",
                  scope="videos")
    return {"topic": eff_topic, "added": len(added), "files": added}


def fetch_topic(
    topic: str,
    *,
    count: int = 6,
    api_key: str = "",
    queries: tuple[str, ...] | list[str] | None = None,
    allow_scenic: bool = False,
    client: Any | None = None,
) -> dict[str, Any]:
    """Pull up to *count* free HD Coverr video clips for *topic* and cache normalized MP4s."""
    key = (api_key or getattr(settings(), "coverr_api_key", "") or "").strip()
    if not key:
        raise RuntimeError("COVERR_API_KEY is not set.")

    data = _read_manifest()
    have = {str(r.get("source_id")) for r in data["clips"] if isinstance(r, dict)}
    eff_topic = str(topic or "general").strip().lower()
    qs = tuple(queries) if queries else TOPIC_VIDEO_QUERIES.get(eff_topic, TOPIC_VIDEO_QUERIES["general"])

    added: list[str] = []
    owns_client = client is None
    c = client or httpx.Client(timeout=45.0, follow_redirects=True)
    try:
        for query in qs:
            if len(added) >= count:
                break
            hits: list[dict[str, Any]] = []
            for _try in range(2):
                try:
                    r = c.get(
                        COVERR_SEARCH,
                        headers={"Authorization": f"Bearer {key}"},
                        params={"query": query, "page_size": 10, "urls": "true"},
                    )
                    r.raise_for_status()
                    hits = list(r.json().get("hits") or [])
                    break
                except httpx.RequestError as exc:
                    if _try == 0:
                        time.sleep(0.5)
                        continue
                    raise exc
            # Prefer real camera footage first (`is_ai_generated == False`) and vertical when available
            hits.sort(
                key=lambda h: (
                    bool(h.get("is_ai_generated")),
                    not bool(h.get("is_vertical")),
                    -int(h.get("downloads") or 0),
                )
            )
            blocker = _HARD_BLOCK_TITLE if allow_scenic else _OFF_TOPIC_TITLE
            for hit in hits:
                if len(added) >= count:
                    break
                if bool(hit.get("is_premium")):
                    continue
                hit_title = str(hit.get("title") or "")
                hit_url = str(hit.get("url") or "")
                if blocker.search(f"{hit_title} {hit_url}"):
                    continue
                sid = str(hit.get("id") or hit.get("objectID") or hit.get("playback_id") or "")
                if not sid or sid in have:
                    continue
                mp4_url = _pick_coverr_url(hit)
                if not mp4_url:
                    continue
                saved = _cache_video_clip(
                    c, topic=eff_topic, source="coverr", licence=COVERR_LICENCE,
                    source_id=sid, download_url=mp4_url, source_url=str(hit.get("url") or mp4_url),
                    title=str(hit.get("title") or query), query=str(query),
                    duration=float(hit.get("duration") or 4.5),
                    is_ai_generated=bool(hit.get("is_ai_generated")),
                    data=data, have=have,
                )
                if saved:
                    added.append(saved)
    finally:
        if owns_client:
            c.close()

    if added:
        log_event(f"video library: cached {len(added)} Coverr clip(s) for {eff_topic}",
                  scope="videos")
    return {"topic": eff_topic, "added": len(added), "files": added}


def _rot_idx(seed: str, size: int) -> int:
    if size <= 1:
        return 0
    m = re.fullmatch(r"(?:reel|story[-_]?)?(\d+)(?:-[a-z0-9_]+)?", str(seed or "").strip(), re.I)
    if m:
        return int(m.group(1)) % size
    return int.from_bytes(hashlib.sha256(str(seed).encode("utf-8")).digest()[:4], "big") % size


def _clip_query_match(row: dict[str, Any], queries: list[str]) -> int:
    if not queries:
        return 0
    meta = f"{row.get('title') or ''} {row.get('query') or ''}".lower()
    words = {w for q_str in queries for w in re.findall(r"[a-z]{4,}", q_str.lower())}
    return sum(1 for w in words if w in meta)


def _is_bright_clip(row: dict[str, Any]) -> bool:
    try:
        return float(row.get("luma") if row.get("luma") is not None else 80.0) >= 50.0
    except (TypeError, ValueError):
        return True


def clips_for_story(
    topic: str,
    *,
    count: int = 4,
    seed_key: str = "",
    queries: list[str] | tuple[str, ...] | None = None,
    auto_fetch: bool = True,
) -> list[dict[str, Any]]:
    """Select *count* distinct real HD motion clips for a Reel, auto-warming cache on demand."""
    eff_topic = str(topic or "general").strip().lower()
    pool = topic_clips(eff_topic)

    custom_qs = [str(q).strip() for q in (queries or ()) if str(q).strip()]
    key = str(getattr(settings(), "coverr_api_key", "") or "").strip()
    is_offline = (
        str(getattr(settings(), "llm_provider", "") or "").strip().lower() == "offline"
        or str(getattr(settings(), "hyperframes_mode", "") or "").strip().lower() == "off"
    )

    if auto_fetch and not is_offline:
        if len(pool) < count:
            need = max(count - len(pool), 2)
            if key:
                try:
                    fetch_topic(
                        eff_topic,
                        count=min(need, 4),
                        api_key=key,
                        queries=(tuple(custom_qs[:4]) if custom_qs else None),
                        allow_scenic=bool(custom_qs),
                    )
                    pool = topic_clips(eff_topic)
                except Exception as exc:
                    log_event(f"coverr auto-fetch skipped for {eff_topic}: {exc}",
                              level="warn", scope="videos")
            if len(pool) < count:
                try:
                    fetch_mixkit_topic(
                        eff_topic,
                        count=min(max(count - len(pool), 2), 4),
                        queries=(tuple(custom_qs[:4]) if custom_qs else None),
                        allow_scenic=bool(custom_qs),
                    )
                    pool = topic_clips(eff_topic)
                except Exception as exc:
                    log_event(f"mixkit auto-fetch skipped for {eff_topic}: {exc}",
                              level="warn", scope="videos")
        elif custom_qs:
            # Ensure the imaginative Beat-0 opener query has a real video clip; try Coverr then keyless Mixkit.
            all_cached = load_library()
            best_open = max((_clip_query_match(r, [custom_qs[0]]) for r in all_cached), default=0)
            if best_open == 0:
                if key:
                    try:
                        fetch_topic(eff_topic, count=1, api_key=key, queries=(custom_qs[0],), allow_scenic=True)
                    except Exception:
                        pass
                pool = topic_clips(eff_topic)
                best_open = max((_clip_query_match(r, [custom_qs[0]]) for r in load_library()), default=0)
                if best_open == 0:
                    try:
                        fetch_mixkit_topic(eff_topic, count=1, queries=(custom_qs[0],), allow_scenic=True)
                        pool = topic_clips(eff_topic)
                    except Exception:
                        pass

    if len(pool) < count:
        seen_files = {str(r["file"]) for r in pool}
        for alt in ("nutrition", "energy", "fitness", "wellbeing", "general"):
            if alt == eff_topic:
                continue
            for row in topic_clips(alt):
                if row["file"] not in seen_files:
                    pool.append(row)
                    seen_files.add(str(row["file"]))
                if len(pool) >= count:
                    break
            if len(pool) >= count:
                break

    if not pool:
        return []

    rot = _rot_idx(seed_key or eff_topic, len(pool))
    rotated = [pool[(rot + i) % len(pool)] for i in range(len(pool))]
    rotated.sort(
        key=lambda r: (
            1 if _is_bright_clip(r) else 0,
            _clip_query_match(r, custom_qs) if custom_qs else 0,
        ),
        reverse=True,
    )
    return rotated[:count]
