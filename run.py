#!/usr/bin/env python3
"""Cadence entrypoint and CLI.

  python run.py serve                  start the dashboard + scheduler
  python run.py setup                  interactive first-run setup
  python run.py seed-blog <url>        create an account pre-tuned for a blog
  python run.py connect <token>        connect Instagram from one token (--probe to test only)
  python run.py sync-catalog [handle]  re-scan blog + Selar storefront books
  python run.py sync-music             download curated royalty-free Reel beats into data/music
  python run.py fetch-scenes           grow the licensed scene pool (--topic X --count N [--video|--coverr])
  python run.py import-scenes          import downloaded files (--topic X --from DIR --source unsplash)
  python run.py dm-rules               show the comment-to-DM rules (--rebuild to refresh their links)
  python run.py generate-reels <N>     queue N unique non-duplicate Reels (e.g. 15/day)
  python run.py generate-carousels <N> queue N unique editorial Carousels
  python run.py report [handle]        print executive Pitch & Results summary (--save)
  python run.py render-gif <post_id>   render HyperFrames Reel MP4 + palette GIF
  python run.py ads-plan [handle]      plan blog-first + book-sales ad funnel
  python run.py ads-optimize [handle]  sync ad insights & run autonomous optimizer
  python run.py ads-status [handle]    show ad campaigns, audiences & spend status
  python run.py once                   run one full pipeline cycle and exit
  python run.py doctor                 check the environment
  python run.py test                   run all offline verification suites
  python run.py backup                 snapshot the database now
  python run.py status                 what works, what's missing, what blocks going live
  python run.py style                  show or set the palette and layout
  python run.py preview <id>           render one post and show where the files went
  python run.py rerender               remake posts whose opening frame is too dark (--check, --limit N)
  python run.py reach-audit            is reach restricted, or is it the creative? (--limit N)
"""
from __future__ import annotations

import re
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

# Windows consoles default to cp1252, which cannot encode the arrows and
# dashes used below. Degrade gracefully rather than crashing a setup run.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

from cadence.config import settings            # noqa: E402
from cadence.db import ex, init_db, jdump, now, q, q1  # noqa: E402


def cmd_serve() -> int:
    import uvicorn

    init_db()
    s = settings()
    mode = "DRY RUN" if s.dry_run else "LIVE"
    print(f"\n  Cadence — {mode}")
    print(f"  dashboard   http://{s.host}:{s.port}")
    print(f"  public url  {s.public_url}")
    print(f"  database    {s.db_file}")
    gaps = s.is_production_ready()
    if gaps:
        print(f"\n  {len(gaps)} thing(s) to sort before going live:")
        for g in gaps:
            print(f"    · {g}")
    print()

    uvicorn.run(
        "cadence.api.app:app",
        host=s.host,
        port=s.port,
        workers=1,          # one worker: the scheduler must not run in duplicate
        log_level="warning",
        access_log=False,
        loop="asyncio",
    )
    return 0


def cmd_doctor() -> int:
    from cadence import llm, memory
    from cadence.content import render_hyperframes, voiceover
    from cadence.content.brand import fonts_available
    from cadence.content.render_video import ffmpeg_available

    init_db()
    s = settings()
    ok = True

    def line(label: str, good: bool, detail: str = "") -> None:
        nonlocal ok
        mark = "ok  " if good else "FAIL"
        if not good:
            ok = False
        print(f"  [{mark}] {label:<26} {detail}")

    print("\n  Environment\n")
    line("python", sys.version_info >= (3, 10), sys.version.split()[0])
    line("ffmpeg", ffmpeg_available(), s.ffmpeg_bin)
    fonts = fonts_available()
    line("fonts", bool(fonts.get("bold")),
         pathlib.Path(fonts["bold"]).name if fonts.get("bold") else "falling back to bitmap default")
    line("database", s.db_file.exists() or True, str(s.db_file))
    line("media dir", s.media_path.exists(), str(s.media_path))

    print("\n  Configuration\n")
    line("secret key", bool(s.secret_key), "set" if s.secret_key else "using host-derived fallback")
    line("public url", not s.public_url.startswith("http://localhost"),
         s.public_url + ("  <- Instagram cannot fetch media from localhost"
                         if s.public_url.startswith("http://localhost") else ""))
    line("meta app", bool(s.meta_app_id and s.meta_app_secret),
         "configured" if s.meta_app_id else "unset — Graph adapter cannot publish")
    line("caption engine", True,
         f"{s.llm_provider}" + (" (live)" if llm.available() else " (templates)"))
    hf = render_hyperframes.health()
    if render_hyperframes.enabled():
        hf_via = "sidecar" if hf.get("sidecar") else ("local CLI + browser" if hf.get("local_ready") else "unavailable")
        print(f"  [info] hyperframes               active ({hf_via})")
    else:
        print("  [info] hyperframes               off — using builtin Pillow + ffmpeg")
    vo = voiceover.health()
    print(f"  [info] voiceover                 {'ready' if vo['ready'] else 'unavailable'} "
          f"(provider={vo['provider']}, edge_tts={vo['edge_tts']}, voice={vo['default_voice']})")
    print(f"  [info] dry run                   {s.dry_run}")
    print(f"  [info] autopilot                 {s.autopilot}")
    print(f"  [info] private adapter           {s.enable_private_adapter}")

    print("\n  Memory\n")
    snap = memory.snapshot()
    print(f"  [info] process                   {snap['rss_mb']} MB (ceiling {snap['ceiling_mb']} MB)")
    sysmem = snap.get("system") or {}
    if sysmem:
        print(f"  [info] host                      {sysmem.get('available_mb')} MB free "
              f"of {sysmem.get('total_mb')} MB, swap {sysmem.get('swap_used_mb')}/"
              f"{sysmem.get('swap_total_mb')} MB")
        if sysmem.get("total_mb", 0) < 1100 and sysmem.get("swap_total_mb", 0) < 256:
            print("  [warn] host has under 1 GB RAM and little swap — "
                  "run deploy/install.sh, which adds a 1 GB swapfile")

    from cadence.content import audio

    print("\n  Audio\n")
    local = audio.load_local_library()
    print(f"  [info] local tracks               {len(local)} in {audio.music_dir()}")
    if not local:
        print("         (fallback only — see cadence/assets/music/README.md)")
    print("  [info] trending audio            needs the Facebook Login auth path;")
    print("         Instagram Login cannot reach Meta's Audio API. See docs/MUSIC.md.")

    accounts = q("SELECT id,handle,status,adapter,use_trending_audio,trial_rate,"
                 "ig_user_id,token_enc FROM accounts")
    print(f"\n  Accounts ({len(accounts)})\n")
    for a in accounts:
        cached = q1(
            "SELECT COUNT(*) n FROM audio_tracks WHERE account_id=?", (a["id"],)
        )
        # `status` is Cadence's own flag and says nothing about credentials, so
        # on its own it reads "active" for an account that cannot publish at
        # all. Report what is actually stored.
        connected = bool(a["ig_user_id"] and a["token_enc"])
        state = (f"{a['status']} via {a['adapter']}" if connected
                 else f"NOT CONNECTED (no token) — python run.py connect <token>")
        bits = [
            state,
            f"audio={'on' if a['use_trending_audio'] else 'off'}"
            f" ({int(cached['n']) if cached else 0} cached)",
            f"trials={a['trial_rate'] * 100:.0f}%",
        ]
        print(f"  [info] @{a['handle']:<24} {' | '.join(bits)}")
    if not accounts:
        print("  [info] none yet — run: python run.py setup")

    print("\n  " + ("All green.\n" if ok else "Some checks failed; see above.\n"))
    return 0 if ok else 1


def cmd_once() -> int:
    from cadence.pipeline import run_once

    init_db()
    print("\n  Running one full cycle\n")
    report = run_once()
    print(f"\n  Done in {report['elapsed_s']}s\n")
    return 0


def cmd_seed_blog(url: str, handle: str = "") -> int:
    """Create an account wired to a blog, with brand, links and DM triggers."""
    from cadence.content import atomizer, ingest
    from cadence.content.brand import Brand
    from cadence.funnel import links as flinks

    init_db()
    handle = (handle or url.split("//")[-1].split(".")[0]).lstrip("@")[:30]

    existing = q1("SELECT id FROM accounts WHERE handle=?", (handle,))
    if existing:
        account_id = int(existing["id"])
        print(f"  Using existing account @{handle} (#{account_id})")
    else:
        brand = Brand(name=handle.replace("-", " ").title(), handle=handle)
        # In DRY_RUN there is nothing to connect to, and the whole point is to
        # watch the pipeline run end to end before you add credentials — so the
        # account starts active against the mock adapter. In live mode it stays
        # a draft until Instagram verifies it.
        status = "active" if settings().dry_run else "draft"
        account_id = ex(
            """INSERT INTO accounts(handle,display_name,adapter,timezone,posts_per_day,
                   brand_json,status,created_at)
               VALUES(?,?,'graph','UTC',1.5,?,?,?)""",
            (handle, brand.name, jdump(brand.to_json()), status, now()),
        )
        print(f"  Created account @{handle} (#{account_id}) — status: {status}")

    print(f"  Reading {url} …")
    source_id = ingest.add_source(account_id, url, label="blog")
    source = dict(q1("SELECT * FROM sources WHERE id=?", (source_id,)))  # type: ignore[arg-type]
    first = ingest.poll_source(source)
    print(f"    first page: +{first.get('added', 0)} articles")
    back = ingest.backfill_source(source, max_pages=6)
    print(f"    archive:    +{back} articles")

    print("  Breaking articles into content pieces …")
    created = atomizer.atomise_pending(account_id, limit=200)
    stats = atomizer.library_stats(account_id)
    print(f"    {created} pieces from {stats['articles']} articles")
    for k in stats["by_kind"]:
        print(f"      {k['kind']:<10} {k['n']:>4}  (avg quality {k['avg_q']:.2f})")

    # Lift all offers the blog & its Selar storefront sell into bio links + DM triggers.
    res = ingest.sync_account_catalog(account_id, blog_url=url)
    products = res["products"]
    if products:
        print(f"  Found {len(products)} book(s)/guide(s) across blog & storefront "
              f"→ {res['links_made']} bio link(s), {res['rules_made']} DM trigger(s)")
        for p in products:
            price = f" ${p['price']:.2f}" if p.get("price") else ""
            topics_s = ",".join(p.get("topics") or [])
            print(f"      {(p.get('label') or p['url'])[:54]}{price}  [{topics_s}]")
    else:
        print("  No digital products detected — add links by hand in the dashboard.")

    print(f"\n  Bio page:  {flinks.bio_url(handle)}")
    print(f"  Webhook:   {settings().public_url.rstrip('/')}/c/"
          f"{flinks.conversion_token(account_id)}")
    print("\n  Next: python run.py serve, then connect Instagram in Settings.\n")
    return 0


def cmd_setup() -> int:
    init_db()
    print("\n  Cadence setup\n")
    url = input("  Blog or RSS URL: ").strip()
    if not url:
        print("  Need a URL.")
        return 1
    handle = input("  Instagram handle (no @): ").strip()
    rc = cmd_seed_blog(url, handle)
    if rc == 0:
        acct = q1("SELECT id FROM accounts WHERE handle=?", (handle.lstrip("@"),))
        if acct and input("  Plan 3 days of posts now? [Y/n] ").strip().lower() != "n":
            from cadence.content.brand import Brand
            from cadence.content.strategy import plan_ahead
            from cadence.db import jload

            row = dict(q1("SELECT * FROM accounts WHERE id=?", (acct["id"],)))  # type: ignore[arg-type]
            brand = Brand.from_json(jload(row["brand_json"], {}))
            n = plan_ahead(int(acct["id"]), brand, days=3)
            print(f"  Queued {n} posts.\n")
    return rc


def cmd_preview(post_id: int) -> int:
    from cadence.db import jload
    from cadence.pipeline import render_post

    init_db()
    print(f"\n  Rendering post {post_id} …")
    ok = render_post(post_id)
    row = q1("SELECT status,error,media_json,caption FROM posts WHERE id=?", (post_id,))
    if not row:
        print("  No such post.\n")
        return 1
    print(f"  status: {row['status']}")
    if row["error"]:
        print(f"  error:  {row['error']}")
    for m in jload(row["media_json"], []):
        print(f"    {m}")
    print(f"\n  Caption:\n{'-' * 60}\n{row['caption']}\n{'-' * 60}\n")
    return 0 if ok else 1


def _opener_luma(media_first: str) -> float | None:
    """Mean luminance of what a viewer sees first, or None if it cannot be read."""
    import io
    import os
    import subprocess

    if not media_first or not os.path.exists(media_first):
        return None
    try:
        from PIL import Image, ImageStat

        if media_first.lower().endswith(".mp4"):
            from cadence.config import settings as _s
            pr = subprocess.run(
                [_s().ffmpeg_bin, "-v", "error", "-ss", "0.04", "-i", media_first,
                 "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                capture_output=True, timeout=90,
            )
            if not pr.stdout:
                return None
            img = Image.open(io.BytesIO(pr.stdout))
        else:
            img = Image.open(media_first)
        return round(ImageStat.Stat(img.convert("L")).mean[0], 1)
    except Exception:
        return None


def cmd_rewrite_queue(limit: int = 0, *, check_only: bool = False) -> int:
    """Rewrite queued Reels whose script was stitched before the model existed.

    Pushing the scriptwriter does not touch work already in the queue. Those
    posts carry finished slides, so nothing re-crafts them: they sit there and
    publish with the opening they were born with. That is how a card reading
    "Whether you are adjusting your nutrition or ramping up your daily
    activity." - a subordinate clause with no main clause - reached the queue
    approved at 91%.

    The editorial gate is not the test here. The queue's openings pass it and
    are still flat, because "Can drinking more water cure acne?" is a question
    anyone could ask and no one stops scrolling for. So this does not look for
    broken posts; it looks for posts the model never wrote, and offers each one
    to it.

    A post is replaced only when the model returns a script that passes the
    gate and does not collide with another post's story. When it declines, or
    writes something no better, the post is left exactly as it is - this can
    improve the queue, never degrade it.
    """
    from cadence.db import ex, jdump, jload, q, q1, rows_to_dicts
    from cadence.content import captions, hashtags, story, strategy, virality
    from cadence.pipeline import brand_for

    rows = rows_to_dicts(q(
        """SELECT * FROM posts WHERE format='reel'
               AND status NOT IN ('published','failed','skipped')
           ORDER BY id ASC"""))
    stale = []
    for post in rows:
        slides = jload(post.get("slides_json"), [])
        if slides and not any(s.get("written_by") == "llm" for s in slides):
            stale.append(post)
    if limit > 0:
        stale = stale[:limit]

    if not stale:
        print("  Every queued Reel already has a written script.")
        return 0
    print(f"  {len(stale)} queued Reel(s) still carry a stitched script.")
    if check_only:
        for post in stale:
            slides = jload(post.get("slides_json"), [])
            head = str((slides[0] or {}).get("text") or "")[:66] if slides else ""
            print(f"    #{post['id']}  {head}")
        return 0

    rewritten = left = 0
    for post in stale:
        post_id = int(post["id"])
        account_id = int(post["account_id"])
        # q1 hands back a sqlite3.Row, and brand_for wants a mapping.
        account_row = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
        account = dict(account_row) if account_row else None
        art_id = post.get("article_id")
        if not account or not art_id:
            left += 1
            continue
        art = q1("SELECT id, title, excerpt FROM articles WHERE id=?", (int(art_id),))
        atoms = rows_to_dicts(q(
            """SELECT * FROM atoms WHERE account_id=? AND article_id=?
               ORDER BY used_count ASC, quality DESC""",
            (account_id, int(art_id))))
        if not art or len(atoms) < 3:
            left += 1
            continue

        brand = brand_for(account)
        topic = str(post.get("topic") or "nutrition")
        product = brand.product_for_topic(topic)
        keyword = strategy._keyword_for(account_id, brand, topic, product)
        hook_style = str(post.get("hook_style") or "specificity")
        try:
            slides = story.craft_reel_story(
                topic=topic, article_title=str(art["title"] or ""),
                article_excerpt=str(art["excerpt"] or ""), atoms=atoms,
                product=product, keyword=keyword, seed_idx=post_id,
                hook_style=hook_style,
                avoid=strategy._recent_cover_lines(account_id),
            )
        except Exception as exc:
            print(f"    #{post_id} left alone: {exc}")
            left += 1
            continue

        # Only the model's work replaces anything. A template rebuild here
        # would churn the queue and change nothing the viewer would notice.
        if not slides or not any(s.get("written_by") == "llm" for s in slides):
            left += 1
            continue

        copy = captions.compose(
            brand=brand, topic=topic, hook_style=hook_style,
            headline=str(slides[0].get("text") or ""),
            points=[str(s.get("text") or "") for s in slides[1:] if s.get("text")],
            cta_keyword=keyword, product=product,
            avoid_tags=hashtags.recent_tags(account_id), seed=post_id,
        )
        caption = str(copy.get("caption") or post.get("caption") or "")
        if virality.editorial_issues(slides, caption):
            left += 1
            continue
        fp = strategy._story_fingerprint(slides, str(slides[0].get("text") or ""),
                                         topic, fmt="reel")
        if q1("SELECT id FROM posts WHERE account_id=? AND story_fp=? AND id!=?",
              (account_id, fp, post_id)):
            left += 1
            continue

        # Media goes with the script. The old file illustrates the old opening,
        # and leaving it would pair a new first line with the frame written for
        # the one it replaced.
        ex("""UPDATE posts SET slides_json=?, title=?, caption=?, hashtags_json=?,
                  media_json='[]', gif_path='', story_fp=?, review_note='',
                  error='', status='planned', render_started_at=0
              WHERE id=?""",
           (jdump(slides), str(slides[0].get("text") or "")[:180], caption,
            jdump(copy.get("hashtags") or []), fp, post_id))
        rewritten += 1
        print(f"    #{post_id} -> {str(slides[0].get('text') or '')[:62]}")

    print(f"\n  Rewrote {rewritten}, left {left} unchanged.")
    if rewritten:
        print("  They are back to 'planned' and will re-render before going out.")
    return 0


def cmd_rerender(limit: int = 0, *, check_only: bool = False) -> int:
    """Re-render posts whose media is too dark to read on a phone.

    Media rendered before the exposure fix keeps whatever the source
    photograph gave it, and the worst of those open near black. Nothing
    re-renders on its own — a post that already has media is done as far as
    the pipeline is concerned — so this walks the ones that are already
    rendered and remakes only those below the floor.

    Sequential, because the box renders one at a time and this should not
    behave differently. One post failing is logged and the rest continue.
    """
    from cadence.db import jload
    from cadence.pipeline import render_post

    # Deliberately lower than render_image.EXPOSURE_FLOOR, and not a typo for
    # it. The lift is gamma-clamped so the darkest sources come up short of the
    # floor on purpose — better dim than chalky — and a finished frame also
    # carries a scrim and type, so it never matches its source's brightness.
    # Detecting at the floor would therefore re-list posts that are already as
    # bright as they will ever get, and re-render them on every run forever.
    # 55 is where a frame stops being readable at arm's length outdoors.
    dark_opener = 55.0

    init_db()
    rows = q("""SELECT id, format, topic, media_json FROM posts
                 WHERE media_json IS NOT NULL AND media_json NOT IN ('', '[]')
                 ORDER BY id""")

    stale: list[tuple[int, str, float]] = []
    skipped = 0
    for row in rows:
        media = jload(row["media_json"], [])
        luma = _opener_luma(media[0] if media else "")
        if luma is None:
            skipped += 1
            continue
        if luma < dark_opener:
            stale.append((int(row["id"]), row["format"], luma))

    print(f"\n  {len(rows)} rendered post(s); {len(stale)} open below the "
          f"readable floor ({dark_opener:.0f}).")
    if skipped:
        print(f"  {skipped} could not be read and were left alone.")
    if not stale:
        print()
        return 0
    for pid, fmt, luma in stale:
        print(f"    {pid:5} {fmt:9} opens at {luma}")
    if check_only:
        print("\n  Nothing rendered — this was a check.\n")
        return 0

    if limit > 0:
        stale = stale[:limit]
    print(f"\n  Re-rendering {len(stale)} …\n")
    lifted = failed = 0
    for n, (pid, _fmt, before) in enumerate(stale, 1):
        print(f"  [{n}/{len(stale)}] post {pid}: was {before}", flush=True)
        try:
            render_post(pid)
        except Exception as exc:
            failed += 1
            print(f"      failed: {exc}", flush=True)
            continue
        row = q1("SELECT media_json FROM posts WHERE id=?", (pid,))
        media = jload(row["media_json"], []) if row else []
        after = _opener_luma(media[0] if media else "")
        if after is not None and after > before + 1:
            lifted += 1
        print(f"      now {after}", flush=True)
    print(f"\n  {lifted} brighter, {failed} failed.\n")
    return 1 if failed else 0


def cmd_backup() -> int:
    from cadence import backup

    init_db()
    res = backup.run(force=True)
    if res.get("ok"):
        print(f"\n  Saved {res['file']} ({res['size_kb']} KB)")
        print(f"  Restore with:\n    {backup.restore_hint()}\n")
        return 0
    print(f"\n  Backup failed: {res.get('error') or res.get('reason')}\n")
    return 1


def cmd_status() -> int:
    """What works, what is missing, and what blocks going live.

    Written to be read when you suspect something is missing, so it reports
    the gaps as loudly as the successes.
    """
    import shutil

    from cadence import flags
    from cadence.content import atomizer, audio
    from cadence.content.render_video import ffmpeg_available
    from cadence.db import q as dbq

    init_db()
    s = settings()
    blockers: list[str] = []
    warnings: list[str] = []

    def line(ok: bool | None, label: str, detail: str = "") -> None:
        mark = {True: " ok ", False: "GAP ", None: "info"}[ok]
        print(f"  [{mark}] {label:<30} {detail}")

    print("\n  ─── CONTENT ENGINE ───────────────────────────────────────────\n")
    arts = q1("SELECT COUNT(*) n FROM articles")["n"]
    lib = atomizer.library_stats(1) if q1("SELECT 1 FROM accounts") else {}
    line(bool(arts), "blog ingested", f"{arts} articles")
    line(bool(lib.get("atoms_total")), "content library",
         f"{lib.get('atoms_total', 0)} pieces · {lib.get('runway_days', 0)}d runway")
    line(ffmpeg_available(), "video renderer", "ffmpeg" if ffmpeg_available()
         else "MISSING — reels cannot render")
    from cadence.content import render_hyperframes as _hf, voiceover as _vo
    if _hf.enabled():
        hh = _hf.health()
        ok = bool(hh.get("reachable"))
        if hh.get("sidecar"):
            detail = "reachable (sidecar)"
        elif hh.get("local_ready"):
            detail = "ready (local CLI + browser)"
        else:
            detail = f"unreachable — falls back to builtin ({hh.get('error','')[:40]})"
        line(ok, "hyperframes renderer", detail)
        if not ok:
            warnings.append(
                f"CADENCE_RENDER_BACKEND={s.render_backend} but HyperFrames is unavailable; "
                "reels fall back to the builtin renderer."
            )
    else:
        line(None, "render backend", "builtin (Pillow + ffmpeg, no browser)")
    vh = _vo.health()
    line(vh["ready"] if vh["enabled"] else None, "voiceover narration",
         f"ready ({vh['provider']}, {vh['default_voice']})" if vh["ready"]
         else ("disabled" if not vh["enabled"] else "edge-tts/OpenAI key unavailable"))
    if not ffmpeg_available():
        blockers.append("ffmpeg is not installed; Reels cannot be rendered.")
    from cadence.content.brand import fonts_available
    f = fonts_available()
    line(bool(f.get("bold")), "fonts",
         pathlib.Path(f["bold"]).name if f.get("bold") else "bitmap fallback")

    print("\n  ─── INSTAGRAM ────────────────────────────────────────────────\n")
    accounts = dbq("SELECT * FROM accounts")
    if not accounts:
        line(False, "account", "none created")
        blockers.append("No Instagram account configured.")
    for a in accounts:
        connected = bool(a["ig_user_id"])
        line(connected, f"@{a['handle']}",
             "connected" if connected
             else "NOT CONNECTED — python run.py connect <token>")
        if not connected:
            blockers.append(f"@{a['handle']} has no Instagram credentials.")
    line(bool(s.meta_app_id and s.meta_app_secret), "Meta app",
         "configured" if s.meta_app_id else "META_APP_ID / META_APP_SECRET unset")
    if not (s.meta_app_id and s.meta_app_secret):
        blockers.append("No Meta app — the Graph adapter cannot publish.")
    line(bool(s.meta_webhook_verify_token), "webhook token",
         "set" if s.meta_webhook_verify_token
         else "unset — DM funnel falls back to 5-minute polling")
    if not s.meta_webhook_verify_token:
        warnings.append("No webhook: comment-to-DM replies lag by up to 5 minutes.")

    print("\n  ─── HOSTING ──────────────────────────────────────────────────\n")
    local = s.public_url.startswith(("http://localhost", "http://127.")) \
        or "localhost" in s.public_url
    line(not local, "public URL", s.public_url)
    if local:
        blockers.append(
            "CADENCE_PUBLIC_URL is localhost. Instagram fetches media over the "
            "public internet, so NOTHING can publish until this is a real HTTPS domain."
        )
    line(not local, "deployed", "no — running locally only" if local else "yes")
    line(bool(s.secret_key), "secret key",
         "set" if s.secret_key else "host-derived fallback (tokens won't survive a move)")
    if not s.secret_key:
        warnings.append("CADENCE_SECRET_KEY unset — set it before deploying.")
    line(bool(s.admin_password), "dashboard password",
         "set" if s.admin_password else "none (safe only while bound to localhost)")

    print("\n  ─── AUDIO ────────────────────────────────────────────────────\n")
    st = audio.library_status(1) if accounts else {}
    line(bool(st.get("instagram_tracks")), "Instagram audio",
         f"{st.get('instagram_tracks', 0)} cached, {st.get('trending_now', 0)} trending"
         if st.get("instagram_tracks") else "none cached (needs a connected account)")
    line(bool(st.get("local_tracks")), "local music",
         f"{st.get('local_tracks', 0)} tracks" if st.get("local_tracks")
         else "none — reels publish silent if the Audio API is unavailable")
    if not st.get("local_tracks"):
        warnings.append(
            "No local music. Add royalty-free files to cadence/assets/music/ "
            "as a fallback — see docs/MUSIC.md."
        )

    print("\n  ─── MONEY ────────────────────────────────────────────────────\n")
    links = q1("SELECT COUNT(*) n FROM links")["n"] if accounts else 0
    rules = q1("SELECT COUNT(*) n FROM dm_rules")["n"] if accounts else 0
    convs = q1("SELECT COUNT(*) n FROM conversions")["n"] if accounts else 0
    line(bool(links), "trackable links", f"{links}")
    line(bool(rules), "comment-to-DM triggers", f"{rules}")
    line(None, "sales recorded", f"{convs} (webhook untested until a real sale)")
    if not convs:
        warnings.append(
            "No conversion has ever been received. Test your storefront webhook "
            "with the curl in docs/CONVERSIONS.md before trusting attribution."
        )

    from cadence import persistence as _pers
    _ps = _pers.status()

    # Asked of the kernel, so it answers on the first boot — before anything
    # has been lost. The marker below can only speak in hindsight.
    _mount = _ps.get("mount") or {}
    if _mount.get("state") == "ephemeral":
        line(False, "data directory", "ON THE CONTAINER — lost on next deploy")
        blockers.append(_mount["message"])
    elif _mount.get("state") == "mounted":
        line(True, "data directory", _mount["message"])
    else:
        line(None, "data directory", _mount.get("message") or _ps["data_dir"])

    line(_ps["persistent"], "data survives restarts",
         f"{_ps['boots']} boot(s) seen in {_ps['data_dir']}" if _ps["persistent"]
         else "UNPROVEN — only one boot recorded, or the marker was lost")
    if (not _ps["persistent"] and _ps["boots"] <= 1
            and _mount.get("state") != "ephemeral"):
        warnings.append(
            "Persistence is unproven: restart the container once and re-run "
            "this. If 'boots' does not increase, /app/data is NOT on a "
            "persistent volume and every account will vanish on redeploy."
        )
    if _ps["previously_held"] and not _ps["accounts"]:
        blockers.append(
            f"The database is empty but previously held {_ps['previously_held']} "
            "account(s) — data was lost. Check the volume mount."
        )


    print("\n  ─── PIPELINE HEALTH ──────────────────────────────────────────\n")
    import time as _t
    _overdue = dbq(
        "SELECT status, COUNT(*) n FROM posts WHERE scheduled_at < ? "
        "AND status NOT IN ('published','failed','skipped') GROUP BY status",
        (int(_t.time()) - 2 * 3600,),
    )
    _n_overdue = sum(int(r["n"]) for r in _overdue)
    line(_n_overdue == 0, "stalled posts",
         "none" if not _n_overdue
         else f"{_n_overdue} past their slot by >2h — watchdog re-slots every 15m")
    if _n_overdue:
        warnings.append(
            f"{_n_overdue} post(s) stranded past their slot. If this keeps rising, "
            "rendering is slower than the posting rate."
        )

    _has_idx = bool(dbq(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_posts_story_fp'"))
    line(_has_idx, "duplicate protection",
         "enforced by the database" if _has_idx else "advisory only — index missing")
    _dupe = q1(
        "SELECT COUNT(*) n FROM (SELECT story_fp FROM posts WHERE story_fp != '' "
        "GROUP BY account_id, story_fp HAVING COUNT(*) > 1)")
    _ndupe = int(_dupe["n"]) if _dupe else 0
    line(_ndupe == 0, "duplicate stories", "none" if not _ndupe else f"{_ndupe} group(s)")

    _acct = q1("SELECT posts_per_day FROM accounts WHERE id=1")
    if _acct:
        from cadence.instagram import ratelimit as _rlmod
        _h = _rlmod.health_status(1)
        _target = float(_acct["posts_per_day"])
        _rec = _h.get("recommended_daily_cap", 5)
        _safe = _target <= _rec
        line(_safe, "posting rate",
             f"{_target:g}/day" if _safe else
             f"{_target:g}/day — shield recommends {_rec}/day at "
             f"{_h.get('followers', 0)} followers")
        if not _safe:
            warnings.append(
                f"Posting {_target:g}/day with {_h.get('followers', 0)} followers is "
                f"above the shield's own recommendation of {_rec}/day. Velocity is "
                "the most common reason a young account gets action-blocked."
            )
        line(_h.get("status") == "healthy", "anti-spam shield", str(_h.get("status")))

    print("\n  ─── OPERATIONS ───────────────────────────────────────────────\n")
    line(None, "mode", "DRY RUN — nothing publishes" if flags.dry_run() else "LIVE")
    line(None, "autopilot", "on" if flags.autopilot() else "off (manual approval)")
    db = s.db_file
    line(db.exists(), "database",
         f"{db.stat().st_size // 1024} KB at {db}" if db.exists() else "missing")
    from cadence import backup as bk
    bs = bk.status()
    line(bool(bs["count"]), "database backup",
         f"{bs['count']} kept, newest {bs['age_hours']}h old"
         if bs["count"] else "none yet — runs daily once the scheduler is up")
    if not bs["count"]:
        warnings.append(
            "No backup has run yet. The scheduler takes one daily; force one now "
            "with: python run.py backup"
        )
    line(bool(shutil.which("systemctl")), "process supervisor",
         "systemd available" if shutil.which("systemctl")
         else "none here — on a VPS, deploy/cadence.service restarts on crash")

    print("\n  ══════════════════════════════════════════════════════════════")
    if blockers:
        print(f"\n  {len(blockers)} BLOCKER(S) — nothing will publish until these are fixed:\n")
        for b in blockers:
            print(f"    x  {b}")
    else:
        print("\n  No blockers. The system can publish.")
    if warnings:
        print(f"\n  {len(warnings)} thing(s) worth sorting:\n")
        for w in warnings:
            print(f"    !  {w}")
    print()
    return 1 if blockers else 0


def cmd_style(palette: str = "", layout: str = "", handle: str = "") -> int:
    """Set the look, or list what's available."""
    from cadence.content.brand import PALETTES, Brand
    from cadence.db import jload, jdump

    init_db()
    where, params = ("WHERE handle=?", (handle.lstrip("@"),)) if handle else ("", ())
    row = q1(f"SELECT * FROM accounts {where} ORDER BY id LIMIT 1", params)
    if not row:
        print("  No account yet — run: python run.py seed-blog <url> <handle>")
        return 1

    brand = Brand.from_json(jload(row["brand_json"], {}))
    layouts = ("editorial", "centered", "framed")

    if not palette and not layout:
        print(f"\n  @{row['handle']} is using "
              f"palette={brand.palette}  layout={brand.layout}\n")
        print("  Palettes:")
        for name, pal in PALETTES.items():
            mark = "*" if name == brand.palette else " "
            print(f"   {mark} {name:<8} accent rgb{pal.accent}")
        print(f"   {'*' if brand.palette == 'auto' else ' '} auto     "
              "(palette follows each post's topic)")
        print("\n  Layouts:")
        for name in layouts:
            print(f"   {'*' if name == brand.layout else ' '} {name}")
        print("\n  Preview them:  python scripts/style_preview.py")
        print("  Set one:       python run.py style --palette ink --layout centered\n")
        return 0

    if palette:
        if palette != "auto" and palette not in PALETTES:
            print(f"  Unknown palette {palette!r}. Options: "
                  f"{', '.join(list(PALETTES) + ['auto'])}")
            return 1
        brand.palette = palette
    if layout:
        if layout not in layouts:
            print(f"  Unknown layout {layout!r}. Options: {', '.join(layouts)}")
            return 1
        brand.layout = layout

    ex("UPDATE accounts SET brand_json=? WHERE id=?",
       (jdump(brand.to_json()), row["id"]))
    # Queued posts were rendered in the old style; send them back to render.
    n = ex("UPDATE posts SET status='planned', media_json='[]' "
           "WHERE account_id=? AND status IN "
           "('ready','awaiting_approval','approved')", (row["id"],))
    print(f"\n  @{row['handle']}: palette={brand.palette}  layout={brand.layout}")
    print("  Queued posts will re-render in the new style.\n")
    return 0


def _pick_account_row(handle: str = "") -> dict | None:
    if handle:
        row = q1("SELECT * FROM accounts WHERE handle=?", (handle.lstrip("@"),))
    else:
        row = q1("SELECT * FROM accounts ORDER BY id LIMIT 1")
    return dict(row) if row else None


def cmd_sync_catalog(handle: str = "") -> int:
    from cadence.content import ingest

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    res = ingest.sync_account_catalog(aid, blog_url=acct.get("blog_url") or "")
    products = res["products"]
    print(f"\n  @{acct['handle']}: {len(products)} catalog product(s) → "
          f"{res['links_made']} bio link(s), {res['rules_made']} DM rule(s), "
          f"{res['posts_updated']} queued post(s) updated")
    for p in products:
        print(f"    - {(p.get('label') or p['url'])[:56]}  ${float(p.get('price') or 0):.2f}  "
              f"topics={p.get('topics')}")
    print()
    return 0


def cmd_render_gif(post_id: int) -> int:
    from cadence import pipeline
    from cadence.content import render_hyperframes, render_image, render_video
    from cadence.db import jload

    init_db()
    post = q1("SELECT * FROM posts WHERE id=?", (post_id,))
    if not post:
        print(f"  post {post_id} not found")
        return 1
    acct = q1("SELECT * FROM accounts WHERE id=?", (post["account_id"],))
    brand = pipeline.brand_for(dict(acct))  # type: ignore[arg-type]
    slides = jload(post["slides_json"], [])
    if not slides:
        print(f"  post {post_id} has no slides")
        return 1

    topic = post["topic"]
    hook_style = post["hook_style"] or "plain"
    arch = render_hyperframes.choose_archetype(slides, hook_style=hook_style, topic=topic)
    gif_out = str(settings().media_path / f"reel{post_id}.gif")
    mp4_out = ""

    if render_hyperframes.enabled():
        try:
            mp4_out = render_hyperframes.render(
                slides, brand, topic, name=f"reel{post_id}", archetype=arch, hook_style=hook_style,
            )
            gif_out = render_video.mp4_to_gif(mp4_out, out_path=gif_out, width=540, fps=15)
        except Exception as exc:
            print(f"  HyperFrames fallback ({exc}); using builtin renderer...")

    if not mp4_out:
        frames = render_image.render_reel_frames(slides, brand, topic)
        mp4_out = render_video.render_reel(frames, [s.get("text", "") for s in slides], loop=True)
        gif_out = render_video.mp4_to_gif(mp4_out, out_path=gif_out, width=540, fps=15)

    ex("UPDATE posts SET gif_path=?, archetype=? WHERE id=?", (gif_out, arch, post_id))
    print(f"\n  post {post_id} ({topic}, archetype={arch})")
    print(f"    MP4 (Instagram Reel/Ad): {mp4_out}")
    print(f"    GIF (Blog/DM/Feed):      {gif_out}\n")
    return 0


def cmd_ads_plan(handle: str = "") -> int:
    from cadence.ads import planner

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    res = planner.plan_funnel_campaigns(int(acct["id"]), render_media=False)
    print(f"\n  Ads funnel planned for @{acct['handle']}:")
    print(f"    Blog budget share: {int(res['blog_share']*100)}% ({res['blog_budget_cents']}c/d blog / {res['book_budget_cents']}c/d books)")
    print(f"    Audiences ready:   {res['audiences']}")
    print(f"    Campaigns:         {len(res['campaigns'])} ({res['ads_created']} new ads)")
    for c in res["campaigns"]:
        print(f"      - [{c['status']}] {c['name']} ({c['objective']}, {c['daily_budget_cents']}c/d)")
    print()
    return 0


def cmd_ads_optimize(handle: str = "") -> int:
    from cadence.ads import optimizer

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    synced = optimizer.sync_ad_metrics(aid)
    res = optimizer.evaluate_and_optimize(aid)
    print(f"\n  Ads optimizer for @{acct['handle']}: synced={synced['synced']}, "
          f"evaluated={res['evaluated']}, applied={res['applied']}")
    for d in res["decisions"]:
        print(f"    - [{d['action']}] ad={d.get('ad_id')} : {d['reason']}")
    print()
    return 0


def cmd_ads_status(handle: str = "") -> int:
    from cadence.ads import planner
    from cadence.db import rows_to_dicts

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    ad_acc = planner.get_ad_account(aid)
    if not ad_acc:
        print(f"  No ad account configured for @{acct['handle']}. Run: python run.py ads-plan")
        return 0
    cmps = rows_to_dicts(q("SELECT * FROM ad_campaigns WHERE account_id=?", (aid,)))
    auds = rows_to_dicts(q("SELECT * FROM ad_audiences WHERE account_id=?", (aid,)))
    ads = rows_to_dicts(q("SELECT * FROM ads WHERE account_id=?", (aid,)))
    capi = q1("SELECT COUNT(*) n FROM capi_events WHERE account_id=?", (aid,))
    print(f"\n  @{acct['handle']} Ads Status (mode={ad_acc['mode']}, cap=${ad_acc['daily_budget_cap_cents']/100:.2f}/d, "
          f"blog_share={int(ad_acc['blog_share']*100)}%)")
    print(f"  Audiences: {len(auds)}   Campaigns: {len(cmps)}   Ads: {len(ads)}   CAPI events: {capi['n'] if capi else 0}")
    for c in cmps:
        print(f"    Campaign #{c['id']} [{c['status']}] {c['name']} — ${c['daily_budget_cents']/100:.2f}/d")
    print()
    return 0


def cmd_connect(token: str, handle: str = "", *, probe_only: bool = False) -> int:
    """Connect an Instagram account from one short-lived token.

    Meta's own instructions are five curl calls and a hand-copied 17-digit id.
    This collapses them: the token is inspected, upgraded to 60 days where
    possible, the Page and Instagram account are discovered, the permissions
    Cadence depends on are checked by name, and the music catalogue is probed
    so you learn now — not in three weeks of silently local audio — whether
    this token's login path can reach Instagram's licensed tracks.
    """
    from cadence.config import encrypt
    from cadence.instagram import onboard
    from cadence.instagram import invalidate

    init_db()
    print("\n  Connecting Instagram\n")
    d = onboard.connect(token, handle=handle)
    print(onboard.describe(d))

    if d.error:
        print()
        return 1
    if probe_only:
        print("\n  --probe only: nothing was saved.\n")
        return 0
    if d.missing:
        print("\n  Refusing to save: the token cannot do the work it would be "
              "trusted with.\n  Re-generate it with the permissions above and "
              "run this again.\n")
        return 1

    if len(d.candidates) > 1 and not handle:
        print("\n  More than one account is reachable. Run this again with "
              "--handle USERNAME to say which one.\n")
        return 1
    mine = q1("SELECT * FROM accounts WHERE lower(handle)=?", (handle.lstrip("@").lower(),)) if handle else None
    chosen, problem = onboard.choose(d, username=handle, ig_user_id=str(mine["ig_user_id"] or "") if mine else "")
    if chosen is None:
        print(f"\n  {problem}\n")
        return 1

    want = (handle.lstrip("@") or chosen.username or "").lower()
    row = q1("SELECT * FROM accounts WHERE lower(handle)=?", (want,))
    if not row:
        # Match on the Instagram id too: the handle in Cadence may have been
        # typed before the account was connected, or since been renamed.
        row = q1("SELECT * FROM accounts WHERE ig_user_id=?", (chosen.ig_user_id,))
    if not row:
        # One account in Cadence, one reachable on Instagram: the handle was
        # simply typed differently from the Instagram username. Attach it, but
        # say so by name — silently binding the wrong account would be worse
        # than refusing.
        only = q("SELECT * FROM accounts")
        if len(only) == 1 and not handle:
            row = only[0]
            print(f"\n  Cadence has one account, @{row['handle']}, and Instagram "
                  f"offers one, @{chosen.username}. Attaching them.")
    if not row:
        print(f"\n  No account named @{want} in Cadence yet. Create it first so it "
              f"carries a brand and a blog:\n      python run.py seed-blog "
              f"<blog-url> {want}\n")
        return 1

    account_id = int(row["id"])
    other = q1("SELECT handle FROM accounts WHERE ig_user_id=? AND id!=?", (chosen.ig_user_id, account_id))
    if other:
        print(f"\n  @{chosen.username} is already connected to @{other['handle']} in Cadence. "
              f"Nothing was changed.\n")
        return 1
    ex("""UPDATE accounts SET adapter='graph', ig_user_id=?, fb_page_id=?, token_enc=?,
              token_expires_at=?, status='active', last_error='' WHERE id=?""",
       (chosen.ig_user_id, chosen.page_id, encrypt(d.token), d.expires_at or -1, account_id))
    invalidate(account_id)

    # Verify through the same adapter the scheduler will use, so a connection
    # that only works in this script cannot be reported as success.
    from cadence.instagram import for_account
    try:
        stats = for_account(dict(q1("SELECT * FROM accounts WHERE id=?", (account_id,))),
                            fresh=True).verify()
    except Exception as exc:
        ex("UPDATE accounts SET status='error', last_error=? WHERE id=?",
           (str(exc)[:300], account_id))
        print(f"\n  Stored, but verification failed: {exc}\n")
        return 1

    ex("""INSERT INTO account_metrics(account_id,captured_at,followers,following,
              media_count,reach_28d) VALUES(?,?,?,?,?,?)""",
       (account_id, now(), stats.followers, stats.following, stats.media_count, 0))

    print(f"\n  Connected @{chosen.username} (account {account_id}) — "
          f"{stats.followers} followers, {stats.media_count} posts.")
    print("  Token is stored encrypted; the dashboard will warn before it expires.")
    if not d.audio_ok:
        print("  Reels will use the local royalty-free library until the audio "
              "note above is resolved.")
    print("\n  Still in dry run. Nothing publishes until you press Go live.\n")
    return 0


def cmd_sync_music() -> int:
    from cadence.content import audio

    init_db()
    added = audio.sync_free_viral_tracks()
    lib = audio.load_local_library()
    print(f"\n  Curated music library ready in {audio.data_music_dir()}: "
          f"{len(lib)} licensed track(s) ({added} newly downloaded)\n")
    for t in lib:
        print(f"    - {t.get('title')} — {t.get('artist')} ({','.join(t.get('topics') or [])})")
    print()
    return 0


def cmd_fetch_scenes(
    topic: str = "", count: int = 12, video: bool = False, coverr: bool = False,
) -> int:
    """Grow the scene pool, recording where every file came from.

    Photographs by default. `--video` pulls short portrait clips instead, which
    only do anything once CADENCE_SCENE_VIDEO is set.
    """
    from cadence.content import scene_library
    from cadence.content.anim_worlds import _TOPIC_POOL

    noun = "clip" if (video or coverr) else "photograph"
    if coverr:
        fetch = scene_library.fetch_topic_coverr
    elif video:
        fetch = scene_library.fetch_topic_videos
    else:
        fetch = scene_library.fetch_topic

    init_db()
    topics = [topic.strip().lower()] if topic.strip() else list(scene_library.TOPIC_QUERIES)
    before = scene_library.pool_sizes()
    total = 0
    print()
    for t_name in topics:
        if t_name not in scene_library.TOPIC_QUERIES:
            print(f"  ! unknown topic {t_name!r}; "
                  f"known: {', '.join(scene_library.TOPIC_QUERIES)}")
            continue
        try:
            res = fetch(t_name, count=count)
        except RuntimeError as exc:          # no key: say so once, plainly
            print()
            print(f"  {exc}")
            print()
            return 1
        except Exception as exc:
            print(f"  ! {t_name}: {exc}")
            continue
        total += int(res["added"])
        mark = "  (rate limit reached)" if res.get("throttled") else ""
        print(f"  {t_name:12s} +{res['added']:3d}{mark}")
        if res.get("throttled"):
            break

    after = scene_library.pool_sizes()
    print()
    print(f"  {total} {noun}(s) added. Pool per topic (built-in + licensed):")
    print()
    for t_name in sorted(set(list(_TOPIC_POOL) + list(after))):
        builtin = len(_TOPIC_POOL.get(t_name, ()))
        got = after.get(t_name, 0)
        grew = got - before.get(t_name, 0)
        mark = f"  (+{grew})" if grew else ""
        print(f"    {t_name:12s} {builtin:3d} built-in + {got:3d} licensed "
              f"= {builtin + got:3d}{mark}")
    print()
    if coverr:
        print("  Clips are off until CADENCE_SCENE_VIDEO=true is set in .env.")
        credits = scene_library.required_credits()
        if credits:
            print()
            print(f"  {len(credits)} of these carry a credit you owe on the "
                  f"free Demo plan.")
            print("  They have to appear wherever the footage does - for a "
                  "Reel that means the caption:")
            print()
            for line in credits[:6]:
                print(f"    {line}")
            if len(credits) > 6:
                print(f"    ... and {len(credits) - 6} more")
            print()
            print("  Coverr Pro removes the requirement; so does downloading "
                  "from the website and using import-scenes.")
    elif video:
        print("  Clips are off until CADENCE_SCENE_VIDEO=true is set in .env.")
    else:
        print("  Eight cuts go into every Reel; a topic under ~24 images will still repeat.")
    print()
    return 0


def cmd_import_scenes(
    topic: str = "", folder: str = "", source: str = "", licence: str = "",
) -> int:
    """Take a folder of hand-downloaded photographs or clips into the library.

    The keyless way in. Pexels has paused API key issuance, and the Unsplash
    API Guidelines require hotlinking and on-screen credit that a rendered MP4
    cannot provide - but all three libraries let you download from the website
    and use the file commercially without attribution. This records which
    licence that was.
    """
    from cadence.content import scene_library

    if not topic.strip() or not folder.strip():
        print()
        print("  usage: python run.py import-scenes --topic nutrition "
              "--from ./downloads --source unsplash")
        print()
        print(f"  --source may be: {', '.join(sorted(scene_library.IMPORT_LICENCES))}")
        print("  anything else needs --licence with the exact wording.")
        print()
        return 1

    init_db()
    try:
        res = scene_library.import_folder(
            folder, topic, source=source, licence=licence)
    except RuntimeError as exc:
        print()
        print(f"  {exc}")
        print()
        return 1

    print()
    print(f"  {res['added']} file(s) imported for {res['topic']} "
          f"under {res['licence']}.")
    if res["duplicates"]:
        print(f"  {res['duplicates']} already held (same contents), skipped.")
    if res["skipped"]:
        print(f"  {res['skipped']} not an image or clip, skipped.")
    if res["landscape"]:
        print(f"  {res['landscape']} landscape; the stage is 1080x1920, so "
              f"most of those frames will be cropped away.")
    sizes = scene_library.pool_sizes()
    print()
    print(f"  {res['topic']}: {sizes.get(res['topic'], 0)} licensed file(s) now.")
    print("  Commit them - this folder is inside the Docker image, so a "
          "rebuild restores whatever git holds.")
    print()
    return 0


def cmd_dm_rules(rebuild: bool = False, handle: str = "") -> int:
    """Show the comment-to-DM rules, and whether their links can be opened.

    A rule's reply text is written once and stored, short link included. If
    CADENCE_PUBLIC_URL was localhost at the time - which is how a rule written
    on a laptop ends up in production - the customer who comments the keyword
    receives a link to their own machine and the sale is lost without a trace.
    --rebuild rewrites them against the address configured now.
    """
    from cadence import pipeline
    from cadence.growth import dm

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])

    if rebuild:
        n = dm.ensure_rules_for_brand(
            aid, pipeline.brand_for(dict(acct)), update_existing=True)
        print()
        print(f"  Rebuilt {n} rule(s) against {settings().public_url or '(unset)'}")

    rows = q("SELECT keyword, active, reply_text FROM dm_rules "
             "WHERE account_id=? ORDER BY keyword", (aid,))
    print()
    if not rows:
        print("  No DM rules. Nothing happens when somebody comments.")
        print()
        return 0

    broken = 0
    for r in rows:
        body, dead = dm.deliverable(str(r["reply_text"] or ""))
        urls = re.findall(r"https?://[^\s]+", body)
        mark = "ok " if not dead else "DEAD"
        if dead:
            broken += 1
        state = "" if r["active"] else "  (inactive)"
        print(f"  [{mark}] {r['keyword']:12s} {urls[0] if urls else '(no link)'}{state}")

    print()
    if broken:
        print(f"  {broken} rule(s) point somewhere a customer cannot reach.")
        print("  Nothing will be sent for those - a dead link in a stranger's")
        print("  inbox spends the one reply that comment is allowed.")
        print(f"  Set CADENCE_PUBLIC_URL (now: {settings().public_url or 'unset'})")
        print("  to the public address, then run this with --rebuild.")
    else:
        print("  Every rule points somewhere a customer can open.")
    print()
    return 0


def cmd_generate_reels(
    count: int = 15, days: int = 1, render_now: bool = False, handle: str = ""
) -> int:
    from cadence import pipeline
    from cadence.content import strategy

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    res = strategy.generate_reels(aid, pipeline.brand_for(acct), count=count, days=days)
    print(f"\n  @{acct['handle']}: created {res['created']}/{res['requested']} unique Reel(s)"
          f" (skipped {res['skipped_dupes']} duplicate candidates)")
    # "created 0/10" with no reason reads as a failure, and the usual reason is
    # not one: the planner is holding a rolling buffer and declining to queue
    # months of posts nobody asked for. Say so, with the numbers, so the next
    # move is obvious instead of a guess.
    if res.get("queue_full"):
        print(f"  Nothing queued: {res['queued']} post(s) already waiting against a "
              f"buffer of {res['queue_limit']} ({acct['posts_per_day']:g}/day × 3).")
        print("  Publish or drop some of the queue before adding more.")
    for pid in res["post_ids"]:
        row = q1("SELECT title, topic FROM posts WHERE id=?", (pid,))
        if row:
            print(f"    · #{pid} [{row['topic']}] {row['title'][:68]}")
        if render_now:
            ok = pipeline.render_post(pid)
            print(f"      rendered={ok}")
    print()
    return 0


def cmd_generate_carousels(
    count: int = 3, days: int = 1, render_now: bool = False, handle: str = ""
) -> int:
    from cadence import pipeline
    from cadence.content import strategy

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    res = strategy.generate_batch(
        aid, pipeline.brand_for(acct), count=count, days=days, mode="carousel",
    )
    print(f"\n  @{acct['handle']}: created {res['created']}/{res['requested']} unique Carousel(s)")
    for pid in res["post_ids"]:
        row = q1("SELECT title, topic FROM posts WHERE id=?", (pid,))
        if row:
            print(f"    · #{pid} [{row['topic']}] {row['title'][:68]}")
        if render_now:
            ok = pipeline.render_post(pid)
            print(f"      rendered={ok}")
    print()
    return 0


def cmd_reach_audit(handle: str = "", limit: int = 25) -> int:
    from cadence.instagram import reach_audit

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    out = reach_audit.audit(int(acct["id"]), limit=limit)
    print(reach_audit.render(out))
    return 0


def cmd_report(handle: str = "", save: bool = False) -> int:
    from cadence import report as rpt

    init_db()
    acct = _pick_account_row(handle)
    if not acct:
        print("  No account configured yet.")
        return 1
    aid = int(acct["id"])
    md = rpt.render_report_markdown(aid)
    print("\n" + md)
    if save:
        out = settings().media_path.parent / "previews" / f"pitch_report_{acct['handle']}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"  Saved report -> {out}\n")
    return 0


def cmd_test() -> int:
    """Run all offline verification suites in isolated subprocesses."""
    import subprocess

    root = pathlib.Path(__file__).resolve().parent
    suites = [
        root / "scripts" / "smoke_test.py",
        root / "scripts" / "test_ads_gif_hyperframes.py",
        root / "scripts" / "test_growth_surface.py",
        root / "scripts" / "test_studio.py",
    ]
    for suite in suites:
        print(f"\n==> Running {suite.name}\n")
        rc = subprocess.run([sys.executable, str(suite)], cwd=str(root)).returncode
        if rc != 0:
            return rc
    print("\n  All test suites passed.\n")
    return 0


def cmd_studio_sync() -> int:
    """Queue finished Pick One Reels and hand back measured results."""
    from cadence import studio

    init_db()
    if not studio.studio_accounts():
        print('  No studio account has a "handle" yet. Add one in prototypes/pick_one/accounts.json.')
        return 1
    report = studio.sync()
    print(f"  {report['accounts']} account(s): {report['queued']} Reels queued, {report['results']} results returned")
    return 0


COMMANDS = {
    "serve": cmd_serve, "setup": cmd_setup, "once": cmd_once, "doctor": cmd_doctor,
    "status": cmd_status, "backup": cmd_backup, "sync-catalog": cmd_sync_catalog,
    "sync-music": cmd_sync_music,
    "fetch-scenes": cmd_fetch_scenes,
    "import-scenes": cmd_import_scenes,
    "dm-rules": cmd_dm_rules,
    "ads-plan": cmd_ads_plan, "ads-optimize": cmd_ads_optimize, "ads-status": cmd_ads_status,
    "studio-sync": cmd_studio_sync,
    "test": cmd_test,
}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 0
    cmd = sys.argv[1]
    if cmd == "connect":
        args = sys.argv[2:]
        token = next((a for a in args if not a.startswith("-")), "")
        handle = ""
        for i, a in enumerate(args):
            if a == "--handle" and i + 1 < len(args):
                handle = args[i + 1]
        if not token:
            print("  usage: python run.py connect <access-token> [--handle NAME] [--probe]")
            return 1
        return cmd_connect(token, handle, probe_only="--probe" in args)
    if cmd == "seed-blog":
        if len(sys.argv) < 3:
            print("  usage: python run.py seed-blog <url> [handle]")
            return 1
        return cmd_seed_blog(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
    if cmd == "style":
        args = sys.argv[2:]
        opts = {"palette": "", "layout": "", "handle": ""}
        for i, a in enumerate(args):
            for key in opts:
                if a == f"--{key}" and i + 1 < len(args):
                    opts[key] = args[i + 1]
        return cmd_style(**opts)
    if cmd == "preview":
        if len(sys.argv) < 3:
            print("  usage: python run.py preview <post_id>")
            return 1
        return cmd_preview(int(sys.argv[2]))
    if cmd == "fetch-scenes":
        rest = sys.argv[2:]
        topic, n = "", 0
        want_coverr = "--coverr" in rest
        want_video = "--video" in rest or want_coverr
        for i, a in enumerate(rest):
            if a == "--count" and i + 1 < len(rest):
                try:
                    n = int(rest[i + 1])
                except ValueError:
                    pass
            elif a == "--topic" and i + 1 < len(rest):
                topic = rest[i + 1]
        # Clips are an order of magnitude heavier than stills, so asking for
        # twelve of them per topic by default would be a rude thing to do to
        # both the API and the disk.
        if n <= 0:
            n = 4 if want_video else 12
        return cmd_fetch_scenes(topic, n, want_video, want_coverr)
    if cmd == "dm-rules":
        rest = sys.argv[2:]
        h = ""
        for i, a in enumerate(rest):
            if a == "--handle" and i + 1 < len(rest):
                h = rest[i + 1]
        return cmd_dm_rules("--rebuild" in rest, h)
    if cmd == "import-scenes":
        rest = sys.argv[2:]
        topic = folder = source = licence = ""
        for i, a in enumerate(rest):
            if a in ("--from", "--folder", "--dir") and i + 1 < len(rest):
                folder = rest[i + 1]
            elif a == "--topic" and i + 1 < len(rest):
                topic = rest[i + 1]
            elif a == "--source" and i + 1 < len(rest):
                source = rest[i + 1]
            elif a == "--licence" and i + 1 < len(rest):
                licence = rest[i + 1]
            elif a == "--license" and i + 1 < len(rest):
                licence = rest[i + 1]
        return cmd_import_scenes(topic, folder, source, licence)
    if cmd == "reach-audit":
        rest = sys.argv[2:]
        n = 25
        h = ""
        for i, a in enumerate(rest):
            if a == "--limit" and i + 1 < len(rest):
                try:
                    n = int(rest[i + 1])
                except ValueError:
                    pass
            elif not a.startswith("--") and (i == 0 or rest[i - 1] != "--limit"):
                h = a
        return cmd_reach_audit(h, n)
    if cmd == "rerender":
        rest = sys.argv[2:]
        n = 0
        for i, a in enumerate(rest):
            if a == "--limit" and i + 1 < len(rest):
                try:
                    n = int(rest[i + 1])
                except ValueError:
                    print("  usage: python run.py rerender [--limit N] [--check]")
                    return 1
        return cmd_rerender(n, check_only="--check" in rest)
    if cmd == "rewrite-queue":
        rest = sys.argv[2:]
        n = 0
        for i, a in enumerate(rest):
            if a == "--limit" and i + 1 < len(rest):
                try:
                    n = int(rest[i + 1])
                except ValueError:
                    print("  usage: python run.py rewrite-queue [--limit N] [--check]")
                    return 1
        return cmd_rewrite_queue(n, check_only="--check" in rest)
    if cmd == "render-gif":
        if len(sys.argv) < 3:
            print("  usage: python run.py render-gif <post_id>")
            return 1
        return cmd_render_gif(int(sys.argv[2]))
    if cmd == "generate-reels":
        count = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 15
        days = 1
        handle = ""
        render_now = "--render" in sys.argv[2:]
        args = sys.argv[2:]
        for i, a in enumerate(args):
            if a == "--days" and i + 1 < len(args):
                days = int(args[i + 1])
            elif a == "--handle" and i + 1 < len(args):
                handle = args[i + 1]
        return cmd_generate_reels(count=count, days=days, render_now=render_now, handle=handle)
    if cmd == "generate-carousels":
        count = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 3
        days = 1
        handle = ""
        render_now = "--render" in sys.argv[2:]
        args = sys.argv[2:]
        for i, a in enumerate(args):
            if a == "--days" and i + 1 < len(args):
                days = int(args[i + 1])
            elif a == "--handle" and i + 1 < len(args):
                handle = args[i + 1]
        return cmd_generate_carousels(count=count, days=days, render_now=render_now, handle=handle)
    if cmd == "report":
        save = "--save" in sys.argv[2:]
        handle = next((a for a in sys.argv[2:] if not a.startswith("-")), "")
        return cmd_report(handle=handle, save=save)
    if cmd in ("sync-catalog", "ads-plan", "ads-optimize", "ads-status"):
        return COMMANDS[cmd](sys.argv[2] if len(sys.argv) > 2 else "")
    fn = COMMANDS.get(cmd)
    if not fn:
        print(__doc__)
        return 1
    return fn()


if __name__ == "__main__":
    raise SystemExit(main())
