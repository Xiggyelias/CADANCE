"""The scene photograph library: what Cadence may show, and why it may show it.

`cadence/assets/music/README.md` states the rule for audio plainly — *no
licence, no use* — and `audio.load_local_library` enforces it. The scene
photographs never had that discipline. There are 27 of them, hard-coded into
`anim_worlds._TOPIC_POOL`, and no record anywhere of where a single one came
from. Nobody can now say whether they are licensed stock or generated images,
which is also why `is_ai_generated` is declared unconditionally on every Reel.

Everything fetched from here on carries its provenance in `scenes.json` or does
not get used. The built-in 27 keep working — removing them mid-flight would
empty the pools — but they are deliberately *not* in the manifest, so the
difference between "we know" and "we assume" stays visible.

The second reason this module exists is volume. Eight cuts a Reel against six
to eight photographs a topic means every Reel in a topic is the same film.
Shuffling fixed the ordering; only more images fix the content.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import shutil
import time
from typing import Any

import httpx

from ..config import settings
from ..db import log_event

MANIFEST_NAME = "scenes.json"

# Pexels grants a licence that does not require attribution and permits use in
# commercial work. The photographer is recorded anyway: crediting people whose
# work you are using costs nothing and the manifest is where it belongs.
PEXELS_LICENCE = "Pexels Licence"
PEXELS_SEARCH = "https://api.pexels.com/v1/search"
PEXELS_VIDEO_SEARCH = "https://api.pexels.com/videos/search"

# What a manifest row is. Rows written before this existed have no `kind`, and
# they are all photographs, so that is what the default has to be.
KIND_IMAGE = "image"
KIND_VIDEO = "video"

# Portrait first — the stage is 1080x1920 and a landscape crop throws away most
# of the frame.
_SRC_PREFERENCE = ("portrait", "large2x", "large", "original")

# Queries chosen to look like the account, not like a stock library: real
# kitchens and real light rather than studio product shots.
TOPIC_QUERIES: dict[str, tuple[str, ...]] = {
    "nutrition": (
        "healthy breakfast bowl overhead", "fresh vegetables wooden table",
        "meal prep containers kitchen", "greek yogurt berries morning",
    ),
    "fitness": (
        "woman running forest trail morning", "home workout mat living room",
        "kettlebell gym floor natural light", "stretching sunrise window",
    ),
    "energy": (
        "morning sunrise window coffee", "desk afternoon natural light",
        "tired evening lamp desk", "herbal tea steam morning",
    ),
    "skincare": (
        "skincare serum bottle minimal", "bathroom counter morning light",
        "water droplets skin texture", "calm face towel soft light",
    ),
    "weight_loss": (
        "walking path autumn morning", "balanced plate portion wooden table",
        "scale bathroom soft light", "water glass kitchen window",
    ),
    "wellbeing": (
        "journal pen rainy window", "quiet morning bedroom light",
        "candle book evening calm", "plants windowsill soft light",
    ),
    "general": (
        "calm morning light interior", "wooden table still life natural light",
        "soft daylight room minimal", "window rain quiet mood",
    ),
}


def manifest_path() -> pathlib.Path:
    return settings().assets_path / "scenes" / MANIFEST_NAME


def _read_manifest() -> dict[str, Any]:
    p = manifest_path()
    if not p.exists():
        return {"images": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        log_event(f"scenes.json unreadable, ignoring the fetched pool: {exc}",
                  level="warn", scope="scenes")
        return {"images": []}
    if not isinstance(data, dict) or not isinstance(data.get("images"), list):
        return {"images": []}
    return data


def _write_manifest(data: dict[str, Any]) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_library() -> list[dict[str, Any]]:
    """Manifest entries that are usable: a recorded licence and a file on disk.

    An entry with no licence is skipped rather than repaired. The whole point
    of the manifest is that it is the record; silently defaulting a licence
    would make it a decoration.
    """
    scenes_dir = settings().assets_path / "scenes"
    out: list[dict[str, Any]] = []
    for row in _read_manifest().get("images", []):
        if not isinstance(row, dict):
            continue
        name = str(row.get("file") or "").strip()
        licence = str(row.get("licence") or "").strip()
        if not name or not licence:
            continue
        if not (scenes_dir / name).exists():
            continue
        out.append(row)
    return out


def topic_pool(topic: str, kind: str = KIND_IMAGE) -> list[str]:
    """Fetched filenames for a topic, in a stable order."""
    want = str(topic or "general").strip().lower()
    return sorted(
        str(r["file"]) for r in load_library()
        if str(r.get("topic") or "").strip().lower() == want
        and str(r.get("kind") or KIND_IMAGE) == kind
    )


def video_pool(topic: str) -> list[str]:
    """Clips for a topic. Empty until `run.py fetch-scenes --video` has run."""
    return topic_pool(topic, kind=KIND_VIDEO)


def pool_sizes() -> dict[str, int]:
    sizes: dict[str, int] = {}
    for row in load_library():
        key = str(row.get("topic") or "general").strip().lower()
        sizes[key] = sizes.get(key, 0) + 1
    return sizes


def _safe_name(topic: str, source: str, source_id: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "", str(topic or "general").lower()) or "general"
    sid = re.sub(r"[^A-Za-z0-9]+", "", str(source_id)) or str(int(time.time()))
    return f"{stem}_{source}_{sid}.jpg"


def fetch_topic(
    topic: str,
    *,
    count: int = 12,
    api_key: str = "",
    queries: tuple[str, ...] | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Pull up to `count` new portrait photographs for `topic` into the library.

    Already-held source ids are skipped, so running this repeatedly grows the
    pool instead of re-downloading it. Nothing is written to the manifest until
    the file is on disk, so a half-finished download cannot leave an entry
    pointing at a file that is not there.
    """
    key = (api_key or settings().pexels_api_key or "").strip()
    if not key:
        raise RuntimeError(
            "No Pexels API key. Create a free one at pexels.com/api and set "
            "PEXELS_API_KEY in .env — the fetcher will not guess at a licence."
        )

    data = _read_manifest()
    have = {str(r.get("source_id")) for r in data["images"] if isinstance(r, dict)}
    scenes_dir = settings().assets_path / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)

    qs = queries or TOPIC_QUERIES.get(
        str(topic).strip().lower(), TOPIC_QUERIES["general"])
    added: list[str] = []
    owns_client = client is None
    c = client or httpx.Client(timeout=60.0)
    try:
        for query in qs:
            if len(added) >= count:
                break
            r = c.get(
                PEXELS_SEARCH,
                headers={"Authorization": key},
                params={"query": query, "per_page": 40, "orientation": "portrait"},
            )
            r.raise_for_status()
            for photo in (r.json().get("photos") or []):
                if len(added) >= count:
                    break
                sid = str(photo.get("id") or "")
                if not sid or sid in have:
                    continue
                src = photo.get("src") or {}
                url = next((src[k] for k in _SRC_PREFERENCE if src.get(k)), "")
                if not url:
                    continue
                name = _safe_name(topic, "pexels", sid)
                try:
                    img = c.get(url)
                    img.raise_for_status()
                    (scenes_dir / name).write_bytes(img.content)
                except Exception as exc:
                    log_event(f"scene download failed for {sid}: {exc}",
                              level="warn", scope="scenes")
                    continue
                have.add(sid)
                added.append(name)
                data["images"].append({
                    "file": name,
                    "kind": KIND_IMAGE,
                    "topic": str(topic).strip().lower(),
                    "licence": PEXELS_LICENCE,
                    "source": "pexels",
                    "source_id": sid,
                    "source_url": str(photo.get("url") or ""),
                    "photographer": str(photo.get("photographer") or ""),
                    "query": query,
                    "fetched_at": int(time.time()),
                })
                _write_manifest(data)
    finally:
        if owns_client:
            c.close()

    if added:
        log_event(f"scene library: added {len(added)} photo(s) for {topic}",
                  scope="scenes")
    return {"topic": topic, "added": len(added), "files": added}


# ---------------------------------------------------------------------------
# Importing files somebody downloaded by hand.
#
# Every keyed route turned out to be shut or ill-fitting. Pexels paused new API
# key issuance outright. Pixabay's request form asks you to confirm the key is
# not used for automated requests, which is exactly what this is. Unsplash's
# API Guidelines require hotlinking their URLs rather than storing the file,
# and crediting the photographer with a link back wherever the photo is shown
# - neither of which a rendered MP4 can honour, because its pixels are baked in
# at capture and there is nowhere for a link to live.
#
# The licences themselves are a different matter entirely. Downloaded from the
# website, an Unsplash, Pexels or Pixabay photograph may be used commercially
# with no attribution at all. So the way in is a folder, not a key.
#
# The manifest rule does not bend for convenience: an import that cannot name
# its licence is refused, the same as a fetch.
# ---------------------------------------------------------------------------

IMPORT_LICENCES: dict[str, str] = {
    "unsplash": "Unsplash License",
    "pexels": PEXELS_LICENCE,
    "pixabay": "Pixabay Content License",
}

_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}


def _file_digest(path: pathlib.Path) -> str:
    """A content hash, so the same photo imported twice is caught."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _image_shape(path: pathlib.Path) -> tuple[int, int] | None:
    try:
        from PIL import Image
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None


def import_folder(
    folder: str | pathlib.Path,
    topic: str,
    *,
    source: str = "",
    licence: str = "",
) -> dict[str, Any]:
    """Take a folder of downloaded files into the library, licence recorded.

    `source` may be one of IMPORT_LICENCES to fill the licence in for you;
    anything else needs `licence` spelled out. Files are copied, never moved,
    so a mistake costs nothing. The content hash is the identity, so running
    this twice over the same folder adds nothing the second time.
    """
    src_slug = re.sub(r"[^a-z0-9]+", "", str(source or "").lower())
    lic = str(licence or "").strip() or IMPORT_LICENCES.get(src_slug, "")
    if not lic:
        known = ", ".join(sorted(IMPORT_LICENCES))
        raise RuntimeError(
            f"No licence for this import. Pass --source one of: {known}, "
            f"or --licence with the exact wording. Nothing is imported "
            f"without one - the manifest is a record, not a decoration."
        )

    root = pathlib.Path(folder).expanduser()
    if not root.is_dir():
        raise RuntimeError(f"Not a folder: {root}")

    data = _read_manifest()
    rows = [r for r in data["images"] if isinstance(r, dict)]
    have = {str(r.get("checksum") or "") for r in rows} - {""}

    scenes_dir = settings().assets_path / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)
    topic_slug = str(topic or "general").strip().lower()
    stem = re.sub(r"[^a-z0-9]+", "", topic_slug) or "general"

    added: list[str] = []
    duplicates = skipped = landscape = 0

    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        ext = path.suffix.lower()
        if ext in _IMAGE_EXT:
            kind = KIND_IMAGE
        elif ext in _VIDEO_EXT:
            kind = KIND_VIDEO
        else:
            skipped += 1
            continue

        digest = _file_digest(path)
        if digest in have:
            duplicates += 1
            continue

        name = f"{stem}_{src_slug or 'import'}_{digest[:12]}{ext}"
        try:
            shutil.copy2(path, scenes_dir / name)
        except OSError as exc:
            log_event(f"scene import failed for {path.name}: {exc}",
                      level="warn", scope="scenes")
            skipped += 1
            continue

        shape = _image_shape(scenes_dir / name) if kind == KIND_IMAGE else None
        if shape and shape[0] > shape[1]:
            # Not refused: a landscape photo still renders, it just throws most
            # of a 1080x1920 frame away. Worth saying out loud, not worth
            # deciding for somebody.
            landscape += 1

        have.add(digest)
        added.append(name)
        data["images"].append({
            "file": name,
            "kind": kind,
            "topic": topic_slug,
            "licence": lic,
            "source": src_slug or "import",
            "source_id": digest[:12],
            "checksum": digest,
            "original_name": path.name,
            "width": shape[0] if shape else 0,
            "height": shape[1] if shape else 0,
            "imported_at": int(time.time()),
        })
        _write_manifest(data)

    if added:
        log_event(f"scene library: imported {len(added)} file(s) for "
                  f"{topic_slug} under {lic}", scope="scenes")
    return {
        "topic": topic_slug, "added": len(added), "files": added,
        "duplicates": duplicates, "skipped": skipped, "landscape": landscape,
        "licence": lic,
    }


# Portrait clips only, and short ones. A cut holds the screen for two to four
# seconds; a 30-second clip is 90% wasted bytes on a small VPS.
_VIDEO_MAX_S = 20
_VIDEO_MIN_H = 1000


def _best_video_file(files: list[dict[str, Any]]) -> str:
    """The smallest portrait rendition tall enough for a 1080x1920 stage."""
    portrait = [
        f for f in files
        if int(f.get("height") or 0) > int(f.get("width") or 0)
        and int(f.get("height") or 0) >= _VIDEO_MIN_H
        and str(f.get("link") or "")
    ]
    if not portrait:
        portrait = [f for f in files if str(f.get("link") or "")]
    if not portrait:
        return ""
    portrait.sort(key=lambda f: int(f.get("height") or 0))
    return str(portrait[0].get("link") or "")


def fetch_topic_videos(
    topic: str,
    *,
    count: int = 6,
    api_key: str = "",
    queries: tuple[str, ...] | None = None,
    client: Any | None = None,
) -> dict[str, Any]:
    """Pull up to `count` short portrait clips for `topic` into the library.

    Same rule as the photographs: the manifest records the licence, the source
    id and the photographer, and nothing is written until the file is on disk.
    Clips are far heavier than stills, so the default count is deliberately
    small and long clips are skipped outright.
    """
    key = (api_key or settings().pexels_api_key or "").strip()
    if not key:
        raise RuntimeError(
            "No Pexels API key. Create a free one at pexels.com/api and set "
            "PEXELS_API_KEY in .env — the fetcher will not guess at a licence."
        )

    data = _read_manifest()
    have = {str(r.get("source_id")) for r in data["images"] if isinstance(r, dict)}
    scenes_dir = settings().assets_path / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)

    qs = queries or TOPIC_QUERIES.get(
        str(topic).strip().lower(), TOPIC_QUERIES["general"])
    added: list[str] = []
    owns_client = client is None
    c = client or httpx.Client(timeout=180.0)
    try:
        for query in qs:
            if len(added) >= count:
                break
            r = c.get(
                PEXELS_VIDEO_SEARCH,
                headers={"Authorization": key},
                params={"query": query, "per_page": 20, "orientation": "portrait"},
            )
            r.raise_for_status()
            for clip in (r.json().get("videos") or []):
                if len(added) >= count:
                    break
                sid = f"v{clip.get('id')}"
                if not clip.get("id") or sid in have:
                    continue
                if int(clip.get("duration") or 0) > _VIDEO_MAX_S:
                    continue
                url = _best_video_file(list(clip.get("video_files") or []))
                if not url:
                    continue
                name = _safe_name(topic, "pexels", sid).replace(".jpg", ".mp4")
                try:
                    vid = c.get(url)
                    vid.raise_for_status()
                    (scenes_dir / name).write_bytes(vid.content)
                except Exception as exc:
                    log_event(f"scene clip download failed for {sid}: {exc}",
                              level="warn", scope="scenes")
                    continue
                have.add(sid)
                added.append(name)
                data["images"].append({
                    "file": name,
                    "kind": KIND_VIDEO,
                    "topic": str(topic).strip().lower(),
                    "licence": PEXELS_LICENCE,
                    "source": "pexels",
                    "source_id": sid,
                    "source_url": str(clip.get("url") or ""),
                    "photographer": str((clip.get("user") or {}).get("name") or ""),
                    "duration_s": int(clip.get("duration") or 0),
                    "query": query,
                    "fetched_at": int(time.time()),
                })
                _write_manifest(data)
    finally:
        if owns_client:
            c.close()

    if added:
        log_event(f"scene library: added {len(added)} clip(s) for {topic}",
                  scope="scenes")
    return {"topic": topic, "added": len(added), "files": added}
