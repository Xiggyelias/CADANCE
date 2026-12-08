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
# Coverr: the one API whose terms a video renderer can actually keep.
#
# Pexels issues no keys. Pixabay asks you to confirm the key is not used for
# automated requests. Unsplash requires hotlinking and a clickable credit.
# Coverr's licence says the opposite of all three - "the Coverr API is built
# for exactly this" - and it hands back `is_ai_generated` per clip, which is
# the question `pipeline.is_ai_generated` has been guessing at all along.
#
# Two things it asks for in return, and both are honoured here:
#   * On the free Demo plan, credit Coverr and the creator. Recorded per row
#     as `attribution_required`; `required_credits()` renders the lines. The
#     footage is useless to us unless somebody puts them somewhere.
#   * Ping the downloads endpoint when a file is actually taken, not previewed.
#     It is a stated condition of access, so a failure is logged, not ignored.
#
# Two things deliberately NOT stored: the contributor's email address, which
# the API returns in full and which has no business in a file that gets
# committed to git and baked into a Docker image; and anything marked premium,
# which needs a paid plan the account does not have.
# ---------------------------------------------------------------------------

# Coverr's search wants one word. Every phrase that works on Pexels - "healthy
# breakfast bowl overhead" - returns exactly zero here, while "breakfast"
# returns 47 and "cooking" returns 475. Measured, not guessed.
COVERR_QUERIES: dict[str, tuple[str, ...]] = {
    "nutrition": ("breakfast", "salad", "cooking", "vegetables", "kitchen"),
    "fitness": ("yoga", "running", "gym", "stretching", "workout"),
    "energy": ("coffee", "sunrise", "morning", "tea"),
    "skincare": ("skincare", "face", "water", "bathroom"),
    "weight_loss": ("walking", "salad", "water", "fruit"),
    "wellbeing": ("meditation", "journal", "plants", "calm"),
    "general": ("morning", "nature", "light", "water"),
}

COVERR_LICENCE = "Coverr License"
COVERR_SEARCH = "https://api.coverr.co/videos"
# Coverr asks for a link to the creator's profile. The API returns no
# profile URL, and the pattern is not discoverable from their site, so the
# credit names the creator and links the one address that can be verified.
# A fabricated link in a published caption is worse than a missing one.
COVERR_HOME = "coverr.co"


def _coverr_credit(contributor: Any) -> str:
    """A creator's display name, and nothing else they did not publish."""
    if not isinstance(contributor, dict):
        return ""
    for k in ("fullname", "username"):
        v = str(contributor.get(k) or "").strip()
        if v:
            return v
    return ""


def fetch_topic_coverr(
    topic: str,
    *,
    count: int = 4,
    api_key: str = "",
    queries: tuple[str, ...] | None = None,
    client: Any | None = None,
    vertical_only: bool = False,
    plan: str = "demo",
) -> dict[str, Any]:
    """Pull short clips for `topic` from Coverr into the library.

    `vertical_only` is off by default and that is a measurement, not a guess:
    across the seven topics' queries the library holds a few hundred clips and
    about five of them are portrait. The renderer centre-crops through
    `object-fit: cover`, so a landscape clip still fills the stage - it just
    arrives at 1080p and loses its sides, which is the trade being made.
    """
    key = (api_key or settings().coverr_api_key or "").strip()
    if not key:
        raise RuntimeError(
            "No Coverr API key. Create one at coverr.co/profile/api and set "
            "COVERR_API_KEY in .env - the fetcher will not guess at a licence."
        )
    needs_credit = str(plan or "demo").strip().lower() not in ("pro", "ultimate")

    data = _read_manifest()
    have_ids = {str(r.get("source_id")) for r in data["images"] if isinstance(r, dict)}
    have_sums = {str(r.get("checksum") or "") for r in data["images"]
                 if isinstance(r, dict)} - {""}
    scenes_dir = settings().assets_path / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)

    qs = queries or COVERR_QUERIES.get(
        str(topic).strip().lower(), COVERR_QUERIES["general"])
    added: list[str] = []
    ai_count = 0
    throttled = False
    owns_client = client is None
    c = client or httpx.Client(timeout=120.0)
    try:
        for query in qs:
            if len(added) >= count:
                break
            params = {"query": query, "page_size": 20, "urls": "true",
                      "api_key": key}
            if vertical_only:
                params["filter"] = "is_vertical:true"
            r = c.get(COVERR_SEARCH, params=params)
            if getattr(r, "status_code", 200) in (403, 429):
                # Demo is 50 requests an hour. Stop and say so, rather than
                # reporting an empty library as though nothing matched.
                throttled = True
                log_event("coverr rate limit reached; stopping this run",
                          level="warn", scope="scenes")
                break
            r.raise_for_status()
            for clip in (r.json().get("hits") or []):
                if len(added) >= count:
                    break
                cid = str(clip.get("id") or "")
                if not cid or cid in have_ids:
                    continue
                if clip.get("is_premium"):
                    continue          # needs a plan this account does not have
                if float(clip.get("duration") or 0) > _VIDEO_MAX_S:
                    continue
                url = str((clip.get("urls") or {}).get("mp4") or "")
                if not url:
                    continue

                name = f"{re.sub(r'[^a-z0-9]+', '', str(topic).lower()) or 'general'}_coverr_{cid}.mp4"
                try:
                    vid = c.get(url)
                    vid.raise_for_status()
                    (scenes_dir / name).write_bytes(vid.content)
                except Exception as exc:
                    log_event(f"coverr download failed for {cid}: {exc}",
                              level="warn", scope="scenes")
                    continue

                digest = _file_digest(scenes_dir / name)
                if digest in have_sums:
                    (scenes_dir / name).unlink(missing_ok=True)
                    have_ids.add(cid)
                    continue
                have_sums.add(digest)
                have_ids.add(cid)
                added.append(name)
                is_ai = bool(clip.get("is_ai_generated"))
                ai_count += 1 if is_ai else 0
                data["images"].append({
                    "file": name,
                    "kind": KIND_VIDEO,
                    "topic": str(topic).strip().lower(),
                    "licence": COVERR_LICENCE,
                    "source": "coverr",
                    "source_id": cid,
                    "slug": str(clip.get("slug") or ""),
                    "photographer": _coverr_credit(clip.get("contributor")),
                    "attribution_required": needs_credit,
                    "is_ai_generated": is_ai,
                    "is_vertical": bool(clip.get("is_vertical")),
                    "width": int(clip.get("max_width") or 0),
                    "height": int(clip.get("max_height") or 0),
                    "duration": round(float(clip.get("duration") or 0), 2),
                    "checksum": digest,
                    "query": query,
                    "fetched_at": int(time.time()),
                })
                _write_manifest(data)

                # A stated condition of API access, so its failure is worth a
                # line in the log rather than a silent pass.
                try:
                    c.patch(f"{COVERR_SEARCH}/{cid}/stats/downloads",
                            params={"api_key": key})
                except Exception as exc:
                    log_event(f"coverr download ping failed for {cid}: {exc}",
                              level="warn", scope="scenes")
    finally:
        if owns_client:
            c.close()

    if added:
        log_event(f"scene library: added {len(added)} Coverr clip(s) for "
                  f"{topic} ({ai_count} AI-generated)", scope="scenes")
    return {"topic": topic, "added": len(added), "files": added,
            "ai_generated": ai_count, "attribution_required": needs_credit,
            "throttled": throttled}


def credits_for(files: Any) -> list[str]:
    """Credit lines owed by these files, in manifest order, deduplicated.

    Most of the pool owes nothing: the built-in 27 and anything fetched or
    imported under a licence that asks for no attribution. Only Coverr clips
    taken on the free Demo plan carry an obligation, and those only appear in
    a Reel when CADENCE_SCENE_VIDEO is on.
    """
    wanted = {str(f) for f in (files or ())}
    return _dedupe(line for row, line in _credit_rows()
                   if str(row.get("file")) in wanted)


def required_credits() -> list[str]:
    """Credit lines for every held file whose licence asks for one."""
    return _dedupe(line for _row, line in _credit_rows())


def _dedupe(lines: Any) -> list[str]:
    """Order kept, repeats dropped - after filtering, never before.

    Two files by the same creator render the same line. Deduplicating while
    walking the manifest would drop the second file's claim along with the
    duplicate text, so a Reel using only that second file would credit
    nobody. Collapse the text at the end instead.
    """
    out: list[str] = []
    for line in lines:
        if line not in out:
            out.append(line)
    return out


def _credit_rows() -> list[tuple[dict[str, Any], str]]:
    out: list[tuple[dict[str, Any], str]] = []
    for row in load_library():
        if not row.get("attribution_required"):
            continue
        who = str(row.get("photographer") or "").strip()
        # Keyed on the creator, not the file: Coverr asks us to credit the
        # person, so two clips by one person are one line, not two.
        line = (f"Video by {who} on Coverr ({COVERR_HOME})" if who
                else f"Video from Coverr ({COVERR_HOME})")
        out.append((row, line))
    return out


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
