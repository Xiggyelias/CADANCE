#!/usr/bin/env python3
"""Comprehensive verification suite for HyperFrames, GIF export, catalog matching,
Meta Marketing API v22.0 payloads, CAPI deduplication, compliance guards,
blog-first campaign planning, autonomous optimization, and FastAPI ad endpoints.
"""
from __future__ import annotations

import hashlib
import os
import pathlib
import re
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

TMP = tempfile.mkdtemp(prefix="cadence-ads-test-")
os.environ["CADENCE_DB_PATH"] = os.path.join(TMP, "test.db")
os.environ["CADENCE_MEDIA_DIR"] = os.path.join(TMP, "media")
os.environ["CADENCE_DRY_RUN"] = "true"
os.environ["CADENCE_AD_DRY_RUN"] = "true"
os.environ["CADENCE_AD_AUTOPILOT"] = "false"
os.environ["CADENCE_HYPERFRAMES_MODE"] = "off"  # fast offline suite; live HF checked separately
os.environ["CADENCE_LLM_PROVIDER"] = "offline"
os.environ["CADENCE_SECRET_KEY"] = "test-secret-key"

from fastapi.testclient import TestClient  # noqa: E402

from cadence import config, flags  # noqa: E402
from cadence.ads import compliance, meta_ads, optimizer, planner, targeting  # noqa: E402
from cadence.api.app import app  # noqa: E402
from cadence.content import anim_worlds, brand as bmod, ingest, render_hyperframes, render_image, render_video  # noqa: E402
from cadence.db import connect, ex, init_db, jdump, jload, now, q, q1  # noqa: E402
from cadence.funnel import links as flinks  # noqa: E402
from cadence.growth import dm  # noqa: E402

PASS = 0
FAIL = 0


def _reels_per_day(account_id: int) -> list[int]:
    """How many Reels the planner put on each day it touched."""
    import collections
    import datetime as _dt
    per = collections.Counter()
    for row in q("SELECT scheduled_at FROM posts WHERE account_id=? AND format='reel'"
                 "  AND status NOT IN ('published','failed','skipped')", (account_id,)):
        if row["scheduled_at"]:
            per[_dt.datetime.fromtimestamp(row["scheduled_at"]).date()] += 1
    return sorted(per.values(), reverse=True)


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"FAIL: {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    init_db()
    assert config.settings().db_path == os.environ["CADENCE_DB_PATH"]

    # ── 1. Brand & multi-book catalog topic matching ────────────────────────
    fake_selar_html = """
    <a href="/2m97x9w731"><img alt="The Metabolism &amp; Energy Balance Masterclass"/><span>$15.99</span></a>
    <a href="/a20jh57h5b"><img alt="Daily Energy Architecture: Sleep &amp; Habit Mastery"/><span>$14.99</span></a>
    <a href="/514u72x267"><img alt="The Busy Professional&#039;s Clean Eating &amp; Meal Prep Playbook"/><span>$16.99</span></a>
    <a href="/9198zy3x5c"><img alt="The Clear Skin Reset: Sensitive &amp; Acne Routine Guide"/><span>$12.99</span></a>
    <a href="/k3393t3b07"><img alt="The 30-Day Natural Fat Loss &amp; Home Workout Blueprint"/><span>$15.99</span></a>
    """
    parsed = ingest.parse_selar_storefront(fake_selar_html)
    check("selar storefront parsed 5 books", len(parsed) == 5, f"got {len(parsed)}")

    b = bmod.Brand(
        name="Balance Body Blueprint",
        handle="balancebodyblueprint",
        blog_url="https://balancebodyblueprint.blogspot.com/",
        products=parsed,
    )
    check("skincare -> Clear Skin Reset",
          "Clear Skin" in (b.matching_product("skincare") or {}).get("label", ""))
    check("nutrition -> Clean Eating & Meal Prep Playbook",
          "Clean Eating" in (b.matching_product("nutrition") or {}).get("label", ""))
    check("fitness -> 30-Day Natural Fat Loss & Home Workout",
          "Workout" in (b.matching_product("fitness") or {}).get("label", ""))
    check("energy -> Energy product (not Clear Skin!)",
          "Clear Skin" not in (b.product_for_topic("energy") or {}).get("label", ""))
    check("weight_loss -> Metabolism or Fat Loss (not Clear Skin!)",
          "Clear Skin" not in (b.product_for_topic("weight_loss") or {}).get("label", ""))

    # ── 2. Creative HyperFrames HTML & zero-CDN composition contracts ───────
    slides = [
        {"type": "cover", "kicker": "ENERGY", "text": "Consistent morning light sets your rhythm", "support": "Practical circadian habit guide"},
        {"type": "body", "index": 1, "label": "STEP 1", "text": "Step outside within 15 minutes of waking", "support": "Anchor melatonin release 14 hours later"},
        {"type": "cta", "text": "Get Daily Energy Architecture", "keyword": "ENERGY", "product": b.product_for_topic("energy")},
    ]
    seen_arches = {
        render_hyperframes.choose_archetype(slides, hook_style="myth", topic="energy"),
        render_hyperframes.choose_archetype(slides, hook_style="number", topic="energy"),
        render_hyperframes.choose_archetype(
            [{"type": "cover", "text": "Why morning light sets your rhythm"}],
            hook_style="question", topic="energy",
        ),
        render_hyperframes.choose_archetype(
            [{"type": "cover", "text": "a"}, {"type": "body", "text": "b"}, {"type": "body", "text": "c"}, {"type": "body", "text": "d"}],
            hook_style="plain", topic="nutrition",
        ),
        render_hyperframes.choose_archetype(
            [{"type": "cover", "text": "a"}, {"type": "cta", "text": "c", "product": b.product_for_topic("energy")}],
            hook_style="plain", topic="energy", prefer_gif_loop=True,
        ),
    }
    check("multiple creative HyperFrames archetypes mapped", len(seen_arches) >= 5, f"got {seen_arches}")
    for arch in render_hyperframes.CREATIVE_ARCHETYPES:
        comp = render_hyperframes.build_composition(
            slides, b, "energy", archetype=arch, blog_url=b.blog_url,
        )
        check(f"{arch} has stage dimensions & duration",
              'data-width="1080"' in comp and 'data-height="1920"' in comp and 'data-duration="' in comp)
        check(f"{arch} has zero external CDN links", "https://" not in comp and "cdn." not in comp)
        # The unified full-bleed pattern dropped the Playfair serif along with
        # the rest of the editorial furniture; the kinetic word bursts carry the
        # frame on their own now. What this check is really for is that nothing
        # reaches for a font the render host does not have, or fetches one over
        # the network mid-render — so assert that, not a particular typeface.
        check(f"{arch} uses safe font set",
              "Inter" in comp and "Cascadia Mono" not in comp
              and "@import" not in comp and "fonts.googleapis" not in comp)
        # Frame 0 is the cover Instagram shows in feed, so it has to carry a
        # hook. Without the card the only text in the film is the karaoke
        # caption, whose first burst is one or two words of the voiceover —
        # which is how a Reel went out whose cover frame read "alarm clock".
        # Assert both halves: the card is rendered on scene 0, and the captions
        # are held dark while it is up so the two never stack.
        check(f"{arch} opens on a hook card, not a caption fragment",
              'id="hook-card"' in comp and "data-hook-until=" in comp
              and "hookUntil > 0 && gt < hookUntil" in comp)
        hook_words = " ".join(re.findall(
            r'<span class="hook-line">(.*?)</span>',
            comp.split('id="scene-1"')[0]))
        check(f"{arch} hook card carries this post's own opening line",
              "Consistent morning" in hook_words and "rhythm" in hook_words,
              f"got {hook_words!r}")

    # The hook is derived from slide 0, never from the topic template, and it
    # steps its type down so a long line cannot wrap into a third row.
    hook_sizes = {
        anim_worlds._hook_card_html(("Hidden", "in plain sight."), 2.0).split('"')[1],
        anim_worlds._hook_card_html(("Your alarm clock is", "not what wakes you up."), 2.0).split('"')[1],
        anim_worlds._hook_card_html(("A very long opening line that keeps", "going past comfort."), 2.0).split('"')[1],
    }
    check("hook card steps type down for longer lines", len(hook_sizes) == 3, f"got {hook_sizes}")
    check("a post with no usable opening line renders no hook card",
          anim_worlds._hook_card_html("", 2.0) == "")
    check("hook hold never outruns the first cut",
          anim_worlds._hook_hold_seconds(("A long hook", "that would like more time."), 1.8) <= 1.8)

    # ── 3. MP4 <-> GIF palette optimization & Reels wrapper ─────────────────
    frames = render_image.render_reel_frames(slides, b, "energy")
    mp4_path = render_video.render_reel(frames, [s["text"] for s in slides], loop=True)
    check("MP4 rendered on disk", pathlib.Path(mp4_path).exists() and pathlib.Path(mp4_path).stat().st_size > 1000)

    gif_path = render_video.mp4_to_gif(mp4_path, width=360, fps=10)
    gif_bytes = pathlib.Path(gif_path).read_bytes()
    check("GIF89a magic & non-trivial size", gif_bytes[:6] in (b"GIF89a", b"GIF87a") and len(gif_bytes) > 5000)

    wrapped_mp4 = render_video.gif_to_mp4(gif_path)
    check("GIF wrapped cleanly to H.264 MP4 for IG Reels", pathlib.Path(wrapped_mp4).exists() and pathlib.Path(wrapped_mp4).stat().st_size > 1000)

    # ── 4. Compliance guard (Meta Personal Attributes + Health) ─────────────
    bad_copy = "Tired of breaking out? Your acne is caused by toxins — miracle cure with overnight results!"
    chk = compliance.check_ad_copy(bad_copy, "Clear your acne now")
    check("compliance blocks personal attributes & miracle claims", not chk["ok"] and len(chk["issues"]) >= 3)
    clean_copy, notes = compliance.sanitize_ad_copy(bad_copy, topic="skincare")
    check("sanitize rewrites copy & passes check",
          len(notes) >= 3 and compliance.check_ad_copy(clean_copy)["ok"], f"clean={clean_copy}")

    low_age_spec = {"age_min": 14, "geo_locations": {"countries": ["US"]}}
    safe_spec = compliance.enforce_targeting_compliance(low_age_spec)
    check("targeting clamps age_min >= 18 & sets Advantage+ audience",
          safe_spec["age_min"] >= 18 and safe_spec["targeting_automation"]["advantage_audience"] == 1)

    # ── 5. Meta Marketing API v22.0 creative & CAPI normalization ───────────
    client = meta_ads.MockAdsClient()
    payload = client.build_creative_payload(
        name="Test Creative", page_id="111", ig_user_id="222",
        primary_text="Educational routine guide", headline="Read the guide",
        link_url="https://balancebodyblueprint.blogspot.com/",
        video_id="vid_999",
    )
    oss = payload["object_story_spec"]
    check("v22.0 uses instagram_user_id and NOT deprecated instagram_actor_id",
          oss.get("instagram_user_id") == "222" and "instagram_actor_id" not in oss)

    capi_norm = meta_ads.normalize_capi_event({
        "event_name": "Purchase",
        "event_id": "evt_123",
        "user_data": {"email": "  Reader@Example.com ", "fbc": "fb.1.1700000000.AbCd", "fbp": "fb.1.1700000000.999"},
        "custom_data": {"value": 15.99, "currency": "USD"},
    })
    expected_em = hashlib.sha256(b"reader@example.com").hexdigest()
    check("CAPI normalizes & hashes email SHA-256 while preserving event_id/fbc/fbp",
          capi_norm["user_data"]["em"] == [expected_em]
          and capi_norm["event_id"] == "evt_123"
          and capi_norm["user_data"]["fbc"] == "fb.1.1700000000.AbCd")

    # ── 6. Seed account & plan blog-first + book-sales funnel ───────────────
    t = now()
    # This account is deliberately set to the posting ceiling. The planner holds
    # a rolling buffer of three days at the account's pace, and the batches
    # below queue eleven posts between them — at the default pace of 2/day the
    # buffer is six and the second batch would be refused as full, which would
    # be the queue guard working, not the mixed planner failing.
    aid = ex(
        """INSERT INTO accounts(handle, display_name, adapter, brand_json,
               autopilot, status, posts_per_day, created_at) VALUES(?,?,?,?,?,?,?,?)""",
        ("bbb_test", "Balance Body Blueprint", "mock",
         jdump(b.to_json()), 0, "active", float(config.MAX_POSTS_PER_DAY), t),
    )
    src_id = ex(
        "INSERT INTO sources(account_id, kind, url, label, active) VALUES(?,?,?,?,1)",
        (aid, "rss", "https://balancebodyblueprint.blogspot.com/feeds/posts/default?alt=rss", "BBB"),
    )
    for idx, (top, title, art_url) in enumerate([
        ("skincare", "Gentle Barrier Reset Routine", "https://balancebodyblueprint.blogspot.com/2025/01/barrier.html"),
        ("nutrition", "Balanced Protein & Clean Plate Prep", "https://balancebodyblueprint.blogspot.com/2025/01/prep.html"),
        ("energy", "Morning Light & Sleep Architecture", "https://balancebodyblueprint.blogspot.com/2025/01/sleep.html"),
    ]):
        ex(
            """INSERT INTO articles(source_id, guid, url, title, published_at,
                   text, excerpt, topic, word_count, fetched_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (src_id, f"art-{idx}", art_url, title, t + idx,
             "Evidence-informed habits and step-by-step routines.", title, top, 900, t + idx),
        )

    plan = planner.plan_funnel_campaigns(aid, blog_share=0.70, render_media=False, activate=True)
    check("funnel sets 70% blog budget share & creates 2 campaigns",
          plan["blog_budget_cents"] > plan["book_budget_cents"] and len(plan["campaigns"]) == 2)
    check("funnel builds interest + website_custom + ig_engagement + lookalike audiences",
          plan["audiences"] >= 6)

    snip = planner.blogger_snippet(aid)
    check("blogger snippet includes Pixel init, ViewContent eventID & GIF book widget",
          "fbq('track', 'ViewContent'" in snip["pixel_head_html"]
          and ".gif" in snip["blog_widget_html"]
          and "/l/" in snip["blog_widget_html"])

    # ── 7. Autonomous Optimizer rules: learning guard, stop-loss, scale, fatigue
    ad_acc = planner.ensure_ad_account(
        aid, daily_budget_cap_cents=4000, target_cpa_cents=1000, target_roas=2.0, autopilot=True,
    )
    all_ads = [dict(r) for r in q("SELECT * FROM ads WHERE account_id=? ORDER BY id ASC", (aid,))]
    check("multiple ads created across blog and book stages", len(all_ads) >= 3)

    # Set deterministic metrics covering all 4 optimizer branches
    blog_ads = [a for a in all_ads if a["funnel_stage"] == "blog"]
    book_ads = [a for a in all_ads if a["funnel_stage"] == "book"]

    # Ad 1 (blog): learning guard (<1000 impr, <1.5x target CPA)
    ex("""INSERT INTO ad_metrics(ad_id, ts, impressions, reach, frequency, spend_cents,
              clicks, landing_page_views, ctr, purchases, purchase_value_cents, roas)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
       (blog_ads[0]["id"], t, 420, 390, 1.08, 350, 8, 6, 0.019, 0, 0, 0.0))

    # Ad 2 (blog): fatigue (freq >= 2.8 & ctr < 0.011)
    if len(blog_ads) > 1:
        ex("""INSERT INTO ad_metrics(ad_id, ts, impressions, reach, frequency, spend_cents,
                  clicks, landing_page_views, ctr, purchases, purchase_value_cents, roas)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
           (blog_ads[1]["id"], t, 2200, 740, 3.10, 1400, 18, 12, 0.0082, 0, 0, 0.0))

    # Book Ad 1: stop-loss (spend >= 2x target_cpa & 0 purchases)
    ex("""INSERT INTO ad_metrics(ad_id, ts, impressions, reach, frequency, spend_cents,
              clicks, landing_page_views, ctr, purchases, purchase_value_cents, roas)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
       (book_ads[0]["id"], t, 2400, 1900, 1.26, 2200, 22, 16, 0.009, 0, 0, 0.0))

    # Book Ad 2 (or Blog Winner): winner scale (allow past 24h cooldown)
    scale_ad = book_ads[1] if len(book_ads) > 1 else blog_ads[-1]
    ex("UPDATE ad_sets SET last_budget_change_at=? WHERE id=?", (t - 90000, scale_ad["ad_set_id"]))
    ex("""INSERT INTO ad_metrics(ad_id, ts, impressions, reach, frequency, spend_cents,
              clicks, landing_page_views, ctr, purchases, purchase_value_cents, roas)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
       (scale_ad["id"], t, 3100, 2200, 1.40, 1600, 72, 58, 0.023, 3, 4797, 3.0))

    opt = optimizer.evaluate_and_optimize(aid, apply_changes=True)
    actions = {d["action"] for d in opt["decisions"]}
    check("optimizer executes hold_learning", "hold_learning" in actions, f"got {actions}")
    check("optimizer executes pause_ad on stop-loss", "pause_ad" in actions, f"got {actions}")
    check("optimizer executes scale_up on winner", "scale_up" in actions, f"got {actions}")
    if len(blog_ads) > 1:
        check("optimizer executes rotate_creative on fatigue", "rotate_creative" in actions, f"got {actions}")

    paused_row = q1("SELECT status FROM ads WHERE id=?", (book_ads[0]["id"],))
    check("stop-loss actually paused underperforming book ad", paused_row and paused_row["status"] == "PAUSED")

    # ── 8. FastAPI routes: /l/{slug}, /c/{token}, /api/.../ads, /api/flags ───
    client_http = TestClient(app)
    # Once CADENCE_ADMIN_PASSWORD is set — which it is in any real deployment —
    # every /api route requires a session, so a client without one gets 401 and
    # each check below fails for a reason that has nothing to do with ads. Sign
    # in through the app's own /login so the test exercises the real path
    # rather than reaching past it.
    if config.settings().admin_password:
        r_login = client_http.post("/login",
                                   data={"password": config.settings().admin_password},
                                   follow_redirects=False)
        check("test client can sign in",
              r_login.status_code == 303
              and "cadence_session" in client_http.cookies,
              f"got {r_login.status_code}")

    r_ov = client_http.get("/api/overview")
    check("GET /api/overview returns ad flags",
          r_ov.status_code == 200 and "ad_dry_run" in r_ov.json() and "ad_autopilot" in r_ov.json())

    r_ads = client_http.get(f"/api/accounts/{aid}/ads")
    check("GET /api/accounts/{aid}/ads succeeds with campaigns & creatives",
          r_ads.status_code == 200 and len(r_ads.json()["campaigns"]) == 2)

    r_snip = client_http.get(f"/api/accounts/{aid}/ads/blogger-snippet")
    check("GET blogger-snippet endpoint returns Pixel & widget HTML",
          r_snip.status_code == 200 and "pixel_head_html" in r_snip.json())

    # Simulate tracked click with ad_id + fbclid -> conversion webhook -> CAPI Purchase
    link_obj = flinks.create_link(
        aid, target_url="https://selar.com/9198zy3x5c", label="The Clear Skin Reset",
        product="The Clear Skin Reset", price=12.99,
    )
    slug = link_obj["slug"]
    r_clk = client_http.get(f"/l/{slug}?s=ad&ad_id={all_ads[0]['id']}&fbclid=IwAR_TestClick_99",
                            follow_redirects=False)
    check("/l/{slug} captures ad_id + fbclid & redirects 302", r_clk.status_code == 302)
    clk_row = q1("SELECT ad_id, fbclid FROM clicks ORDER BY id DESC LIMIT 1")
    check("clicks table recorded ad_id and fbclid",
          clk_row and clk_row["ad_id"] == all_ads[0]["id"] and clk_row["fbclid"] == "IwAR_TestClick_99")

    tok = flinks.conversion_token(aid)
    r_conv = client_http.post(
        f"/c/{tok}",
        json={"value": 12.99, "currency": "USD", "product": "The Clear Skin Reset",
              "ref": "ord_9001", "slug": slug, "email": "buyer@example.com"},
    )
    check("/c/{token} attributes ad_id & fires deduplicated CAPI Purchase",
          r_conv.status_code == 200 and r_conv.json().get("ad_id") == all_ads[0]["id"])
    capi_row = q1("SELECT event_name, event_id, value_cents FROM capi_events WHERE ad_id=? ORDER BY id DESC LIMIT 1",
                  (all_ads[0]["id"],))
    check("capi_events persisted Purchase with exact value_cents",
          capi_row and capi_row["event_name"] == "Purchase" and capi_row["value_cents"] == 1299)

    r_flag = client_http.post("/api/flags", json={"ad_dry_run": True, "ad_autopilot": False})
    check("POST /api/flags toggles ad flags cleanly", r_flag.status_code == 200 and r_flag.json()["ad_dry_run"] is True)

    # ── 9. High-volume zero-duplicate Reels + Viral Sound Zone API ──────────
    for i in range(6):
        top = ("skincare", "nutrition", "energy", "fitness", "weight_loss", "wellbeing")[i]
        a_id = ex(
            """INSERT INTO articles(source_id, guid, url, title, published_at, text, excerpt, topic, word_count, fetched_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (src_id, f"hv-{i}", f"https://balancebodyblueprint.blogspot.com/2025/02/hv{i}.html",
             f"Daily {top.title()} Trap #{i+1}", t + 20 + i,
             "Detailed routine guide.", f"Deep dive on {top} #{i+1}", top, 800, t + 20 + i),
        )
        for kind, tx in (
            ("hook", f"Hidden {top} mistake number {i+1} draining your day"),
            ("mistake", f"Rushing your {top} step {i+1} before midday"),
            ("myth", f"Why common {top} rule {i+1} backfires quietly"),
            ("tip", f"Swap habit {i+1} once for steady calm energy"),
        ):
            fp_atom = hashlib.sha1(f"{kind}:{tx}".encode()).hexdigest()[:16]
            ex(
                """INSERT INTO atoms(article_id, account_id, kind, text, support, topic, quality, fingerprint, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (a_id, aid, kind, tx, f"Practical shift {i+1}", top, 0.85, fp_atom, t),
            )

    # One day cannot hold six Reels: the cadence caps a day at four, and a run
    # late in the evening has only the slots left between now and the end of
    # the posting window -- which made this assertion depend on the clock. Ask
    # across three days, where the room exists whatever time it is run.
    r_plan = client_http.post(f"/api/accounts/{aid}/plan", json={"count": 6, "format": "reel", "days": 3})
    pdata = r_plan.json()
    created_ids = pdata.get("post_ids") or []
    check("high-volume Reel batch creates multiple unique Reels",
          r_plan.status_code == 200 and len(created_ids) >= 5, f"got {pdata}")
    check("a Reel batch never exceeds the daily cadence cap",
          all(n <= 4 for n in _reels_per_day(aid)),
          f"per day: {_reels_per_day(aid)}")
    fps = [r["story_fp"] for r in q("SELECT story_fp FROM posts WHERE id IN (%s)" % ",".join("?" * len(created_ids)), created_ids)]
    check("all queued batch Reels have distinct story_fp (zero duplicates)",
          len(fps) == len(set(fps)) and all(fps), f"fps={fps}")

    r_zone = client_http.get(f"/api/accounts/{aid}/audio/search?limit=10")
    zdata = r_zone.json()
    check("GET /api/accounts/{aid}/audio/search returns Viral Sound Zone tracks",
          r_zone.status_code == 200 and len(zdata.get("tracks") or []) >= 4, f"got {zdata}")
    pick_aid = zdata["tracks"][0]["audio_id"]
    r_pin = client_http.post(f"/api/posts/{created_ids[0]}/audio", json={"audio_id": pick_aid, "mix_mode": "voice_bed"})
    check("POST /api/posts/{pid}/audio pins selected viral sound cleanly",
          r_pin.status_code == 200 and r_pin.json().get("audio", {}).get("audio_id") == pick_aid)

    # ── 10. Mixed Reel+Carousel batch, DM conversion pitch & shareable report ──
    # The carousel is a weekly comparison cell, so a window shorter than a week
    # may legitimately contain none of it. Plan across one.
    r_mix = client_http.post(f"/api/accounts/{aid}/plan", json={"count": 5, "mode": "mixed", "days": 7})
    mix_data = r_mix.json()
    check("mixed planner creates both Reels and Carousels with zero dupes",
          r_mix.status_code == 200 and mix_data.get("created", 0) >= 2 and mix_data.get("formats", {}).get("carousel", 0) >= 1,
          f"got {mix_data}")
    carousel_id = next(
        (pid for pid in (mix_data.get("post_ids") or [])
         if (q1("SELECT format FROM posts WHERE id=?", (pid,)) or {"format": ""})["format"] == "carousel"),
        0,
    )
    if carousel_id:
        from cadence import pipeline as _pip  # noqa: E402
        check("pipeline.render_post renders Carousels cleanly without UnboundLocalError",
              _pip.render_post(carousel_id))

    dm_pitch = dm._build_pitch_reply("Clean Eating & Meal Prep Playbook", " ($16.99)", "https://ex.test/l/pb", ["nutrition"])
    check("DM pitch delivers benefit bullets + access link",
          "Inside you get:" in dm_pitch and "sugar aliases" in dm_pitch and "https://ex.test/l/pb" in dm_pitch)

    r_rep = client_http.get(f"/api/accounts/{aid}/report")
    rep_json = r_rep.json()
    check("GET /api/accounts/{aid}/report returns structured pitch & showcase metrics",
          r_rep.status_code == 200 and bool(rep_json.get("pitch_text")) and bool(rep_json.get("report_token")))
    r_pub = client_http.get(f"/r/{rep_json['report_token']}")
    check("GET /r/{token} serves standalone printable HTML results pitch deck",
          r_pub.status_code == 200 and "Results &amp; Growth Pitch" in r_pub.text)

    r_cat = client_http.post(f"/api/accounts/{aid}/sync-catalog")
    check("POST /api/accounts/{aid}/sync-catalog wires links and DM triggers",
          r_cat.status_code == 200 and r_cat.json().get("ok") is True)

    # ── 11. Studio Observatory, Timing Brain & Anti-Spam Shield APIs ────────
    r_st = client_http.get(f"/api/accounts/{aid}/studio")
    st_json = r_st.json()
    check("GET /api/accounts/{aid}/studio returns brain, shield, and showcase",
          r_st.status_code == 200
          and len(st_json.get("brain", {}).get("hours", [])) == 24
          and len(st_json.get("brain", {}).get("best_windows", [])) >= 1
          and st_json.get("shield", {}).get("status") in ("healthy", "caution")
          and len(st_json.get("pipeline", {}).get("showcase", [])) >= 1,
          f"keys={list(st_json.keys())}")

    r_opt = client_http.post(f"/api/accounts/{aid}/brain/optimize-times", json={})
    check("POST /api/accounts/{aid}/brain/optimize-times rebalances slots cleanly",
          r_opt.status_code == 200 and r_opt.json().get("ok") is True)

    from cadence.instagram import ratelimit as _rl  # noqa: E402
    _rl.trigger_cooldown(aid, "publish", "Too many requests", minutes=30)
    check("/studio reports cooldown state when shield pauses publishing",
          client_http.get(f"/api/accounts/{aid}/studio").json().get("shield", {}).get("status") == "cooldown")
    r_clr = client_http.post(f"/api/accounts/{aid}/shield/clear", json={})
    check("POST /api/accounts/{aid}/shield/clear resets cooldown back to healthy",
          r_clr.status_code == 200 and r_clr.json().get("shield", {}).get("status") in ("healthy", "caution"))

    print(f"\nAds/GIF/HyperFrames checks: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
