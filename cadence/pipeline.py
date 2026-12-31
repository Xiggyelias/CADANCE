"""The pipeline: plan → render → approve → publish → measure → learn.

Each stage is a separate idempotent job. Nothing holds state in memory between
ticks, so the process can be killed at any moment and resume from SQLite with
no duplicate posts and no lost work.

Stage order and timing:
  plan     every 3 h   — keep ~3 days of queue ahead
  render   every 10 min — render anything due inside the next 2 h
  publish  every 2 min  — publish what is due and approved
  measure  every 2 h    — pull insights for posts 1 h to 30 d old
  funnel   every 5 min  — comment-to-DM
  triage   every 20 min — comment replies
  learn    every 6 h    — fold rewards into the bandit
"""
from __future__ import annotations

import pathlib
import threading
import time
import traceback
import datetime as dt
from typing import Any

from . import flags, mongo_sync, studio
from .config import decrypt, settings
from .content import (atomizer, audio, ingest, render_hyperframes,
                      render_image, render_video, voiceover)
from .content.brand import Brand
from .content.strategy import plan_ahead, learn as learn_arms, recycle_winners
from .db import (ex, jdump, jload, log_event, now, q, q1, rows_to_dicts,
                 story_content_fingerprint, tx)
from .funnel import links as flinks
from .growth import dm, engage
from .instagram import effective_capabilities, for_account
from .instagram.base import AuthError, MediaSpec, PublishError
from .instagram.ratelimit import check, note_failure, record
from .memory import headroom_ok, reclaim

RENDER_LEAD_S = 36 * 3600      # pre-render upcoming 36h so studio filmstrip stays ready
MAX_PUBLISH_ATTEMPTS = 4


def active_accounts() -> list[dict[str, Any]]:
    return rows_to_dicts(q("SELECT * FROM accounts WHERE status='active'"))


def brand_for(account: dict[str, Any]) -> Brand:
    brand = Brand.from_json(jload(account.get("brand_json"), {}))
    if not brand.handle:
        brand.handle = account.get("handle", "")
    if not brand.blog_url and account.get("id"):
        src = q1("SELECT url FROM sources WHERE account_id=? ORDER BY id LIMIT 1", (account["id"],))
        if src and src["url"]:
            import re
            m = re.match(r"^(https?://[^/]+)", str(src["url"]).strip())
            if m:
                brand.blog_url = m.group(1) + "/"
    return brand


def _sync_mongo(reason: str, *, wait: bool = False) -> None:
    """Persist SQLite changes to MongoDB immediately after durable state transitions."""
    try:
        if wait:
            mongo_sync.push_snapshot(reason=reason)
        else:
            mongo_sync.push_async(reason)
    except Exception:
        pass


_IG_SYNC_LOCK = threading.Lock()
_IG_SYNC_CACHE: dict[int, dict[str, Any]] = {}


def _norm_ig_hook(text: str) -> str:
    """Normalize the opening sentence of an IG caption or post title for matching."""
    import re
    first_line = str(text or "").strip().splitlines()[0] if str(text or "").strip() else ""
    first_sent = re.split(r"(?<=[.!?])\s+", first_line, maxsplit=1)[0].strip()
    cleaned = re.sub(r"https?://\S+|#\w+", "", first_sent)
    cleaned = re.sub(r"\W+", " ", cleaned.lower()).strip()
    return " ".join(cleaned.split()[:16])


def _norm_ig_prefix(text: str) -> str:
    """Normalize the leading body of an IG caption across inline multi-sentence hooks."""
    import re
    cleaned = re.sub(r"https?://\S+|#\w+", "", str(text or "").strip())
    cleaned = re.sub(r"\W+", " ", cleaned.lower()).strip()
    return " ".join(cleaned.split()[:28])


def _hook_matches_live(hook: str, ig_hook: str, ig_prefix: str) -> bool:
    if not hook or len(hook) < 18:
        return False
    if hook == ig_hook:
        return True
    if ig_prefix and ig_prefix.startswith(hook):
        return True
    if ig_hook and len(ig_hook) >= 18 and hook.startswith(ig_hook):
        return True
    return False


def _account_day_start(timezone_name: str) -> int:
    import datetime as _dt
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(str(timezone_name or "UTC"))
    except Exception:
        tz = _dt.timezone.utc
    return int(_dt.datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def reconcile_instagram_state(
    account: dict[str, Any],
    *,
    force: bool = False,
    max_age_s: int = 45,
) -> dict[str, Any]:
    """Reconcile SQLite queue & today's publish count against live Instagram media.

    Prevents container redeploys with slightly older SQLite/Mongo snapshots from
    losing today's 'published' tally or re-uploading Reels already live on IG.
    """
    account_id = int(account.get("id") or 0)
    empty = {"ig_today_feed": 0, "hooks": set(), "reconciled": 0, "skipped_dups": 0, "live": False}
    if account_id <= 0 or flags.dry_run() or (account.get("adapter") or "graph") != "graph":
        return empty
    if not account.get("ig_user_id") or not account.get("token_enc"):
        return empty

    now_ts = now()
    with _IG_SYNC_LOCK:
        cached = _IG_SYNC_CACHE.get(account_id)
        if not force and cached and (now_ts - int(cached.get("synced_at") or 0)) < max_age_s:
            return dict(cached)

    try:
        adapter = for_account(dict(account))
        recent_fn = getattr(adapter, "recent_media", None)
        if not callable(recent_fn):
            return empty
        items = list(recent_fn(limit=50) or [])
    except Exception:
        return empty

    day_start = _account_day_start(str(account.get("timezone") or "UTC"))
    ig_today_feed = 0
    seen_ids: set[str] = set()
    recent_pairs: list[tuple[str, str, dict[str, Any]]] = []
    by_id: dict[str, dict[str, Any]] = {}

    for item in items:
        ig_id = str(item.get("id") or "").strip()
        if not ig_id or ig_id in seen_ids:
            continue
        seen_ids.add(ig_id)
        by_id[ig_id] = item
        prod = str(item.get("media_product_type") or "").upper()
        ts = int(item.get("timestamp") or 0)
        if prod != "STORY" and ts >= day_start:
            ig_today_feed += 1
        cap = str(item.get("caption") or "")
        hk = _norm_ig_hook(cap)
        pref = _norm_ig_prefix(cap)
        if len(hk) >= 18 or len(pref) >= 18:
            recent_pairs.append((hk, pref, item))

    published_ids = {
        str(r["ig_media_id"]).strip()
        for r in q("SELECT ig_media_id FROM posts WHERE account_id=? AND status='published' AND COALESCE(ig_media_id,'')!=''", (account_id,))
    }
    published_hooks = {
        _norm_ig_hook(str(r["title"] or ""))
        for r in q("SELECT title FROM posts WHERE account_id=? AND status='published' AND format!='story'", (account_id,))
        if len(_norm_ig_hook(str(r["title"] or ""))) >= 18
    }

    queued_rows = rows_to_dicts(
        q(
            """SELECT id, title, slides_json, ig_media_id
                 FROM posts
                WHERE account_id=? AND format!='story'
                  AND status IN ('planned','rendering','ready','awaiting_approval','approved','publishing','failed')
                ORDER BY scheduled_at ASC, id ASC""",
            (account_id,),
        )
    )
    reconciled = 0
    skipped_dups = 0
    for row in queued_rows:
        pid = int(row["id"])
        row_ig = str(row.get("ig_media_id") or "").strip()
        row_slides = jload(row.get("slides_json"), [])
        s0_text = str(row_slides[0].get("text") or "") if isinstance(row_slides, list) and row_slides else ""
        hk_title = _norm_ig_hook(str(row.get("title") or ""))
        hk_slide = _norm_ig_hook(s0_text)

        matched = by_id.get(row_ig) if row_ig else None
        matched_hook = ""
        for hk in (hk_title, hk_slide):
            if matched:
                matched_hook = hk
                break
            for ig_hk, ig_pref, ig_item in recent_pairs:
                if _hook_matches_live(hk, ig_hk, ig_pref):
                    matched = ig_item
                    matched_hook = hk
                    break

        if not matched:
            if any(_hook_matches_live(hk, phk, "") for hk in (hk_title, hk_slide) for phk in published_hooks):
                reason = "Duplicate of a post already published on Instagram."
                ex("UPDATE posts SET status='skipped',review_note=?,error=?,publish_started_at=0 WHERE id=?",
                   (reason, reason, pid))
                skipped_dups += 1
            continue

        ig_id = str(matched.get("id") or "")
        already_recorded = (ig_id in published_ids) or (
            matched_hook and any(_hook_matches_live(matched_hook, phk, "") for phk in published_hooks)
        )
        if not already_recorded:
            ex(
                """UPDATE posts SET status='published', published_at=?, ig_media_id=?,
                       permalink=?, error='', review_note='', publish_started_at=0 WHERE id=?""",
                (int(matched.get("timestamp") or now_ts), ig_id,
                 str(matched.get("permalink") or ""), pid),
            )
            if ig_id:
                published_ids.add(ig_id)
            if matched_hook:
                published_hooks.add(matched_hook)
            reconciled += 1
        else:
            reason = "Already live on Instagram; duplicate prevented."
            ex("UPDATE posts SET status='skipped',review_note=?,error=?,publish_started_at=0 WHERE id=?",
               (reason, reason, pid))
            skipped_dups += 1

    if reconciled or skipped_dups:
        log_event(
            f"reconciled live IG state: {reconciled} marked published, {skipped_dups} duplicate(s) skipped",
            scope="pipeline", account_id=account_id,
        )
        _sync_mongo("ig_reconcile", wait=False)

    res = {
        "ig_today_feed": ig_today_feed,
        "hooks": {p[0] for p in recent_pairs if p[0]} | published_hooks,
        "hook_pairs": [(p[0], p[1]) for p in recent_pairs],
        "reconciled": reconciled,
        "skipped_dups": skipped_dups,
        "live": True,
        "synced_at": now_ts,
    }
    with _IG_SYNC_LOCK:
        _IG_SYNC_CACHE[account_id] = res
    return dict(res)


def invalidate_ig_sync_cache(account_id: int) -> None:
    with _IG_SYNC_LOCK:
        _IG_SYNC_CACHE.pop(int(account_id), None)


def reconcile_all_accounts(*, force: bool = False) -> int:
    count = 0
    for acct in active_accounts():
        res = reconcile_instagram_state(acct, force=force)
        count += int(res.get("reconciled") or 0) + int(res.get("skipped_dups") or 0)
    return count


def _fail(post_id: int, message: str, *, retryable: bool, retry_status: str) -> None:
    """Record a failure.

    `retry_status` must be a status some job actually polls for, or the post
    silently stalls: job_render only picks up 'planned', job_publish only
    'approved'. Parking a retryable failure anywhere else strands it forever.
    """
    row = q1("SELECT attempts FROM posts WHERE id=?", (post_id,))
    attempts = int(row["attempts"] if row else 0) + 1
    status = "failed"
    if retryable and attempts < MAX_PUBLISH_ATTEMPTS:
        status = retry_status
    ex(
        "UPDATE posts SET status=?, error=?, attempts=?, render_started_at=0, publish_started_at=0 WHERE id=?",
        (status, message[:400], attempts, post_id),
    )
    _sync_mongo("post_fail")
    log_event(
        f"post {post_id} failed ({attempts}/{MAX_PUBLISH_ATTEMPTS}): {message}",
        level="error", scope="pipeline",
    )


def _mark_publish_uncertain(post_id: int, message: str) -> None:
    """Hold an ambiguous publish so a retry cannot create a second IG post."""
    note = "PUBLISH_UNCERTAIN: " + message[:350]
    ex(
        """UPDATE posts SET status='failed', error=?, review_note=?,
                  publish_started_at=0 WHERE id=?""",
        (note[:400], note[:400], post_id),
    )
    _sync_mongo("publish_uncertain", wait=True)
    log_event(
        f"post {post_id} publish outcome is uncertain; check Instagram before retrying",
        level="error", scope="pipeline", post_id=post_id,
    )


# ── stage: ingest ───────────────────────────────────────────────────────────
def job_ingest() -> dict[str, Any]:
    report = {"polled": 0, "articles": 0, "atoms": 0, "announced": 0}
    for account in active_accounts():
        account_id = int(account["id"])
        res = ingest.poll_all(account_id)
        report["polled"] += res["sources"]
        report["articles"] += res["added"]
        # Every pass, not only when the feed brought something in. The link
        # has to exist before it can be pasted into a Story sticker, and on an
        # account whose blog has not published since deploy there is no 'new article'
        # moment to create it on — so it never appeared and /l/latest 404'd.
        # The call is idempotent: it no-ops when the link already points at the
        # newest post, and only announces when the destination actually moves.
        report["announced"] += _announce_new_article(account_id, int(res["added"]))
        report["atoms"] += atomizer.atomise_pending(account_id, limit=6)
        try:
            atomizer.enrich_with_llm(account_id, batch=8)
        except Exception as exc:
            log_event(f"atom enrichment skipped: {exc}", level="warn", scope="pipeline")
    return report


def _announce_new_article(account_id: int, added: int) -> int:
    """Repoint the always-newest link and say, loudly, that the blog moved.

    Two jobs the owner used to do by hand and therefore stopped doing:

      1. The Story link sticker and the bio URL are pasted in once and then
         rot. `point_latest_link` keeps a fixed slug aimed at the newest
         article, so the sticker advertises the new post without anyone
         touching Instagram.
      2. Nothing told anyone a post had appeared. The ingest job knew, and
         kept it to itself. Now it writes a `blog` event, which is what the
         dashboard reads to raise the alert.

    Failures here must not take the ingest job down with them — a broken link
    table should cost the announcement, not the articles.
    """
    try:
        article = flinks.latest_article(account_id)
        if not article or not article.get("url"):
            return 0
        before = flinks.latest_link(account_id)
        if before and before.get("target_url") == article["url"]:
            return 0      # already pointed here; the new rows were older posts

        link = flinks.point_latest_link(
            account_id, url=str(article["url"]), title=str(article.get("title") or ""),
        )

        # Creating the link for the first time is setup, not news: point_latest_link
        # logs that itself. Shouting “New on the blog” here as well would announce
        # whatever happened to be the newest post at deploy time, however old, and
        # the dashboard would raise an alert for it. Announce a *move*.
        if before is None:
            return 0

        log_event(
            f"New on the blog: {str(article.get('title') or 'Untitled')[:180]}",
            level="info", scope="blog", account_id=account_id,
            article_id=int(article.get("id") or 0),
            url=str(article["url"]),
            slug=str(link.get("slug") or ""),
            short_url=flinks.short_url(str(link.get("slug") or "")),
            also_found=max(0, added - 1),
        )
        return 1
    except Exception as exc:
        log_event(
            f"could not announce the new blog post: {exc}",
            level="warn", scope="blog", account_id=account_id,
        )
        return 0


# ── stage: plan ─────────────────────────────────────────────────────────────
def job_plan() -> dict[str, Any]:
    report = {"planned": 0}
    for account in active_accounts():
        brand = brand_for(account)
        try:
            report["planned"] += plan_ahead(int(account["id"]), brand, days=3)
        except Exception as exc:
            log_event(f"planning failed for @{account['handle']}: {exc}",
                      level="error", scope="pipeline")
    if report["planned"] > 0:
        import threading

        threading.Thread(
            target=job_render, kwargs={"limit": 2}, daemon=True, name="cadence-prerender"
        ).start()
    return report


_RENDER_LOCKS_GUARD = threading.Lock()
_RENDER_LOCKS: dict[int, threading.Lock] = {}


def _render_lock_for(post_id: int) -> threading.Lock:
    with _RENDER_LOCKS_GUARD:
        lk = _RENDER_LOCKS.get(post_id)
        if lk is None:
            lk = threading.Lock()
            _RENDER_LOCKS[post_id] = lk
        return lk


# ── stage: render ───────────────────────────────────────────────────────────
def reel_cover_path(video_file: str) -> pathlib.Path:
    """Where the cover still for a rendered Reel lives.

    Derived from the video path rather than stored, so the renderer and the
    publisher agree without a schema change and a re-render replaces the
    cover alongside the file it belongs to.
    """
    return pathlib.Path(str(video_file)).with_suffix(".cover.jpg")


def _write_reel_cover(video_file: str, slides, brand, topic: str,
                      post_id: int, product) -> str:
    """Compose the still Instagram shows for this Reel, in the grid and tab.

    Without one Instagram falls back to frame 0 of the video, which here is
    whatever the opening shot happens to be, before the hook has typed on.
    A failure is not a failed post: the Reel publishes with that fallback.
    """
    try:
        from .content import render_image
        head = ""
        for slide in (slides or []):
            head = str(slide.get("text") or "").strip()
            if head:
                break
        if not head:
            return ""
        return render_image.render_reel_cover(
            head, brand, topic, product=product,
            visual_seed=f"reel{post_id}",
            out=reel_cover_path(video_file),
        )
    except Exception as exc:
        log_event(f"reel cover not rendered for post {post_id}: {exc}",
                  level="warn", scope="pipeline")
        return ""


def render_post(post_id: int) -> bool:
    lk = _render_lock_for(post_id)
    if not lk.acquire(blocking=False):
        log_event(f"render_post({post_id}) skipped duplicate concurrent call", level="debug", scope="render")
        return False
    try:
        post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
        if post and studio.is_studio(post):
            return studio.restore(post)
        return _render_post_locked(post_id)
    finally:
        lk.release()



MAX_IG_CAPTION = 2200


def _with_scene_credits(
    caption: str, topic: str, slides: list[dict[str, Any]], seed_key: Any,
) -> str:
    """Append the credits this Reel's footage obliges us to carry.

    Coverr's free Demo plan asks for a credit to Coverr and the creator
    wherever its footage appears. A rendered MP4 has nowhere to put a link,
    so the caption is where it goes. Most posts add nothing: the built-in
    library and everything fetched under a no-attribution licence owe no
    credit, and clips only reach the screen when CADENCE_SCENE_VIDEO is on.

    A failure here is a licence breach rather than a cosmetic problem, so it
    is logged loudly instead of passed over, and a caption with no room left
    for a credit is reported rather than silently truncated mid-line.
    """
    try:
        from cadence.content import anim_worlds, scene_library
        used = anim_worlds.scene_assets_for(topic, slides, seed_key=str(seed_key))
        lines = scene_library.credits_for(used)
    except Exception as exc:
        log_event(f"could not work out scene credits: {exc}",
                  level="warn", scope="render")
        return caption

    for line in lines:
        if line in caption:
            continue
        candidate = (caption + chr(10) + line) if caption else line
        if len(candidate) > MAX_IG_CAPTION:
            log_event(
                "no room in the caption for a credit Coverr's free plan "
                f"requires: {line}. Shorten the caption, move to Coverr Pro, "
                "or take the clip from the website instead.",
                level="warn", scope="render")
            break
        caption = candidate
    return caption

def _visible_copy_text(slides: list[dict[str, Any]], caption: str) -> str:
    """Extract only viewer-facing copy (skipping internal product metadata)."""
    parts = [str(caption or "")]
    for s in (slides or []):
        for key in ("text", "support", "voiceover"):
            val = s.get(key)
            if val:
                parts.append(str(val))
    return "\n".join(parts)


def _repair_or_skip_reel(post: dict[str, Any], account: dict[str, Any]) -> str:
    """Auto-heal legacy or over-flagged Reels on autopilot accounts.

    Returns 'ok' (repaired / cleared in place), 'unchanged', or 'skipped'.
    """
    autopilot = bool(account.get("autopilot")) or flags.autopilot()
    if not autopilot or post.get("format") != "reel":
        return "unchanged"

    from .content import captions, hashtags, story, strategy, virality

    post_id = int(post["id"])
    account_id = int(account["id"])
    slides = jload(post.get("slides_json"), [])
    if not slides:
        return "unchanged"
    caption = str(post.get("caption") or "")
    review_note = str(post.get("review_note") or "")

    high_risk = captions.content_review_flags(_visible_copy_text(slides, caption))
    issues = virality.editorial_issues(slides, caption)

    if not issues and not high_risk:
        if review_note:
            media = jload(post.get("media_json"), [])
            has_media = bool(media) and all(pathlib.Path(str(m)).exists() for m in media)
            new_status = "approved" if has_media and post.get("status") == "awaiting_approval" else post.get("status")
            if new_status not in ("planned", "approved", "rendering", "publishing", "published"):
                new_status = "planned"
            ex(
                "UPDATE posts SET review_note='', status=?, error='' WHERE id=?",
                (new_status, post_id),
            )
            return "ok"
        return "unchanged"

    if high_risk and not issues:
        # Leave genuine extreme medical/rapid-loss claims for human review
        return "unchanged"

    art_id = post.get("article_id")
    if art_id:
        art = q1("SELECT id, title, excerpt FROM articles WHERE id=?", (int(art_id),))
        atoms = rows_to_dicts(
            q("SELECT * FROM atoms WHERE account_id=? AND article_id=? ORDER BY used_count ASC, quality DESC",
              (account_id, int(art_id)))
        )
        if art and len(atoms) >= 3:
            brand = brand_for(account)
            topic = str(post.get("topic") or "nutrition")
            product = brand.product_for_topic(topic)
            keyword = strategy._keyword_for(account_id, brand, topic, product)
            try_styles = []
            for st in (post.get("hook_style") or "", "specificity", "number", "identity", "myth", "question", "plain"):
                if st and st not in try_styles:
                    try_styles.append(st)
            avoid = strategy._recent_cover_lines(account_id)
            for idx_s, st in enumerate(try_styles):
                new_slides = story.craft_reel_story(
                    topic=topic,
                    article_title=str(art["title"] or ""),
                    article_excerpt=str(art["excerpt"] or ""),
                    atoms=atoms,
                    product=product,
                    keyword=keyword,
                    seed_idx=post_id + idx_s,
                    hook_style=st,
                    avoid=avoid,
                )
                if not new_slides:
                    continue
                points = [str(s.get("text") or "") for s in new_slides[1:] if s.get("text")]
                new_copy = captions.compose(
                    brand=brand,
                    topic=topic,
                    hook_style=st,
                    headline=str(new_slides[0].get("text") or ""),
                    points=points,
                    cta_keyword=keyword,
                    product=product,
                    avoid_tags=hashtags.recent_tags(account_id),
                    seed=post_id + idx_s,
                )
                new_cap = str(new_copy.get("caption") or caption)
                if virality.editorial_issues(new_slides, new_cap):
                    continue
                if captions.content_review_flags(_visible_copy_text(new_slides, new_cap)):
                    continue
                new_title = str(new_slides[0].get("text") or post.get("title") or "")[:180]
                fp = strategy._story_fingerprint(new_slides, new_title, topic, fmt="reel")
                clash = q1("SELECT id FROM posts WHERE account_id=? AND story_fp=? AND id!=?", (account_id, fp, post_id))
                if clash:
                    continue
                ex(
                    """UPDATE posts SET hook_style=?, title=?, caption=?, hashtags_json=?,
                           slides_json=?, media_json='[]', gif_path='', archetype='',
                           status='planned', review_note='', error='', story_fp=?,
                           render_started_at=0 WHERE id=?""",
                    (st, new_title, new_cap, jdump(new_copy.get("hashtags") or []),
                     jdump(new_slides), fp, post_id),
                )
                _sync_mongo("repair_reel")
                log_event(
                    f"auto-repaired Reel {post_id} into source-grounded 4-beat story ({st})",
                    scope="pipeline", post_id=post_id, account_id=account_id,
                )
                return "ok"

    ex("UPDATE posts SET status='skipped', error='' WHERE id=?", (post_id,))
    _sync_mongo("skip_unrepairable")
    log_event(
        f"retired stale unrepairable Reel {post_id} so planner can slot a fresh story",
        level="warn", scope="pipeline", post_id=post_id, account_id=account_id,
    )
    return "skipped"


def _render_post_locked(post_id: int) -> bool:
    post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
    if not post:
        return False
    account = q1("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
    if not account:
        return False

    if post["format"] == "reel":
        repair = _repair_or_skip_reel(dict(post), dict(account))
        if repair == "skipped":
            return False
        if repair == "ok":
            post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
            if not post:
                return False

    brand = brand_for(dict(account))
    slides = jload(post["slides_json"], [])
    if not slides:
        _fail(post_id, "no slide script", retryable=False, retry_status="planned")
        return False

    fmt = post["format"]
    topic = post["topic"]
    ex("UPDATE posts SET status='rendering', render_started_at=? WHERE id=?",
       (now(), post_id))

    choice = audio.AudioChoice()
    gif_path = ""
    archetype = ""
    try:
        if fmt == "carousel":
            media = render_image.render_carousel(
                slides, brand, topic, visual_seed=post_id,
            )
            media, carousel_audio = _carousel_soundtrack(
                media, account=dict(account), topic=topic, post_id=post_id,
            )
        elif fmt == "image":
            s = slides[0]
            media = [render_image.render_single(
                s.get("text", ""), brand, topic,
                support=s.get("support", ""), kicker=s.get("kicker", ""),
                visual_seed=post_id,
            )]
        elif fmt == "story":
            s = slides[0]
            media = [render_image.render_story_frame(
                s.get("text", ""), brand, topic,
                keyword=post["cta_keyword"], support=s.get("support", ""),
                visual_seed=post_id,
            )]
        elif fmt == "reel":
            texts = [s.get("text", "") for s in slides]
            estimated = sum(render_video.plan_durations(texts)) + render_video.LOOP_TAIL_S
            hook_style = post["hook_style"] or "plain"
            archetype = (post["archetype"] or "").strip() or render_hyperframes.choose_archetype(
                slides, hook_style=hook_style, topic=topic, seed=post_id,
            )

            # Synthesize compelling neural AI voiceover beats first when enabled so
            # animation scene cuts & live subtitles lock strictly to speech timestamps.
            vo_plan = voiceover.synthesize_reel_voiceover(
                slides, topic=topic, name=f"reel{post_id}",
            )

            if len(audio.load_local_library()) < 3 and not flags.dry_run():
                try:
                    audio.sync_free_viral_tracks()
                except Exception:
                    pass

            # Decide audio before rendering: when voiceover is active we duck ambient
            # music cleanly underneath (`audio_volume <= 22`, `video_volume = 100`).
            choice = audio.choose(
                dict(account), topic=topic,
                duration_s=(vo_plan.total_duration_s if vo_plan.ok else estimated),
                adapter=_safe_adapter(dict(account)),
                has_voiceover=vo_plan.ok,
            )

            # Ride a short viral sound by pacing silent decks to it.
            target = 0.0
            if not vo_plan.ok and choice.is_viral and 8.0 <= choice.duration_s < estimated:
                target = choice.duration_s
                log_event(
                    f"pacing reel to a {choice.duration_s:.0f}s trending sound "
                    f"(was ~{estimated:.0f}s)",
                    scope="render", post_id=post_id,
                )

            media = []
            is_mock_audio = str(choice.audio_id).startswith("mock_")
            use_preview_bed = (
                choice.source != "ig_audio"
                or flags.dry_run()
                or is_mock_audio
            )
            bed_path = ""
            bed_title = ""
            if use_preview_bed:
                bed_path, bed_title = audio.preview_bed_path(choice, topic=topic)
                if bed_title and not choice.preview_title:
                    choice.preview_title = bed_title
            elif choice.preview_url:
                try:
                    _p_path, p_title = audio.preview_bed_path(choice, topic=topic)
                    if p_title and not choice.preview_title:
                        choice.preview_title = p_title
                except Exception:
                    pass

            def _attach_reel_audio(mp4_path: str) -> str:
                if vo_plan.ok and vo_plan.audio_path:
                    if use_preview_bed and bed_path:
                        choice.baked_music = True
                    # Let trending groove sit smoothly around phrases while soft ducking pockets it under speech
                    bed_gain = max(0.18, min(0.28, choice.audio_volume / 100.0 + 0.14))
                    return render_video.mix_voiceover_and_music(
                        mp4_path,
                        vo_plan.audio_path,
                        music_path=(bed_path if use_preview_bed else None),
                        music_volume=bed_gain,
                    )
                if bed_path and use_preview_bed:
                    choice.baked_music = True
                    return render_video.mux_audio(
                        mp4_path, bed_path, volume=max(0.45, choice.audio_volume / 100.0),
                    )
                return mp4_path

            if render_hyperframes.enabled():
                # Richer motion when the sidecar or local CLI is up. It is
                # explicitly optional, so a failure here is not a failed post.
                try:
                    hf_mp4 = render_hyperframes.render(
                        slides, brand, topic,
                        name=f"reel{post_id}",
                        archetype=archetype,
                        hook_style=hook_style,
                        voiceover_plan=vo_plan,
                    )
                    hf_mp4 = _attach_reel_audio(hf_mp4)
                    media = [render_video.close_loop(
                        hf_mp4, tail_s=0.55 if vo_plan.ok else render_video.LOOP_TAIL_S
                    )]
                except render_hyperframes.HyperFramesUnavailable as exc:
                    log_event(
                        f"hyperframes unavailable, using the builtin renderer: {exc}",
                        level="warn", scope="render", post_id=post_id,
                    )
            if not media:
                # Built-in kinetic studio path: editorial photo backdrops, synced
                # spoken captions when voiceover is active, and native seamless loop.
                fallback_aud = (
                    None if vo_plan.ok
                    else (bed_path if use_preview_bed else
                          (choice.local_path if choice.source == "local" else None))
                )
                try:
                    kin_mp4 = render_video.render_kinetic_reel(
                        slides, brand, topic,
                        audio_path=fallback_aud,
                        audio_volume=choice.audio_volume,
                        loop=True,
                        target_duration_s=target,
                        scene_durations=(list(vo_plan.scene_durations) if vo_plan.ok else None),
                        word_events=(list(vo_plan.word_events) if vo_plan.ok else None),
                        visual_seed=post_id,
                    )
                    if vo_plan.ok:
                        kin_mp4 = _attach_reel_audio(kin_mp4)
                    media = [kin_mp4]
                except Exception as exc:
                    log_event(
                        f"kinetic render failed, falling back to stills: {exc}",
                        level="warn", scope="render", post_id=post_id,
                    )
                    frames = render_image.render_reel_frames(
                        slides, brand, topic, visual_seed=post_id,
                    )
                    still_mp4 = render_video.render_reel(
                        frames, texts,
                        audio_path=fallback_aud,
                        audio_volume=choice.audio_volume,
                        loop=True,
                        target_duration_s=target,
                    )
                    if vo_plan.ok:
                        still_mp4 = _attach_reel_audio(still_mp4)
                    media = [still_mp4]
            if fmt == "reel" and media and render_video.ffmpeg_available():
                probe_info = render_video.probe(media[0])
                if float(probe_info.get("duration_s") or 0) <= 0.5:
                    raise RuntimeError("rendered MP4 failed integrity check (missing moov atom)")
            if media and settings().generate_gif:
                try:
                    gif_path = render_video.mp4_to_gif(
                        media[0],
                        out_path=str(settings().media_path / f"reel{post_id}.gif"),
                        width=540,
                        fps=15,
                    )
                except Exception as exc:
                    log_event(
                        f"gif export skipped for post {post_id}: {exc}",
                        level="warn", scope="render", post_id=post_id,
                    )
        else:
            _fail(post_id, f"unknown format {fmt}", retryable=False, retry_status="planned")
            return False
    except Exception as exc:
        _fail(post_id, f"render failed: {exc}", retryable=True, retry_status="planned")
        return False
    finally:
        reclaim()

    # A CC-BY track obliges us to credit it; append once, in the caption.
    caption = post["caption"]
    if choice.attribution and choice.attribution not in caption:
        caption = f"{caption}\n\n{choice.attribution}"[:2200]
    caption = _with_scene_credits(caption, topic, slides, post_id)

    if fmt == "reel" and media:
        _write_reel_cover(media[0], slides, brand, topic, post_id,
                          brand.product_for_topic(topic))

    autopilot = bool(account["autopilot"]) or flags.autopilot()
    status = "approved" if autopilot and not post["review_note"] else "awaiting_approval"
    with tx() as conn:
        changed = conn.execute(
            """UPDATE posts SET media_json=?, gif_path=?, archetype=?, status=?,
                   error='', audio_json=?, caption=?, loop_safe=?, render_started_at=0
                WHERE id=? AND status IN ('planned','rendering')""",
            (jdump(media), gif_path, archetype, status, jdump(choice.to_json()),
             caption, 1 if fmt == "reel" else 0, post_id),
        ).rowcount
    if changed != 1:
        log_event(
            f"render completed for post {post_id}, but status changed while rendering; leaving untouched",
            scope="pipeline", post_id=post_id,
        )
        return False
    _rescore_rendered(post_id, dict(post), slides, caption, media, fmt)
    log_event(
        f"rendered post {post_id} ({fmt}, {len(media)} file(s)"
        + (", gif" if gif_path else "")
        + f") → {status}"
        + (f"; audio: {choice.describe()}" if fmt == "reel" else ""),
        scope="pipeline",
    )
    return True


def _carousel_soundtrack(images: list[str], *, account: dict[str, Any],
                         topic: str, post_id: int) -> tuple[list[str], dict[str, Any]]:
    """Put music under a carousel, by making its slides into clips.

    Instagram's own catalogue cannot reach a carousel: `audio_configuration`
    is a REELS-only parameter and the API refuses it on a CAROUSEL container.
    What a carousel *can* hold is VIDEO children, and those play their own
    audio — so the music has to be inside the files we upload.

    That restricts the source absolutely. Baking a track into a file we
    distribute is redistribution, so only the local royalty-free library
    qualifies; Instagram's licensed audio is cleared for playback through
    Instagram, not for us to encode. If no local track is available the
    carousel ships silent, exactly as before, rather than borrowing something
    we have no right to.
    """
    if len(images) < 2:
        return images, {}
    if not bool(account.get("carousel_audio", 1)):
        return images, {}

    from .content import render_carousel_video

    choice = audio.pick_local_audio(topic=topic,
                                    min_duration_s=render_carousel_video.SLIDE_SECONDS)
    if not choice or not choice.local_path:
        log_event("carousel stays silent — no local licensed track in the library "
                  "(Instagram's catalogue cannot be attached to a carousel)",
                  level="info", scope="render", post_id=post_id)
        return images, {}

    title = choice.title or ""
    if choice.artist:
        title = f"{title} — {choice.artist}" if title else choice.artist

    result = render_carousel_video.render(
        images, bed_path=choice.local_path, name=f"car{post_id}",
        bed_title=title,
    )
    if not result.ok:
        log_event(f"carousel stays silent — {result.error}",
                  level="warn", scope="render", post_id=post_id)
        return images, {}

    log_event(f"carousel has sound: {len(result.files)} clips under "
              f"“{title or 'a local track'}”",
              scope="render", post_id=post_id)
    return result.files, {
        "source": "local_baked", "title": title,
        "licence": choice.licence, "attribution": choice.attribution,
        "seconds_each": result.seconds_each,
    }


def _rescore_rendered(post_id: int, post: dict[str, Any],
                      slides: list[dict[str, Any]], caption: str,
                      media: list[str], fmt: str) -> None:
    """Re-judge the post now that there is a file to look at.

    The plan-time score could only read the script. Two failures are invisible
    there and fatal in practice: a cover line that renders pale on a pale
    backdrop, and a first half-second in which nothing moves. Both are
    measurable once the MP4 exists, so the score is refreshed rather than left
    describing a post that no longer only exists as text.

    A measurement failure never blocks a post. Explicit editorial failures do:
    serial teasers and missing payoffs stay out of autopilot until repaired.
    """
    if fmt != "reel" or not media:
        return
    try:
        from .content import virality

        pred = virality.predict(
            slides, caption=caption, hook_style=post.get("hook_style") or "",
            topic=post.get("topic") or "general", fmt=fmt,
            cta_keyword=post.get("cta_keyword") or "",
            series=post.get("series_id"),
            account_id=int(post["account_id"]),
            video_path=media[0],
        )
        ex("UPDATE posts SET virality_json=?, virality_score=? WHERE id=?",
           (jdump(pred.to_json()), pred.score, post_id))

        issues = virality.editorial_issues(slides, caption)
        if issues:
            current = q1("SELECT review_note FROM posts WHERE id=?", (post_id,))
            note = str(current["review_note"] or "") if current else ""
            if not note:
                note = "Content quality check: " + " ".join(issues[:3])
            ex("UPDATE posts SET status='awaiting_approval', review_note=? WHERE id=?",
               (note, post_id))
            log_event(f"held Reel {post_id} for content quality review: {issues[0]}",
                      level="warn", scope="review", post_id=post_id)

        weak = pred.weakest
        if pred.measured_frames and weak and weak.part == "hook" and weak.cost >= 10:
            # Worth saying out loud: this is the class of fault that silently
            # halves reach and never shows up in the script.
            log_event(
                f"rendered reel {post_id} scores {pred.score}/100 — {weak.issue}",
                level="warn", scope="render", post_id=post_id,
            )
    except Exception as exc:
        log_event(f"could not re-score post {post_id}: {exc}",
                  level="warn", scope="render", post_id=post_id)


def _safe_adapter(account: dict[str, Any]):
    """An adapter, or None. Rendering must not fail because Instagram is down."""
    try:
        return for_account(account)
    except Exception:
        return None


def job_render(limit: int = 4) -> dict[str, Any]:
    has_sidecar = bool(settings().hyperframes_url.strip())
    need_mb = 45 if has_sidecar else 120
    if not headroom_ok(need_mb=need_mb):
        return {"rendered": 0, "deferred": True}

    rows = q(
        """SELECT id FROM posts
            WHERE status IN ('planned') AND scheduled_at <= ?
            ORDER BY CASE WHEN format='reel' THEN 0 WHEN format='carousel' THEN 1 ELSE 2 END ASC,
                     scheduled_at ASC
            LIMIT ?""",
        (now() + RENDER_LEAD_S, limit),
    )
    count = 0
    for row in rows:
        if not headroom_ok(need_mb=need_mb):
            break
        if render_post(int(row["id"])):
            count += 1
    return {"rendered": count, "deferred": False}


def _defer_publish_post(post_id: int, account: dict[str, Any], reason: str,
                       *, min_delay_s: int = 0) -> int | None:
    """Move a temporarily blocked post out of the due queue so it is not retried every tick."""
    account_id = int(account["id"])
    post = q1(
        "SELECT status,scheduled_at,review_note FROM posts WHERE id=? AND account_id=?",
        (post_id, account_id),
    )
    if not post or post["status"] not in ("approved", "ready", "awaiting_approval"):
        return None
    if str(post["review_note"] or ""):
        return None

    latest = q1(
        """SELECT MAX(scheduled_at) last_slot FROM posts
            WHERE account_id=? AND id!=? AND status NOT IN ('failed','skipped')
              AND scheduled_at>?""",
        (account_id, post_id, now()),
    )
    last_slot = int(latest["last_slot"] or 0) if latest else 0
    horizon_days = max(30, (max(0, last_slot - now()) // 86400) + 14)
    horizon_days = min(365, int(horizon_days))
    rate = float(account.get("posts_per_day") or 6.0)
    from .content.strategy import next_slots

    earliest_retry = now() + max(0, int(min_delay_s))
    slots = next_slots(
        account_id, days=horizon_days, per_day=rate, ignore_post_ids={post_id},
    )
    slots = [slot for slot in slots if slot >= earliest_retry]
    if slots:
        scheduled_at = int(slots[0])
    else:
        # No safe slot was found in the horizon. A 24-hour backoff prevents a
        # two-minute retry loop; the next watchdog/planner pass can find a slot.
        scheduled_at = now() + 86400

    with tx() as conn:
        changed = conn.execute(
            """UPDATE posts SET status='approved', scheduled_at=?
                 WHERE id=? AND account_id=?
                   AND status IN ('approved','ready','awaiting_approval')
                   AND COALESCE(review_note,'')='' AND scheduled_at<=?""",
            (scheduled_at, post_id, account_id, now()),
        ).rowcount
    if changed != 1:
        return None

    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(str(account.get("timezone") or "UTC"))
    except Exception:
        tz = dt.timezone.utc
    local_slot = dt.datetime.fromtimestamp(scheduled_at, tz=tz).strftime("%Y-%m-%d %H:%M %Z")
    log_event(
        f"post {post_id} deferred to {local_slot}: {reason}",
        level="warn", scope="pipeline", account_id=account_id, post_id=post_id,
    )
    _sync_mongo("defer_publish")
    return scheduled_at


# ── stage: publish ──────────────────────────────────────────────────────────
def publish_post(post_id: int) -> bool:
    post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
    if not post:
        return False
    account = q1("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
    if not account:
        return False
    account = dict(account)
    account_id = int(account["id"])

    from .content import captions, strategy
    slides = jload(post["slides_json"], [])
    caption = str(post["caption"] or "")
    # A studio Reel arrives finished, with its own identity check at import. The text
    # checks below judge written posts, and "repairing" one would replace the game.
    studio_reel = studio.is_studio(post)
    if studio_reel and int(post["scheduled_at"] or 0) < now() - studio.LATE_S:
        studio.drop_late(account_id)
        return False
    duplicate = None if studio_reel else strategy.recent_duplicate_of(account_id, post_id)
    if duplicate:
        duplicate_id = int(duplicate["id"])
        reason = f"Held as a repeat of post {duplicate_id}; revise the story or skip this copy."
        ex("UPDATE posts SET status='skipped',review_note=?,error=? WHERE id=?",
           (reason, reason, post_id))
        _sync_mongo("skip_duplicate")
        log_event(reason, level="warn", scope="review", account_id=account_id, post_id=post_id)
        return False

    if not flags.dry_run() and post["format"] != "story" and not studio_reel:
        ig_sync = reconcile_instagram_state(account, force=False, max_age_s=30)
        hk_title = _norm_ig_hook(str(post["title"] or ""))
        hk_slide = _norm_ig_hook(
            str(slides[0].get("text") or "") if isinstance(slides, list) and slides else ""
        )
        known_hooks = ig_sync.get("hooks") or set()
        hook_pairs = ig_sync.get("hook_pairs") or []
        dup_live = any(
            _hook_matches_live(hk, phk, "")
            for hk in (hk_title, hk_slide)
            for phk in known_hooks
        ) or any(
            _hook_matches_live(hk, ig_hk, ig_pref)
            for hk in (hk_title, hk_slide)
            for ig_hk, ig_pref in hook_pairs
        )
        if dup_live:
            refreshed = q1("SELECT status FROM posts WHERE id=?", (post_id,))
            if not refreshed or refreshed["status"] in ("published", "skipped"):
                return False
            reason = "Already published on Instagram recently; duplicate prevented."
            ex("UPDATE posts SET status='skipped',review_note=?,error=?,publish_started_at=0 WHERE id=?",
               (reason, reason, post_id))
            _sync_mongo("skip_live_duplicate", wait=True)
            log_event(reason, level="warn", scope="pipeline", account_id=account_id, post_id=post_id)
            return False
    claim_flags = captions.content_review_flags(_visible_copy_text(slides, caption))
    review_note = str(post["review_note"] or "")
    source_claim_reviewed = (
        post["status"] == "approved"
        and review_note.startswith("Health or results wording needs a source check:")
    )
    if claim_flags and not source_claim_reviewed:
        note = review_note or (
            "Health or results wording needs a source check: " + ", ".join(claim_flags[:4])
        )
        ex("UPDATE posts SET status='awaiting_approval', review_note=? WHERE id=?",
           (note, post_id))
        log_event(f"publish held for post {post_id}: source check required for a health or results claim",
                  level="warn", scope="review", post_id=post_id)
        return False

    media = jload(post["media_json"], [])
    if not media or any(not pathlib.Path(str(m)).exists() for m in media):
        if studio_reel:
            studio.restore(post)
            return False
        ex("UPDATE posts SET status='planned', media_json='[]', gif_path='', error='' WHERE id=?", (post_id,))
        log_event(f"media missing on disk for post {post_id}; queued for re-render", level="warn", scope="pipeline", post_id=post_id)
        return False

    if post["format"] == "reel" and not studio_reel:
        from .content import virality
        issues = virality.editorial_issues(slides, caption)
        if issues:
            if _repair_or_skip_reel(dict(post), account) == "ok":
                return False  # freshly repaired -> 'planned' for render on next tick
            current_note = str(post["review_note"] or "")
            note = current_note or ("Content quality check: " + " ".join(issues[:3]))
            ex("UPDATE posts SET status='awaiting_approval', review_note=? WHERE id=?",
               (note, post_id))
            log_event(f"publish held for post {post_id}: {issues[0]}",
                      level="warn", scope="review", post_id=post_id)
            return False

    if account["status"] != "active":
        log_event(f"publish held for post {post_id}: account is {account['status']}",
                  level="warn", scope="pipeline", account_id=account_id)
        return False

    if not flags.dry_run():
        gaps = settings().is_production_ready()
        handle = str(account.get("handle") or "account")
        if (account.get("adapter") or "graph") != "graph":
            gaps.append(f"@{handle} must use the official Graph adapter for live publishing.")
        if not account.get("ig_user_id") or not account.get("token_enc"):
            gaps.append(f"@{handle} needs a connected Instagram ID and saved token.")
        expires = int(account.get("token_expires_at") or 0)
        if expires == 0:
            gaps.append(f"@{handle} token expiry is unknown; reconnect the account.")
        elif expires != -1 and expires <= now() + 7 * 86400:
            gaps.append(f"@{handle} token expires within seven days; reconnect the account.")
        if gaps:
            reason = "publishing setup needs attention: " + " ".join(gaps)
            if not _defer_publish_post(post_id, account, reason, min_delay_s=86400):
                log_event(f"publish held for post {post_id}: {' '.join(gaps)}",
                          level="warn", scope="pipeline", account_id=account_id, post_id=post_id)
            return False

    ok, reason = check(account_id, "publish")
    if not ok:
        if not reason.startswith("system paused"):
            _defer_publish_post(post_id, account, reason)
        else:
            log_event(f"publish held for post {post_id}: {reason}", scope="pipeline",
                      account_id=account_id, post_id=post_id)
        return False

    with tx() as conn:
        claimed = conn.execute(
            """UPDATE posts SET status='publishing', publish_started_at=?
                 WHERE id=? AND status IN ('approved','ready','awaiting_approval')""",
            (now(), post_id),
        )
        claim_ok = claimed.rowcount == 1
    if not claim_ok:
        log_event(
            f"publish skipped for post {post_id}; another worker already claimed it",
            level="debug", scope="pipeline", post_id=post_id,
        )
        return False

    try:
        adapter = for_account(dict(account))
        remaining = adapter.remaining_publish_quota()
        if remaining == 0:
            ex("UPDATE posts SET status='approved' WHERE id=?", (post_id,))
            log_event("Instagram daily publish quota exhausted; holding",
                      level="warn", scope="pipeline")
            return False

        choice = audio.AudioChoice.from_json(jload(post["audio_json"], {}))
        caps = effective_capabilities(dict(account))

        attach_audio_id = ""
        if choice.source == "ig_audio":
            is_mock_id = str(choice.audio_id).startswith("mock_")
            if not flags.dry_run() and is_mock_id:
                # Never ship a dry-run mock_* id to Meta; fetch real live audio if unbaked.
                if not choice.baked_music and caps.get("trending_audio", False):
                    fresh_choice = audio.choose(
                        dict(account), topic=post["topic"], adapter=adapter,
                        has_voiceover=settings().voiceover_enabled,
                    )
                    if (
                        fresh_choice.source == "ig_audio"
                        and fresh_choice.audio_id
                        and not str(fresh_choice.audio_id).startswith("mock_")
                    ):
                        attach_audio_id = fresh_choice.audio_id
                        choice.audio_volume = fresh_choice.audio_volume
                        choice.video_volume = fresh_choice.video_volume
            elif not (not flags.dry_run() and choice.baked_music):
                attach_audio_id = choice.audio_id

        song = studio.choose_song(post, account, adapter) if studio_reel else None
        if song:
            choice = audio.AudioChoice.from_json(song)
            attach_audio_id = choice.audio_id

        latest_m = q1(
            "SELECT followers FROM account_metrics WHERE account_id=? ORDER BY captured_at DESC LIMIT 1",
            (account_id,),
        )
        known_followers = int(latest_m["followers"] or 0) if latest_m else 0
        cover_file = ""
        if str(post["format"]) == "reel" and media:
            cover_p = reel_cover_path(media[0])
            if cover_p.exists():
                cover_file = str(cover_p)
        spec = MediaSpec(
            format=post["format"],
            files=[song["file"]] if song else media,
            cover_file=cover_file or None,
            caption=post["caption"],
            share_to_feed=True,
            # Only Instagram-hosted audio goes on the container; a local or pre-baked
            # track is already mixed into the file.
            audio_id=attach_audio_id,
            audio_volume=choice.audio_volume,
            video_volume=choice.video_volume,
            trial=(
                bool(post["is_trial"])
                and caps.get("trial_reels", False)
                and known_followers >= 1000
            ),
            # Cadence draws every frame itself, so this is simply true. Studio
            # games are drawn by a physics program with no AI model involved.
            is_ai_generated=not studio_reel,
        )
        try:
            result = adapter.publish(spec)
        except AuthError:
            raise
        except PublishError as exc:
            if not song or exc.code == "publish_uncertain":
                raise
            # A song can be withdrawn between choosing and publishing. The Reel still goes out, with its own soundtrack.
            log_event(f"could not use “{choice.title}” ({exc}); publishing with the game's own sound",
                      level="warn", scope="studio", account_id=account_id, post_id=post_id)
            song, spec.audio_id, spec.files = None, "", media
            result = adapter.publish(spec)
        if song:
            ex("UPDATE posts SET audio_json=? WHERE id=?", (jdump({k: v for k, v in song.items() if k != "file"}), post_id))
    except AuthError as exc:
        ex("UPDATE accounts SET status='error', last_error=? WHERE id=?",
           (str(exc)[:300], account_id))
        _fail(post_id, str(exc), retryable=False, retry_status="approved")
        return False
    except PublishError as exc:
        if exc.code == "publish_uncertain":
            _mark_publish_uncertain(post_id, str(exc))
            return False
        _fail(post_id, str(exc), retryable=exc.retryable, retry_status="approved")
        note_failure(account_id, "publish", str(exc)[:120], code=exc.code)
        return False
    except Exception as exc:
        _fail(post_id, f"unexpected: {exc}\n{traceback.format_exc()[:300]}",
              retryable=True, retry_status="approved")
        return False

    record(account_id, "publish", ok=True, detail=post["format"])
    if spec.audio_id:
        audio.mark_track_used(account_id, spec.audio_id)
    ex(
        """UPDATE posts SET status='published', published_at=?, ig_media_id=?,
               permalink=?, error='', review_note='', publish_started_at=0 WHERE id=?""",
        (now(), result.media_id, result.permalink, post_id),
    )
    invalidate_ig_sync_cache(account_id)
    _sync_mongo("publish", wait=True)
    log_event(f"published post {post_id} → {result.permalink or result.media_id}",
              scope="pipeline", account_id=account_id)
    if post["format"] == "reel":
        try:
            from . import facebook
            facebook.queue_for_post(dict(post), account)
        except Exception as exc:
            # A Page copy is separate from the confirmed Instagram publish.
            log_event(f"Facebook cross-post could not be queued: {type(exc).__name__}",
                      level="warn", scope="facebook", account_id=account_id, post_id=post_id)
    if post["format"] == "reel" and (bool(account["autopilot"]) or flags.autopilot()):
        _queue_reel_story_teaser(dict(account), dict(post))
    return True


def _queue_reel_story_teaser(account: dict[str, Any], reel_post: dict[str, Any]) -> None:
    """Schedule one clear, account-linked Story 45m after a Reel goes live."""
    try:
        account_id = int(account["id"])
        reel_id = int(reel_post.get("id") or 0)
        if reel_id <= 0:
            return
        if float(account.get("posts_per_day") or 1.0) < 2.0:
            return
        if not effective_capabilities(account).get("publish_story"):
            return
        pace = q1(
            """SELECT COUNT(*) n FROM posts WHERE account_id=? AND format='story'
                 AND status IN ('planned','rendering','ready','awaiting_approval',
                                'approved','publishing','published')
                 AND (published_at > ? OR scheduled_at BETWEEN ? AND ?)""",
            (account_id, now() - 86400, now(), now() + 86400),
        )
        if int(pace["n"] or 0) >= 1:
            return
        recent = q1(
            """SELECT 1 FROM posts
                WHERE account_id=? AND format='story'
                  AND status IN ('planned','approved','publishing','published')
                  AND (published_at > ? OR scheduled_at > ?)
                LIMIT 1""",
            (account_id, now() - 8 * 3600, now() - 2 * 3600),
        )
        if recent:
            return
        brand = brand_for(account)
        topic = str(reel_post.get("topic") or "general")
        kw = str(reel_post.get("cta_keyword") or "").strip()
        headline = str(reel_post.get("title") or "New Reel just dropped").strip()[:110]
        handle = str(account.get("handle") or brand.handle or "").strip().lstrip("@")
        profile = f"@{handle}" if handle else "your profile"
        support = f"Open {profile}'s profile and tap this Reel."
        story_slides = [{
            "type": "cover", "text": headline, "support": support,
            "keyword": kw,
        }]
        story_title = f"Story: {headline}"[:180]
        fingerprint = story_content_fingerprint(story_title, story_slides, kw)
        if not fingerprint:
            return
        existing = q1(
            "SELECT id FROM posts WHERE account_id=? AND format='story' "
            "AND (source_post_id=? OR story_fp=?) LIMIT 1",
            (account_id, reel_id, fingerprint),
        )
        if existing:
            log_event(
                f"skipped duplicate Story teaser for Reel {reel_id} (existing Story {existing['id']})",
                scope="pipeline", account_id=account_id,
            )
            return
        from .content import anim_worlds
        reel_slides = jload(reel_post.get("slides_json"), [])
        reel_open = anim_worlds.scene_broll_files(
            topic, reel_slides if isinstance(reel_slides, list) else [],
            seed_key=f"reel{reel_id}",
        )[:1]
        frame = render_image.render_story_frame(
            headline, brand, topic, keyword=kw, support=support,
            visual_seed=f"story-{reel_id}-{topic}",
            exclude_photos=reel_open,
        )
        ex(
            """INSERT INTO posts(account_id,article_id,format,topic,hook_style,title,
                   caption,slides_json,media_json,cta_keyword,status,scheduled_at,created_at,
                   story_fp,source_post_id)
               VALUES(?,?,'story',?,'story_teaser',?,?,?,?,?,'approved',?,?,?,?)""",
            (
                account_id,
                reel_post.get("article_id"),
                topic,
                story_title,
                "",
                jdump(story_slides),
                jdump([frame]),
                kw,
                now() + 2700,
                now(),
                fingerprint,
                reel_id,
            ),
        )
        _sync_mongo("queue_story")
        log_event(f"queued companion IG Story teaser for Reel {reel_id}", scope="pipeline", account_id=account_id)
    except Exception as exc:
        log_event(f"story teaser skipped: {exc}", level="warn", scope="pipeline")


def job_publish(limit: int = 2) -> dict[str, Any]:
    if flags.paused():
        return {"published": 0, "paused": True}
    rows = q(
        """SELECT id FROM posts
            WHERE status='approved' AND scheduled_at <= ?
              AND account_id IN (SELECT id FROM accounts WHERE status='active')
            ORDER BY scheduled_at ASC LIMIT ?""",
        (now(), limit),
    )
    published = sum(1 for r in rows if publish_post(int(r["id"])))
    return {"published": published}


def job_facebook_crosspost(limit: int = 1) -> dict[str, int]:
    """Publish eligible Reels to linked Facebook Pages in a separate worker."""
    from . import facebook

    return facebook.process_due(limit=limit)


def job_token_health(limit: int = 10) -> dict[str, int]:
    """Resolve unchecked Graph-token expiry using Meta's token debugger.

    Meta returns ``expires_at=0`` for a valid token that does not expire. Store
    that confirmed state as -1; zero remains the distinct unchecked state used
    by older bootstrapped accounts.
    """
    cfg = settings()
    if not cfg.meta_app_id or not cfg.meta_app_secret:
        return {"checked": 0, "updated": 0}

    rows = q(
        """SELECT id, handle, token_enc FROM accounts
            WHERE status='active' AND adapter='graph' AND COALESCE(token_enc,'')!=''
              AND COALESCE(token_expires_at,0)=0
            ORDER BY id LIMIT ?""",
        (max(1, min(100, int(limit))),),
    )
    checked = updated = 0
    from .instagram import onboard

    for row in rows:
        token = decrypt(str(row["token_enc"] or ""))
        if not token:
            continue
        checked += 1
        try:
            inspected = onboard.inspect_token(token)
        except Exception as exc:
            log_event(f"token health check failed for @{row['handle']}: {exc}",
                      level="warn", scope="auth", account_id=int(row["id"]))
            continue
        if inspected.error or inspected.missing or not inspected.app_matches:
            detail = inspected.error or (
                "token is missing required Graph permissions: "
                + ", ".join(inspected.missing[:4])
            )
            log_event(f"token health check could not clear @{row['handle']}: {detail}",
                      level="warn", scope="auth", account_id=int(row["id"]))
            continue
        expiry = inspected.expires_at if inspected.expires_at > 0 else -1
        ex("UPDATE accounts SET token_expires_at=? WHERE id=? AND token_expires_at=0",
           (expiry, int(row["id"])))
        updated += 1
        log_event(
            f"verified @{row['handle']} Graph token; "
            + (f"expires at {expiry}" if expiry > 0 else "Meta confirms it does not expire"),
            scope="auth", account_id=int(row["id"]),
        )
    return {"checked": checked, "updated": updated}


# How late a post may be before the watchdog treats it as stranded rather
# than merely delayed. 30 minutes avoids stranding slots as "2h ago".
OVERDUE_GRACE_S = 30 * 60


def job_watchdog() -> dict[str, Any]:
    """Catch work that has fallen out of the pipeline and put it back.

    Every stage moves a post forward, but nothing was watching for posts that
    stop moving. A slot passes while the renderer is busy, or a publish is
    held by a rate limit, and the post simply sits at its stale timestamp —
    permanently behind the queue, never picked up again. Eleven such posts had
    piled up before this existed, which is what "it stopped" actually was.

    Three recoveries, all idempotent:

      stale planned     → re-slotted to the next free slot, so it renders
      stale approved    → published now if the rate limiter allows, else
                          re-slotted rather than left in the past
      stuck rendering   → released back to 'planned' (a crash mid-render
                          leaves this status with no job polling it)
      stuck publishing  → held for Instagram confirmation; auto-retry could
                          duplicate a post that reached Instagram before a crash
    """
    from .content.strategy import next_slots

    report = {"reslotted": 0, "released": 0, "stranded": 0, "repaired": 0,
              "publish_uncertain": 0}
    cutoff = now() - OVERDUE_GRACE_S

    for account in active_accounts():
        account_id = int(account["id"])
        rate = float(account["posts_per_day"] or 6.0)
        games = bool(studio.studio_id(account))
        if games:
            studio.drop_late(account_id)

        # Auto-heal legacy or over-flagged awaiting_approval / review_note posts on autopilot
        if not games and (bool(account.get("autopilot")) or flags.autopilot()):
            held_rows = q(
                """SELECT * FROM posts
                    WHERE account_id=? AND format='reel'
                      AND (status='awaiting_approval' OR (status='planned' AND COALESCE(review_note,'')!=''))""",
                (account_id,),
            )
            for hrow in held_rows:
                if _repair_or_skip_reel(dict(hrow), dict(account)) in ("ok", "skipped"):
                    report["repaired"] += 1

        # A render that died leaves 'rendering' behind, which no job polls.
        released = q(
            """SELECT id FROM posts
                WHERE account_id=? AND status='rendering' AND (
                    (render_started_at>0 AND render_started_at < ?)
                    OR (render_started_at=0 AND
                        (created_at < ? OR scheduled_at < ?))
                )""",
            (account_id, now() - OVERDUE_GRACE_S,
             now() - OVERDUE_GRACE_S, cutoff),
        )
        for row in released:
            ex("UPDATE posts SET status='planned', media_json='[]', render_started_at=0 WHERE id=?",
               (int(row["id"]),))
            report["released"] += 1

        uncertain = q(
            """SELECT id FROM posts
                WHERE account_id=? AND status='publishing'
                  AND ((publish_started_at>0 AND publish_started_at < ?)
                       OR (publish_started_at=0 AND scheduled_at < ?))""",
            (account_id, now() - OVERDUE_GRACE_S, cutoff),
        )
        for row in uncertain:
            post_id = int(row["id"])
            message = (
                "PUBLISH_UNCERTAIN: The worker stopped during publish. Check Instagram; "
                "retry only after confirming this post is absent."
            )
            with tx() as conn:
                changed = conn.execute(
                    """UPDATE posts SET status='failed', error=?, review_note=?,
                              publish_started_at=0 WHERE id=? AND status='publishing'""",
                    (message, message, post_id),
                ).rowcount
            if not changed:
                continue
            report["publish_uncertain"] += 1
            log_event(
                f"post {post_id} stopped during publish; held for an Instagram check before retry",
                level="error", scope="watchdog", account_id=account_id, post_id=post_id,
            )

        overdue = q(
            """SELECT id, status FROM posts
                WHERE account_id=? AND scheduled_at < ?
                  AND status IN ('planned','ready','awaiting_approval','approved')
                ORDER BY scheduled_at ASC""",
            (account_id, cutoff),
        )
        if not overdue or games:     # a game Reel belongs to its day; it goes out late or not at all
            continue

        # Give them fresh slots ahead of the queue rather than letting them
        # compete with each other at timestamps that have already gone.
        fresh = next_slots(account_id, days=3, per_day=rate,
                           ignore_post_ids={int(r["id"]) for r in overdue})
        if not fresh:
            report["stranded"] += len(overdue)
            log_event(
                f"watchdog: {len(overdue)} overdue post(s) for @{account['handle']} "
                "but no free slots — check posts_per_day and the rate limits",
                level="warn", scope="watchdog", account_id=account_id,
            )
            continue

        for row, slot in zip(overdue, fresh):
            ex("UPDATE posts SET scheduled_at=? WHERE id=?", (slot, int(row["id"])))
            report["reslotted"] += 1

        missed = len(overdue) - len(fresh)
        if missed > 0:
            report["stranded"] += missed

        log_event(
            f"watchdog recovered {min(len(overdue), len(fresh))} overdue post(s) "
            f"for @{account['handle']}",
            level="warn", scope="watchdog", account_id=account_id,
        )

    return report


# ── stage: measure ──────────────────────────────────────────────────────────
def job_measure(limit: int = 25) -> dict[str, Any]:
    captured = 0
    for account in active_accounts():
        account_id = int(account["id"])
        try:
            adapter = for_account(account)
        except Exception as exc:
            log_event(f"adapter unavailable for @{account['handle']}: {exc}",
                      level="warn", scope="pipeline")
            continue

        rows = q(
            """SELECT id, ig_media_id FROM posts
                WHERE account_id=? AND status='published' AND ig_media_id != ''
                  AND published_at > ? AND published_at < ?
                ORDER BY published_at DESC LIMIT ?""",
            (account_id, now() - 30 * 86400, now() - 1800, limit),
        )
        for row in rows:
            try:
                ins = adapter.insights(row["ig_media_id"])
            except Exception:
                continue
            ex(
                """INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,
                       comments,saves,shares,plays,views_available,watch_s,follows,
                       profile_taps,replays,skip_rate)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row["id"], now(), ins.reach, ins.impressions, ins.likes,
                 ins.comments, ins.saves, ins.shares, ins.plays,
                 int(ins.views_available), ins.watch_s,
                 ins.follows, ins.profile_taps, ins.replays, ins.skip_rate),
            )
            captured += 1

        try:
            stats = adapter.profile()
            ex(
                """INSERT INTO account_metrics(account_id,captured_at,followers,
                       following,media_count,reach_28d) VALUES(?,?,?,?,?,?)""",
                (account_id, now(), stats.followers, stats.following,
                 stats.media_count, stats.reach_28d),
            )
        except Exception:
            pass

    return {"captured": captured}


# ── stage: funnel & engagement ──────────────────────────────────────────────
def job_funnel() -> dict[str, Any]:
    totals = {"seen": 0, "sent": 0}
    for account in active_accounts():
        if studio.studio_id(account):
            continue             # no book messages to people playing a game
        try:
            res = dm.scan_and_fulfil(account)
            totals["seen"] += res["seen"]
            totals["sent"] += res["sent"]
        except Exception as exc:
            log_event(f"funnel failed for @{account['handle']}: {exc}",
                      level="error", scope="pipeline")
    return totals


def job_triage() -> dict[str, Any]:
    totals = {"classified": 0, "replied": 0, "flagged": 0}
    for account in active_accounts():
        if studio.studio_id(account):
            continue             # the stock replies are written for blog readers
        try:
            res = engage.triage(account)
            for k in totals:
                totals[k] += res.get(k, 0)
        except Exception as exc:
            log_event(f"triage failed for @{account['handle']}: {exc}",
                      level="error", scope="pipeline")
    return totals


# ── stage: learn & housekeeping ─────────────────────────────────────────────
def job_learn() -> dict[str, Any]:
    total = sum(learn_arms(int(a["id"])) for a in active_accounts())
    return {"learned": total}


def job_recycle() -> dict[str, Any]:
    """Re-cut proven old posts into new formats."""
    created = 0
    for account in active_accounts():
        try:
            created += recycle_winners(int(account["id"]), brand_for(account), limit=2)
        except Exception as exc:
            log_event(f"recycle failed for @{account['handle']}: {exc}",
                      level="error", scope="pipeline")
    return {"recycled": created}


def job_audio() -> dict[str, Any]:
    """Keep the trending-audio cache warm so a render never waits on a search."""
    try:
        if len(audio.load_local_library()) < 3 and not flags.dry_run():
            audio.sync_free_viral_tracks()
    except Exception:
        pass
    cached = 0
    for account in active_accounts():
        if not int(account.get("use_trending_audio", 1) or 0):
            continue
        adapter = _safe_adapter(dict(account))
        if adapter is None:
            continue
        try:
            cached += audio.refresh_trending(dict(account), adapter)
        except Exception as exc:
            log_event(f"audio refresh failed for @{account['handle']}: {exc}",
                      level="warn", scope="pipeline")
    return {"tracks_cached": cached}


def job_backup() -> dict[str, Any]:
    """Daily snapshot of the database."""
    from . import backup

    return backup.run()


def job_housekeeping() -> dict[str, Any]:
    removed = render_video.cleanup_media(keep_days=21)
    reclaim()
    try:
        from .db import connect

        connect().execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except Exception:
        pass
    return {"media_removed": removed}


def job_ads_plan() -> dict[str, Any]:
    """Ensure blog-first + book-sales ad funnels exist for active accounts with ads configured."""
    from .ads import planner

    if flags.paused():
        return {"ads_created": 0, "paused": True}
    planned = 0
    for account in active_accounts():
        if not planner.get_ad_account(account["id"]):
            continue
        try:
            res = planner.plan_funnel_campaigns(account["id"], render_media=False)
            planned += int(res.get("ads_created", 0))
        except Exception as exc:
            log_event(f"ads plan failed for @{account['handle']}: {exc}",
                      level="warn", scope="ads")
    return {"ads_created": planned}


def job_ads_sync() -> dict[str, Any]:
    """Pull paid-ad insights & reconcile local conversions."""
    from .ads import optimizer, planner

    synced = 0
    for account in active_accounts():
        if not planner.get_ad_account(account["id"]):
            continue
        try:
            res = optimizer.sync_ad_metrics(account["id"])
            synced += int(res.get("synced", 0))
        except Exception as exc:
            log_event(f"ads sync failed for @{account['handle']}: {exc}",
                      level="warn", scope="ads")
    return {"ads_synced": synced}


def job_ads_optimize() -> dict[str, Any]:
    """Run autonomous stop-loss, learning guard, scale & fatigue rotation."""
    from .ads import optimizer, planner

    decisions = 0
    for account in active_accounts():
        if not planner.get_ad_account(account["id"]):
            continue
        try:
            res = optimizer.evaluate_and_optimize(account["id"])
            decisions += len(res.get("decisions", []))
        except Exception as exc:
            log_event(f"ads optimize failed for @{account['handle']}: {exc}",
                      level="warn", scope="ads")
    return {"decisions": decisions}


# ── one full cycle, for the CLI and the smoke test ──────────────────────────
def run_once(account_id: int | None = None, *, verbose: bool = True) -> dict[str, Any]:
    started = time.time()
    report: dict[str, Any] = {}
    stages = [
        ("ingest", job_ingest), ("audio", job_audio), ("plan", job_plan),
        ("render", job_render), ("publish", job_publish), ("measure", job_measure),
        ("funnel", job_funnel), ("triage", job_triage), ("learn", job_learn),
        ("recycle", job_recycle),
        ("ads_sync", job_ads_sync), ("ads_opt", job_ads_optimize),
        ("backup", job_backup),
    ]
    for name, fn in stages:
        try:
            report[name] = fn()
        except Exception as exc:
            report[name] = {"error": str(exc)}
            log_event(f"stage {name} crashed: {exc}", level="error", scope="pipeline")
        if verbose:
            print(f"  {name:<9} {report[name]}")
    report["elapsed_s"] = round(time.time() - started, 1)
    return report
