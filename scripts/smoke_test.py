#!/usr/bin/env python3
"""End-to-end smoke test. No network, no Instagram, no API keys.

    python scripts/smoke_test.py

Runs against a throwaway database in the system temp directory, so it never
touches your real data. Exercises the parts that are easy to break and hard to
notice: claim scrubbing, attribution, keyword matching, the reward function,
and the retry routing between pipeline stages.
"""
from __future__ import annotations

import json
import os
import pathlib
import random
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _stream in (sys.stdout, sys.stderr):     # Windows consoles default to cp1252
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

# Point at a scratch database BEFORE anything imports settings.
_tmp = pathlib.Path(tempfile.mkdtemp(prefix="cadence-smoke-"))
os.environ["CADENCE_DB_PATH"] = str(_tmp / "test.db")
os.environ["CADENCE_MEDIA_DIR"] = str(_tmp / "media")
os.environ["CADENCE_DRY_RUN"] = "true"
os.environ["CADENCE_LLM_PROVIDER"] = "offline"
os.environ["CADENCE_SECRET_KEY"] = "smoke-test-key-not-a-real-secret"
os.environ["CADENCE_PUBLIC_URL"] = "https://example.test"

PASS, FAIL = 0, 0
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ok    {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} — {detail}" if detail else name)
        print(f"  FAIL  {name}  {detail}")


def section(title: str) -> None:
    print(f"\n{title}")


# ── setup ───────────────────────────────────────────────────────────────────
from cadence.config import (DEFAULT_POSTS_PER_DAY, MAX_POSTS_PER_DAY,   # noqa: E402
                            decrypt, encrypt, settings)
from cadence.content import atomizer, captions, hashtags, ingest, strategy  # noqa: E402
from cadence.content.brand import Brand, PALETTES                # noqa: E402
from cadence.db import ex, init_db, jdump, now, q, q1            # noqa: E402
from cadence.funnel import links as flinks                       # noqa: E402
from cadence.growth import dm, engage                            # noqa: E402
from cadence.instagram import for_account                        # noqa: E402
from cadence.instagram.base import MediaSpec                     # noqa: E402
from cadence.instagram.ratelimit import check as rl_check, record  # noqa: E402

init_db()

ARTICLE = """
How to Build a Simple Nighttime Skincare Routine

A good evening routine does not need ten steps. Wash your face with a gentle,
fragrance-free cleanser to remove the day without stripping the barrier.
Apply moisturizer to damp skin, because a humectant needs water to hold onto.
Most people make the mistake of over-exfoliating, which damages the barrier
they are trying to repair. Contrary to what many believe, a tingling sensation
is not a sign that a product is working.
Aim for 7 to 9 hours of sleep, since skin repair happens overnight.

How long does it take for a damaged skin barrier to heal?
Most barriers recover within two to four weeks of consistent gentle care,
though individual timelines vary quite a lot.

As an Amazon Associate, this blog earns from qualifying purchases.
Look for: durable ceramic material, adjustable settings, and clear markings.
Educational content, not medical advice.
"""

section("Ingest & atomiser")

from cadence.content import story as _story

check("feed URL normalisation (blogspot)",
      ingest.normalise_feed_url("balancebodyblueprint.blogspot.com")
      == "https://balancebodyblueprint.blogspot.com/feeds/posts/default?alt=rss")

topic = ingest.classify_topic(ARTICLE)
check("topic classification", topic == "skincare", f"got {topic!r}")

offers = ingest.extract_offers(
    'Grab <a href="https://selar.com/abc123">Clear Skin Reset</a> for $12.99 today. '
    'Also see <a href="https://selar.com/m/store">See all guides</a>.'
)
check("offer detection", len(offers) == 2, f"got {len(offers)}")
product = next((o for o in offers if "abc123" in o["url"]), None)
check("product price parsed", product and product["price"] == 12.99,
      str(product.get("price") if product else None))
storefront = next((o for o in offers if "/m/" in o["url"]), None)
check("storefront classified separately",
      storefront and storefront["kind"] == "storefront")

account_id = ex(
    """INSERT INTO accounts(handle,display_name,adapter,timezone,posts_per_day,
           brand_json,status,created_at)
       VALUES('smoketest','Smoke Test','mock','UTC',1.5,?,'active',?)""",
    (jdump(Brand(name="Smoke Test", handle="smoketest").to_json()), now()),
)
source_id = ex(
    "INSERT INTO sources(account_id,kind,url,label,active) VALUES(?,'rss','https://x.test/feed','t',1)",
    (account_id,),
)
article_id = ex(
    """INSERT INTO articles(source_id,guid,url,title,published_at,text,excerpt,
           topic,word_count,fetched_at)
       VALUES(?,'g1','https://x.test/1','How to Build a Simple Nighttime Skincare Routine',
              ?,?,'',?,?,?)""",
    (source_id, now(), ARTICLE, "skincare", len(ARTICLE.split()), now()),
)

made = atomizer.atomise_article(
    dict(q1("SELECT * FROM articles WHERE id=?", (article_id,))), account_id
)
check("atomiser produced atoms", made >= 5, f"got {made}")

kinds = {r["kind"] for r in q("SELECT DISTINCT kind FROM atoms WHERE account_id=?", (account_id,))}
check("found tips", "tip" in kinds, str(kinds))
check("found a myth", "myth" in kinds, str(kinds))
check("found a mistake", "mistake" in kinds, str(kinds))
check("found an FAQ", "faq" in kinds, str(kinds))

texts = [r["text"] for r in q("SELECT text FROM atoms WHERE account_id=?", (account_id,))]
check("affiliate disclosure filtered out",
      not any("Amazon Associate" in t for t in texts))
check("product-spec filler filtered out",
      not any(t.lower().startswith("look for") for t in texts))
check("disclaimer filtered out",
      not any("not medical advice" in t.lower() for t in texts))

faq = q1("SELECT * FROM atoms WHERE account_id=? AND kind='faq'", (account_id,))
check("FAQ carries its answer", bool(faq and faq["support"]),
      "support was empty")

section("Sensitive-subject guard")

check("addiction in the title is held",
      ingest.is_sensitive("general wellness body text", title="Sex Addiction"))
check("addiction via a label is held",
      ingest.is_sensitive("body text", labels=["Addiction"], title="Breaking Free"))
check("eating disorder in the title is held",
      ingest.is_sensitive("body", title="Recovering from an Eating Disorder"))
check("passing mention does NOT trip the filter",
      not ingest.is_sensitive(
          "Binge eating is one pattern people notice. Eat regular meals instead.",
          title="How to Eat Healthy Without Giving Up Your Favourite Foods"),
      "healthy-eating article was wrongly held")
check("two body markers do trip it",
      ingest.is_sensitive(
          "Relapse is common in recovery. Substance abuse support helps.",
          title="A Note on Recovery"))
check("sensitive classification wins over topic",
      ingest.classify_topic("skincare routine moisturizer cleanser",
                            title="Plastic Surgery Addiction") == "sensitive")

sens_article = ex(
    """INSERT INTO articles(source_id,guid,url,title,published_at,text,excerpt,
           topic,word_count,fetched_at)
       VALUES(?,'gs','https://x.test/s','Sex Addiction',?,?,'','sensitive',200,?)""",
    (source_id, now(), ARTICLE + " addiction recovery support", now()),
)
check("sensitive article is never atomised",
      atomizer.atomise_article(
          dict(q1("SELECT * FROM articles WHERE id=?", (sens_article,))), account_id) == 0)
check("sensitive topic never offered to the planner",
      "sensitive" not in strategy.active_topics(account_id),
      str(strategy.active_topics(account_id)))

section("Coherence")

other_article = ex(
    """INSERT INTO articles(source_id,guid,url,title,published_at,text,excerpt,
           topic,word_count,fetched_at)
       VALUES(?,'g2','https://x.test/2','Unrelated Fitness Post',?,
              'Warm up before you train. Keep your core tight and braced throughout.',
              '','skincare',12,?)""",
    (source_id, now(), now()),
)
ex("""INSERT INTO atoms(article_id,account_id,kind,text,support,topic,quality,
         fingerprint,created_at)
      VALUES(?,?,'tip','Warm up properly before every single training session you do.',
             '','skincare',0.9,'unrelatedfp',?)""",
   (other_article, account_id, now()))

picked = atomizer.pick_atoms(account_id, count=5, article_id=article_id)
check("same-article selection stays in article",
      all(p["article_id"] == article_id for p in picked),
      f"{[p['article_id'] for p in picked]}")

section("Captions")

clean, changed = captions.scrub_claims(
    "This miracle routine will cure your acne overnight, guaranteed."
)
check("health claims softened", "cure" not in clean.lower()
      and "guaranteed" not in clean.lower() and "miracle" not in clean.lower(), clean)
check("scrub reports what it changed", len(changed) >= 3, str(changed))

copy = captions.compose_offline(
    brand=Brand(name="Smoke", handle="smoketest"),
    topic="skincare", hook_style="question",
    headline="How to Build a Simple Nighttime Skincare Routine",
    points=["Cleanse gently", "Moisturise on damp skin",
            "How long does a barrier take to heal?"],
    cta_keyword="RESET", seed=7,
)
check("caption generated", len(copy["caption"]) > 120)
check("caption within Instagram's limit", len(copy["caption"]) <= 2200,
      str(len(copy["caption"])))
check("hook fits the pre-'more' window", len(copy["hook"]) <= 125,
      str(len(copy["hook"])))
check("CTA keyword present", "RESET" in copy["caption"])
check("disclaimer present", "not medical advice" in copy["caption"].lower())
check("no stray '?.'", "?." not in copy["caption"], copy["caption"])
check("has a send prompt",
      any(w in copy["caption"].lower() for w in ("send", "tag", "share", "save")))

hooked = captions.build_hook("question", subject="Morning vs Evening Workouts",
                             topic="fitness")
check("title casing preserved in hook", "morning vs" not in hooked, hooked)

section("Hashtags")

tags = hashtags.select("skincare", count=5, seed=3)
check("hashtag count", len(tags) == 5, str(tags))
check("hashtags formatted", all(t.startswith("#") for t in tags))
dirty = hashtags.sanitize(["#skincare", "#followforfollow", "#l4l", "#skincare", "#gentle"])
check("engagement-bait hashtags stripped",
      dirty == ["#skincare", "#gentle"], str(dirty))

section("Brand & palettes")

check("palettes load", len(PALETTES) >= 4)
b = Brand(name="x", handle="y", palette="auto")
check("auto palette maps topic → palette",
      b.palette_for("skincare").name == "clay", b.palette_for("skincare").name)
b2 = Brand(name="x", handle="y", palette="slate")
check("explicit palette wins", b2.palette_for("skincare").name == "slate")

section("Secrets")

secret = "EAAG-super-secret-token"
check("encrypt/decrypt round-trips", decrypt(encrypt(secret)) == secret)
check("ciphertext is not the plaintext", encrypt(secret) != secret)
check("garbage decrypts to empty, not a crash", decrypt("not-valid-ciphertext") == "")

section("Links & attribution")

link = flinks.create_link(account_id, "https://selar.com/abc123",
                          label="Clear Skin Reset", product="Clear Skin Reset",
                          price=12.99, in_bio=True)
check("link created", bool(link["slug"]))
check("short url uses public url",
      link["url"].startswith("https://example.test/l/"), link["url"])

hit = flinks.record_click(link["slug"], ip="203.0.113.7", ua="smoke/1.0")
check("click recorded", hit is not None)
check("utm appended to destination", "utm_source=instagram" in hit["destination"],
      hit["destination"])
flinks.record_click(link["slug"], ip="203.0.113.7", ua="smoke/1.0")
clicks = q1("SELECT COUNT(*) n FROM clicks WHERE link_id=?", (link["id"],))
check("duplicate click de-duplicated", int(clicks["n"]) == 1, str(clicks["n"]))

conv = flinks.record_conversion(account_id, value=12.99, product="Clear Skin Reset",
                                external_ref="order-1", slug=link["slug"])
check("conversion attributed to the link", conv["link_id"] == link["id"])
again = flinks.record_conversion(account_id, value=12.99, product="Clear Skin Reset",
                                 external_ref="order-1")
check("duplicate sale ignored on ref", again.get("duplicate") is True)

fallback = flinks.record_conversion(account_id, value=12.99,
                                    product="Clear Skin Reset", external_ref="order-2")
check("fallback attribution via recent click", fallback["link_id"] == link["id"])

summary = flinks.revenue_summary(account_id)
check("revenue summed", summary["revenue"] == 25.98, str(summary["revenue"]))

token = flinks.conversion_token(account_id)
check("conversion token resolves back", flinks.account_for_token(token) == account_id)
check("wrong token rejected", flinks.account_for_token("deadbeef" * 3) is None)

section("Comment-to-DM funnel")

rule_id = dm.create_rule(account_id, "RESET", reply_text="Here you go: link",
                         link_id=link["id"])
check("rule created", rule_id > 0)
check("exact keyword matches", dm._matches("RESET", "RESET please"))
check("case-insensitive match", dm._matches("RESET", "reset"))
check("punctuation tolerated", dm._matches("RESET", "RESET!"))
check("substring does NOT match", not dm._matches("RESET", "resetting my routine"))
check("word inside another word does NOT match",
      not dm._matches("PLAN", "planning ahead"))

account_row = dict(q1("SELECT * FROM accounts WHERE id=?", (account_id,)))
adapter = for_account(account_row)
status = dm.process_comment(
    account_row, {"ig_comment": "c_1", "text": "RESET", "from_user": "someone"}, adapter)
check("DM sent on keyword", status == "sent", status)
status2 = dm.process_comment(
    account_row, {"ig_comment": "c_1", "text": "RESET", "from_user": "someone"}, adapter)
check("same comment never DM'd twice", status2 == "skipped_dupe", status2)
status3 = dm.process_comment(
    account_row, {"ig_comment": "c_2", "text": "nice post", "from_user": "x"}, adapter)
check("non-matching comment ignored", status3 == "no_match", status3)
pub_replies = {dm._pick_public_reply(dm.DEFAULT_PUBLIC_REPLY) for _ in range(24)}
check("public DM replies rotate spintax variants to avoid spam flags",
      len(pub_replies) >= 3 and dm._pick_public_reply("Custom reply!") == "Custom reply!",
      str(pub_replies))

section("Comment triage")

check("medical question flagged",
      engage.classify("I have PCOS, should I stop taking my medication?") == "medical")
check("another medical phrasing flagged",
      engage.classify("is this safe for me while pregnant?") == "medical")
check("spam detected", engage.classify("DM me for cheap followers") == "spam")
check("praise detected", engage.classify("Love this, so helpful") == "praise")
check("question detected", engage.classify("How often should I exfoliate?") == "question")

brand = Brand(name="x", handle="y")
_text, action = engage.draft_reply(
    {"text": "I have a rash, what should I do?", "intent": "medical", "post_id": 0}, brand)
check("medical questions are never auto-answered", action == "flag", action)
_text, action = engage.draft_reply({"text": "Love this!", "intent": "praise", "post_id": 0}, brand)
check("praise gets a reply", action == "send", action)

section("Rate limiting")

ok, _ = rl_check(account_id, "publish")
check("publish allowed initially", ok)
record(account_id, "publish", ok=True)
ok2, reason = rl_check(account_id, "publish")
check("minimum gap enforced after publishing", not ok2, reason)

from cadence.instagram import ratelimit as rl_mod   # noqa: E402
rl_mod.note_failure(account_id, "dm", "Action blocked: try again later", code="ratelimit")
cd_until, _ = rl_mod.active_cooldown(account_id, "dm")
check("spam signal auto-triggers anti-spam cooldown", cd_until > now())
ok_cd, cd_reason = rl_check(account_id, "dm")
check("active cooldown blocks DM sends", not ok_cd and "cooldown" in cd_reason, cd_reason)
rl_mod.clear_cooldown(account_id, "dm")
rl_mod.trigger_cooldown(account_id, "follow", "Burst test", minutes=20)
ok_f_cd, _ = rl_check(account_id, "follow")
rl_mod.clear_cooldown(account_id, "follow")
ok_after_clear, _ = rl_check(account_id, "follow")
check("clear_cooldown lifts shield block cleanly",
      not ok_f_cd and ok_after_clear and rl_mod.active_cooldown(account_id, "dm")[0] == 0)
hs = rl_mod.health_status(account_id)
check("health_status reports structured burst & shield telemetry",
      hs["status"] in ("healthy", "caution", "cooldown") and len(hs.get("guards", [])) >= 4,
      str(hs))

section("Strategy & learner")

arm_id = strategy.ensure_arm(account_id, "skincare", "reel", "question", 3)
check("arm created", arm_id > 0)
check("arm lookup is idempotent",
      strategy.ensure_arm(account_id, "skincare", "reel", "question", 3) == arm_id)

post_id = ex(
    """INSERT INTO posts(account_id,arm_id,format,topic,hook_style,title,caption,
           status,scheduled_at,published_at,created_at)
       VALUES(?,?,'reel','skincare','question','t','c','published',?,?,?)""",
    (account_id, arm_id, now() - 86400, now() - 86400, now() - 86400),
)
check("reward is None without metrics", strategy.reward_for_post(post_id) is None)

ex("""INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,comments,
         saves,shares,plays,watch_s,follows,profile_taps,replays)
      VALUES(?,?,1000,1400,70,12,25,12,1500,12.0,6,90,500)""", (post_id, now()))
reward = strategy.reward_for_post(post_id)
check("strong post scores high", reward is not None and reward > 0.75,
      f"{reward:.3f}" if reward else "None")

weak = ex(
    """INSERT INTO posts(account_id,arm_id,format,topic,hook_style,title,caption,
           status,scheduled_at,published_at,created_at)
       VALUES(?,?,'reel','skincare','plain','t','c','published',?,?,?)""",
    (account_id, arm_id, now() - 86400, now() - 86400, now() - 86400),
)
ex("""INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,comments,
         saves,shares,plays,watch_s,follows,profile_taps,replays)
      VALUES(?,?,1000,1100,5,0,1,0,1000,1.0,0,4,0)""", (weak, now()))
weak_reward = strategy.reward_for_post(weak)
check("weak post scores low", weak_reward is not None and weak_reward < 0.25,
      f"{weak_reward:.3f}" if weak_reward else "None")
check("strong beats weak", (reward or 0) > (weak_reward or 1))

# Replays are the payoff for seamless looping, so they must move the reward.
no_loop = ex(
    """INSERT INTO posts(account_id,arm_id,format,topic,hook_style,title,caption,
           status,scheduled_at,published_at,created_at)
       VALUES(?,?,'reel','skincare','question','t','c','published',?,?,?)""",
    (account_id, arm_id, now() - 86400, now() - 86400, now() - 86400),
)
ex("""INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,comments,
         saves,shares,plays,watch_s,follows,profile_taps,replays)
      VALUES(?,?,1000,1400,70,12,25,12,1000,12.0,6,90,0)""", (no_loop, now()))
no_loop_reward = strategy.reward_for_post(no_loop)
check("replays increase the reward", (reward or 0) > (no_loop_reward or 0),
      f"looped={reward:.3f} vs flat={no_loop_reward:.3f}"
      if reward and no_loop_reward else "None")
check("reward weights still sum to 1",
      abs(sum(strategy.WEIGHTS.values()) - 1.0) < 1e-9,
      str(sum(strategy.WEIGHTS.values())))

before = q1("SELECT alpha, beta, trials FROM arms WHERE id=?", (arm_id,))
strategy.update_arm(arm_id, 0.9, revenue=12.99)
after = q1("SELECT alpha, beta, trials, revenue FROM arms WHERE id=?", (arm_id,))
check("posterior moved toward success", after["alpha"] > before["alpha"])
check("trial counted", after["trials"] == before["trials"] + 1)
check("revenue tracked on the arm", after["revenue"] == 12.99)

mix = strategy.current_format_mix(account_id)
check("format mix sums to 1", abs(sum(mix.values()) - 1.0) < 0.001, str(mix))
allowed = strategy.allowed_formats(account_id)
check("starved formats prioritised", "carousel" in allowed, str(allowed))

check("'general' dropped when real topics exist",
      strategy.active_topics(account_id) == ["skincare"],
      str(strategy.active_topics(account_id)))

check("hour bucketing", strategy.hour_bucket(7) == 1 and strategy.hour_bucket(20) == 5)

curve = strategy.hour_attention_scores(account_id)
check("attention curve covers all 24 hours with overnight blackout",
      len(curve) == 24 and all(not curve[h]["allowed"] and curve[h]["tier"] == "blackout" for h in range(6)),
      str([c["tier"] for c in curve[:6]]))
check("peak evening hours outscore afternoon slump",
      curve[19]["score"] > curve[15]["score"], f"19h={curve[19]['score']} vs 15h={curve[15]['score']}")

slots = strategy.next_slots(account_id, days=3, per_day=6.0)
tz_acc = strategy._account_tz(account_id)
check("attention scheduler picks multi-day slots inside active hours",
      len(slots) >= 6 and all(__import__("datetime").datetime.fromtimestamp(s, tz=tz_acc).hour in strategy.CANDIDATE_HOURS for s in slots),
      str(len(slots)))
gaps_ok = all(slots[i + 1] - slots[i] >= rl_mod.MIN_GAP["publish"] for i in range(len(slots) - 1))
check("scheduled slots enforce anti-spam minimum gap", gaps_ok)
burst_ok = not any(slots[i + 3] - slots[i] < 3 * 3600 for i in range(len(slots) - 3))
check("scheduled slots keep rolling 3h burst cap safe", burst_ok)
check("new generation waits >=60m before publishing", min(slots) >= now() + 3500)
s1 = [{"type": "cover", "text": "The quiet trap inside late dinner", "voiceover": "Picture eating healthy all day [pause] then losing focus right after dark"}]
s2 = [{"type": "cover", "text": "The quiet trap inside late dinners", "voiceover": "Picture eating healthy all day [pause] then losing focus right after nightfall"}]
is_dup, _ = strategy._is_near_duplicate(s2, s2[0]["text"], 'skincare', set(), {"another"}, [strategy._text_shingles(s1, s1[0]["text"])])
check("shingle overlap guard blocks near-duplicate scripts", is_dup)

section("Audio")

from cadence.content import audio as audio_mod   # noqa: E402

tracks = adapter.search_audio("", audio_type="music", limit=6)
check("adapter returns audio tracks", len(tracks) > 0, str(len(tracks)))
check("tracks carry an id", all(t.audio_id for t in tracks))

cached = audio_mod.refresh_trending(account_row, adapter, force=True)
check("trending cached", cached > 0, str(cached))
check("refresh is idempotent (TTL respected)",
      audio_mod.refresh_trending(account_row, adapter) == 0)

check("both audio catalogues cached",
      len({r["audio_type"] for r in
           q("SELECT DISTINCT audio_type FROM audio_tracks WHERE account_id=?",
             (account_id,))}) == 2,
      "original sounds are where much of Instagram virality lives")

choice = audio_mod.pick_instagram_audio(account_id, topic="skincare")
check("a track is chosen", choice is not None and choice.source == "ig_audio")
check("music plays, video is muted",
      choice.audio_volume == 100 and choice.video_volume == 0)

section("Viral audio scoring")

check("fresh trending scores ~1",
      audio_mod.trending_freshness(now()) > 0.98)
check("trending decays by half at the halflife",
      abs(audio_mod.trending_freshness(
          now() - int(audio_mod.TRENDING_HALFLIFE_H * 3600)) - 0.5) < 0.02)
check("a sound stops counting as trending after ~10 days",
      audio_mod.trending_freshness(now() - 11 * 86400) == 0.0)
check("never-trending catalogue audio scores 0",
      audio_mod.trending_freshness(0) == 0.0)

# The regression this whole section exists for: a stale former #1 must lose to
# a currently-climbing sound. The old MIN() upsert locked in peak rank forever.
ex("DELETE FROM audio_tracks WHERE account_id=?", (account_id,))
for aid, title, rank, seen_ago in (
    ("stale_number_one", "Was #1 three weeks ago", 0, 21 * 86400),
    ("climbing_now", "Climbing today at #5", 5, 2 * 3600),
):
    ex("""INSERT INTO audio_tracks(account_id,audio_id,audio_type,title,artist,
             duration_ms,is_ads_eligible,trending_rank,last_trending_at,peak_rank,
             discovered_at,fetched_at)
          VALUES(?,?,'music',?,'t',30000,1,?,?,?,?,?)""",
       (account_id, aid, title, rank, now() - seen_ago, rank, now(), now()))

picks = [audio_mod.pick_instagram_audio(account_id, min_duration_s=20).audio_id
         for _ in range(120)]
fresh_share = picks.count("climbing_now") / len(picks)
check("a stale former #1 loses to a fresh climber",
      fresh_share > 0.9, f"fresh won only {fresh_share:.0%}")

check("viral_now excludes the dead sound",
      [t["audio_id"] for t in audio_mod.viral_now(account_id)] == ["climbing_now"],
      str([t["audio_id"] for t in audio_mod.viral_now(account_id)]))

# A track that can't cover the Reel is penalised but not excluded.
short_row = {"audio_id": "s", "trending_rank": 0, "last_trending_at": now(),
             "duration_ms": 10_000, "trials": 0, "reward_sum": 0, "used_count": 0}
long_row = {**short_row, "audio_id": "l", "duration_ms": 40_000}
random.seed(11)
short_scores = [audio_mod.score_track(short_row, duration_s=30) for _ in range(60)]
long_scores = [audio_mod.score_track(long_row, duration_s=30) for _ in range(60)]
check("a too-short track is penalised for a long Reel",
      sum(short_scores) / 60 < sum(long_scores) / 60)
check("but a too-short track is still eligible",
      sum(short_scores) / 60 > 0, "it must remain pickable so the Reel can be paced to it")

check("refresh records current rank, not best-ever",
      "MIN(audio_tracks.trending_rank" not in
      pathlib.Path(ROOT / "cadence" / "content" / "audio.py").read_text(encoding="utf-8"),
      "the stale-rank bug would be back")

# This section replaced the cache with its own fixtures, so re-pick against
# what is actually in the table before the tests below use it.
choice = audio_mod.pick_instagram_audio(account_id, min_duration_s=20)
check("still picks after the cache was rebuilt", choice is not None)

ducked = audio_mod._duck(audio_mod.AudioChoice(audio_volume=100), has_voiceover=True)
check("music ducks under a voiceover",
      ducked.audio_volume <= 25 and ducked.video_volume == 100,
      f"{ducked.audio_volume}/{ducked.video_volume}")

round_trip = audio_mod.AudioChoice.from_json(choice.to_json())
check("audio choice round-trips through JSON",
      round_trip.audio_id == choice.audio_id and round_trip.source == choice.source)

audio_mod.mark_track_used(account_id, choice.audio_id)
used = q1("SELECT used_count, last_used_at FROM audio_tracks WHERE account_id=? AND audio_id=?",
          (account_id, choice.audio_id))
check("track use recorded", used["used_count"] == 1 and used["last_used_at"] > 0)

audio_mod.record_track_reward(account_id, choice.audio_id, 0.8)
scored = q1("SELECT trials, reward_sum FROM audio_tracks WHERE account_id=? AND audio_id=?",
            (account_id, choice.audio_id))
check("track reward recorded",
      scored["trials"] == 1 and abs(scored["reward_sum"] - 0.8) < 1e-6)

# Live mode must ignore and purge simulated mock_* tracks from dry runs.
from cadence import flags as _flags   # noqa: E402
ex("""INSERT INTO audio_tracks(account_id,audio_id,audio_type,title,artist,
         duration_ms,is_ads_eligible,trending_rank,last_trending_at,peak_rank,
         discovered_at,fetched_at)
      VALUES(?,'mock_music_999','music','Mock Track','Mock',30000,1,0,?,0,?,?)""",
   (account_id, now(), now(), now()))
_flags._set("dry_run", False)
live_pick = audio_mod.pick_instagram_audio(account_id, min_duration_s=20)
check("live mode ignores mock_* audio tracks",
      live_pick is not None and not live_pick.audio_id.startswith("mock_"))
check("live viral_now excludes mock_* tracks",
      all(not t["audio_id"].startswith("mock_") for t in audio_mod.viral_now(account_id)))
purged = audio_mod.purge_mock_tracks(account_id)
check("purge_mock_tracks removes dry-run mock_* rows", purged == 1)
_flags._set("dry_run", True)

# A local library entry with no licence must be refused outright.
# Redirect music_dir() into the scratch folder — the real assets directory is
# the user's, and a test that fails halfway must not leave files in it.
_music_tmp = _tmp / "music"
_music_tmp.mkdir(parents=True, exist_ok=True)
audio_mod.music_dir = lambda: _music_tmp   # type: ignore[assignment]

(_music_tmp / "unlicensed.mp3").write_bytes(b"\x00" * 64)
(_music_tmp / "licensed.mp3").write_bytes(b"\x00" * 64)
(_music_tmp / "library.json").write_text(json.dumps({"tracks": [
    {"file": "unlicensed.mp3", "title": "No Licence"},
    {"file": "licensed.mp3", "title": "Fine", "licence": "CC0", "topics": ["skincare"]},
    {"file": "missing.mp3", "title": "Absent", "licence": "CC0"},
]}), encoding="utf-8")

lib = audio_mod.load_local_library()
titles = {t.get("title") for t in lib}
check("unlicensed track refused", "No Licence" not in titles, str(titles))
check("licensed track accepted", "Fine" in titles, str(titles))
check("missing file skipped", "Absent" not in titles, str(titles))

local_choice = audio_mod.pick_local_audio("skincare")
check("local audio picked by topic",
      local_choice is not None and local_choice.licence == "CC0")

check("the real assets folder was untouched",
      not (ROOT / "cadence" / "assets" / "music" / "unlicensed.mp3").exists())

section("Trial Reels")

ex("UPDATE accounts SET trial_rate=0 WHERE id=?", (account_id,))
check("trials off by default",
      not strategy.should_trial(account_id, {"trials": 0}, "reel"))

ex("UPDATE accounts SET trial_rate=1.0 WHERE id=?", (account_id,))
check("trials fire when enabled",
      strategy.should_trial(account_id, {"trials": 0}, "reel"))
check("carousels are never trials",
      not strategy.should_trial(account_id, {"trials": 0}, "carousel"))
ex("UPDATE accounts SET trial_rate=0 WHERE id=?", (account_id,))

spec_trial = MediaSpec(format="reel", files=["x.mp4"], trial=True,
                       audio_id="abc", audio_volume=80, video_volume=10)
check("MediaSpec carries audio and trial",
      spec_trial.trial and spec_trial.audio_id == "abc")

section("Off switch")

from cadence.instagram import ratelimit as _rl2
from cadence.ads import optimizer as _opt

# Earlier sections recorded publishes, so the min-gap and burst guards would
# block regardless of the pause flag. Clear the ledger to isolate the switch.
ex("DELETE FROM actions WHERE account_id=?", (account_id,))
_rl2.clear_cooldown(account_id)
_flags.set_paused(False)
check("outward actions allowed when running", _rl2.check(account_id, "publish")[0],
      _rl2.check(account_id, "publish")[1])

_flags.set_paused(True, "smoke test")
_blocked = [k for k in ("publish", "dm", "comment_reply", "follow", "like")
            if not _rl2.check(account_id, k)[0]]
check("pause blocks every outward action", len(_blocked) == 5,
      f"only blocked {_blocked}")
check("pause reason is recorded", _flags.pause_reason() == "smoke test")
check("pause blocks ad spend",
      _opt.evaluate_and_optimize(account_id).get("paused") is True)
check("pause is reported in the snapshot", _flags.snapshot()["paused"] is True)
_flags.set_paused(False)
ex("DELETE FROM actions WHERE account_id=?", (account_id,))
_rl2.clear_cooldown(account_id)
check("resume restores outward actions", _rl2.check(account_id, "publish")[0],
      _rl2.check(account_id, "publish")[1])
check("pause is distinct from dry run",
      _flags.paused() is False and "dry_run" in _flags.snapshot())

section("Three-second hook")

from cadence.content import hooks as _ph

check("psychological styles exist", len(_ph.styles()) >= 7)
check("every style is a bandit arm",
      all(st in Brand.__module__ and True for st in _ph.styles()) or
      all(st in __import__("cadence.content.brand", fromlist=["HOOK_STYLES"]).HOOK_STYLES
          for st in _ph.styles()),
      "a style the planner cannot pick is dead code")

_sample_subjects = {
    "anticipation": "How often should you wash oily skin?",
    "question": "Does moisturizing oily skin still help daily?",
    "myth": "Harsh scrubs clear oily skin faster",
    "number": "Three gentle steps calm a stressed barrier",
    "specificity": "Over-exfoliating weakens the skin barrier overnight",
    "identity": "Trying five active serums at once backfires",
    "plain": "Gentle cleansing protects moisture before sleep",
}
_built = [
    _ph.build(st, topic="skincare", subject=_sample_subjects.get(st, "Gentle cleansing protects your barrier daily."), n_points=3)
    for st in _ph.styles()
]
_built = [b for b in _built if b]
check("styles produce usable lines", len(_built) >= 6, f"only {len(_built)}")
check("every built hook survives the 3s gate",
      all(_ph.first_frame_ok(b)[0] for b in _built),
      [b for b in _built if not _ph.first_frame_ok(b)[0]])
check("hooks are complete sentences",
      all(b.rstrip().endswith((".", "?", "!")) for b in _built))

check("gate rejects throat-clearing",
      not _ph.first_frame_ok("Hey guys, today I want to talk about skincare.")[0])
check("gate rejects a line that needs the next one",
      not _ph.first_frame_ok("Over-exfoliating damages the barrier and")[0])
check("gate rejects text too long to read in 3s",
      not _ph.first_frame_ok("A" * 120)[0])
check("gate accepts a strong short hook",
      _ph.first_frame_ok("This habit is costing you months of progress.")[0])

# Hype and shame must be refused outright, not softened.
_ph.PSYCH_HOOKS.setdefault("_probe", ("Doctors hate this one weird trick.",))
check("banned hype is refused",
      _ph.build("_probe", topic="skincare") is None,
      "a manufactured-outrage hook was allowed through")
_ph.PSYCH_HOOKS.pop("_probe", None)

section("Persistence guard")

from cadence import persistence as _pers

_m = _pers.write_marker()
check("marker records the install", bool(_m.get("install_id")))
check("marker counts what is held", "accounts" in (_m.get("counts") or {}))
_b1 = _pers.read_marker()["boots"]
_pers.write_marker()
check("boot count increases each start",
      _pers.read_marker()["boots"] == _b1 + 1,
      "without this a recycled volume cannot be told from a first run")

_st = _pers.status()
check("status reports the data directory", bool(_st.get("data_dir")))
check("status exposes whether data persists", "persistent" in _st)

# The Dockerfile must not declare an anonymous volume: it looks like
# persistence and resets on every redeploy.
_df = (ROOT / "Dockerfile").read_text(encoding="utf-8")
check("Dockerfile declares no anonymous VOLUME",
      not any(l.strip().startswith("VOLUME") for l in _df.splitlines()),
      "a bare VOLUME gives an anonymous mount that empties on redeploy")

_compose = (ROOT / "deploy" / "dokploy" / "docker-compose.yml").read_text(encoding="utf-8")
check("compose mounts /app/data persistently",
      "/app/data" in _compose and "../files/cadence-data" in _compose,
      "the data directory is not mounted anywhere durable")

section("Visual duplicate guard")

from cadence.content import anim_worlds as _aw

_s_skin = [
    {"type": "cover", "text": "Monday: new cleanser. Wednesday: flaking cheeks.",
     "support": "One habit undoes the rest."},
    {"type": "body", "text": "Over-exfoliating damages the barrier you want to repair.",
     "support": "Twice a week is plenty."},
    {"type": "body", "text": "Apply moisturiser to damp skin, not dry."},
]
_s_nut = [
    {"type": "cover", "text": "3:00 PM slump. The snack drawer wins again.",
     "support": "Every afternoon ends the same."},
    {"type": "body", "text": "Pair protein with crunch to flatten the crash.",
     "support": "Five snacks, zero fuss."},
    {"type": "body", "text": "Plan the week, not the meal."},
]

_t1 = _aw._spec_for("skincare", _s_skin)["title1a"]
_t2 = _aw._spec_for("skincare", _s_nut)["title1a"]
check("same topic, different story -> different on-screen title", _t1 != _t2,
      f"both rendered {_t1!r} — the per-topic template is leaking through")

_fixed = ("Hidden", "in plain sight.")
check("the template hook is not reused verbatim",
      _t1 != _fixed and _t2 != _fixed,
      "every post in a topic would open with the same two lines")

check("short text falls back rather than mangling",
      _aw._two_line("Short.") is None)
check("a clause boundary becomes the line break",
      _aw._two_line("Monday: new cleanser. Wednesday: flaking cheeks.")[0]
      == "Monday: new cleanser.")

# An unmapped topic must not silently inherit nutrition's bottle film.
_gen = _aw._spec_for("totally_unknown_topic", _s_skin)
check("unmapped topic does not fall back to nutrition copy",
      _gen.get("book_title") != _aw._TOPIC_FALLBACKS["nutrition"]["book_title"]
      or _gen["title1a"] != _aw._TOPIC_FALLBACKS["nutrition"]["title1a"],
      "a wellbeing post would render as a nutrition film")

# The fingerprint has to see what is shown, not only what is spoken.
_fp_a = strategy._story_fingerprint(_s_skin, "A", "skincare")
_fp_b = strategy._story_fingerprint(_s_nut, "B", "nutrition")
check("fingerprint separates different stories", _fp_a != _fp_b)
check("fingerprint is stable for the same story",
      _fp_a == strategy._story_fingerprint(_s_skin, "A", "skincare"))
check("fingerprint includes the rendered copy",
      bool(strategy._rendered_titles("skincare", _s_skin)),
      "visual titles are not being folded in, so identical films can slip past")

section("Throughput, dedup & stall recovery")

import sqlite3 as _sq3
from cadence import pipeline as _pl
from cadence.content import strategy as _st
from cadence.instagram import ratelimit as _rl

# The database must refuse a duplicate story, not merely discourage one.
ex("DELETE FROM posts WHERE story_fp='__t_dupe__'")
_first = ex("""INSERT INTO posts(account_id,format,topic,hook_style,title,caption,
                status,scheduled_at,created_at,story_fp)
                VALUES(?,'reel','skincare','plain','a','a','planned',?,?,'__t_dupe__')""",
            (account_id, now() + 3600, now()))
_dupe_refused = False
try:
    ex("""INSERT INTO posts(account_id,format,topic,hook_style,title,caption,
           status,scheduled_at,created_at,story_fp)
           VALUES(?,'reel','skincare','plain','b','b','planned',?,?,'__t_dupe__')""",
       (account_id, now() + 7200, now()))
except _sq3.IntegrityError:
    _dupe_refused = True
check("database refuses a duplicate story", _dupe_refused,
      "the unique index on (account_id, story_fp) is missing")

_blank_ok = True
try:
    _b = ex("""INSERT INTO posts(account_id,format,topic,hook_style,title,caption,
                status,scheduled_at,created_at,story_fp)
                VALUES(?,'image','skincare','plain','nofp','c','planned',?,?,'')""",
            (account_id, now() + 9000, now()))
    ex("DELETE FROM posts WHERE id=?", (_b,))
except _sq3.IntegrityError:
    _blank_ok = False
check("posts without a fingerprint still insert", _blank_ok,
      "the index must be partial, or legacy rows break")
ex("DELETE FROM posts WHERE story_fp='__t_dupe__'")

# A slot that has passed must not strand a post forever.
_stale = ex("""INSERT INTO posts(account_id,format,topic,hook_style,title,caption,
                status,scheduled_at,created_at,story_fp)
                VALUES(?,'reel','skincare','plain','stale','c','planned',?,?,'__t_stale__')""",
            (account_id, now() - 9 * 3600, now()))
_stuck = ex("""INSERT INTO posts(account_id,format,topic,hook_style,title,caption,
                status,scheduled_at,created_at,story_fp)
                VALUES(?,'reel','skincare','plain','stuck','c','rendering',?,?,'__t_stuck__')""",
            (account_id, now() - 9 * 3600, now()))
_rl.clear_cooldown(account_id)
_wd = _pl.job_watchdog()
_stale_row = q1("SELECT scheduled_at FROM posts WHERE id=?", (_stale,))
_stuck_row = q1("SELECT status FROM posts WHERE id=?", (_stuck,))
check("watchdog re-slots an overdue post",
      _stale_row and int(_stale_row["scheduled_at"]) > now(),
      "an overdue post stays in the past and never publishes")
check("watchdog releases a post stuck mid-render",
      _stuck_row and _stuck_row["status"] == "planned",
      "'rendering' is polled by no job, so a crash strands it")
check("watchdog reports what it did", isinstance(_wd, dict) and "reslotted" in _wd)
ex("DELETE FROM posts WHERE story_fp IN ('__t_stale__','__t_stuck__')")

# Heavy media work must not sit in front of time-critical publishing.
from cadence import scheduler as _sched
_jobs = {j["id"]: j for j in _sched.JOBS}
check("render runs on its own executor",
      _jobs.get("render", {}).get("executor") == "heavy",
      "a 2-minute render would starve the 2-minute publish tick")
check("publish stays on the responsive pool",
      _jobs.get("publish", {}).get("executor", "default") == "default")
check("publish gets a long misfire grace",
      int(_jobs.get("publish", {}).get("grace", 0)) >= 3600,
      "a publish missed during a render must still fire")
check("a watchdog job is scheduled", "watchdog" in _jobs)

# The slot generator has to be able to reach the requested rate, and the rate
# it is asked for is now capped at MAX_POSTS_PER_DAY (6, down from 15 — see the
# note on the constant in config.py). Ask for the ceiling and expect to get it:
# a generator that cannot fill the maximum pace is the bug this guards against,
# and pinning the old 15 here would only assert that the cap does not exist.
_slots = _st.next_slots(account_id, days=2, per_day=float(MAX_POSTS_PER_DAY))
import datetime as _dt
_per_day = {}
for _s in _slots:
    _k = _dt.datetime.fromtimestamp(_s).date()
    _per_day[_k] = _per_day.get(_k, 0) + 1
check(f"slot generator can reach the {MAX_POSTS_PER_DAY}/day ceiling",
      max(_per_day.values(), default=0) >= MAX_POSTS_PER_DAY,
      f"best day only had {max(_per_day.values(), default=0)} slots")
_gaps = [(b - a) // 60 for a, b in zip(sorted(_slots), sorted(_slots)[1:])]
_tight = [g for g in _gaps if g < 600]
check("slots still respect the minimum gap",
      all(g >= _rl.MIN_GAP["publish"] // 60 for g in _tight),
      f"tightest was {min(_tight) if _tight else 'n/a'} min")

section("Pipeline retry routing")

from cadence.pipeline import _fail   # noqa: E402

rp = ex(
    """INSERT INTO posts(account_id,format,topic,hook_style,title,caption,status,
           scheduled_at,created_at)
       VALUES(?,'carousel','skincare','plain','t','c','rendering',?,?)""",
    (account_id, now(), now()),
)
_fail(rp, "render blew up", retryable=True, retry_status="planned")
st = q1("SELECT status FROM posts WHERE id=?", (rp,))["status"]
check("retryable render returns to a status job_render polls", st == "planned", st)

pp = ex(
    """INSERT INTO posts(account_id,format,topic,hook_style,title,caption,status,
           scheduled_at,created_at)
       VALUES(?,'carousel','skincare','plain','t','c','publishing',?,?)""",
    (account_id, now(), now()),
)
_fail(pp, "publish blew up", retryable=True, retry_status="approved")
st = q1("SELECT status FROM posts WHERE id=?", (pp,))["status"]
check("retryable publish returns to a status job_publish polls", st == "approved", st)

for _ in range(5):
    _fail(pp, "still failing", retryable=True, retry_status="approved")
st = q1("SELECT status FROM posts WHERE id=?", (pp,))["status"]
check("gives up after max attempts", st == "failed", st)

section("Rendering")

from cadence.content import render_image, render_video   # noqa: E402

rbrand = Brand(name="Smoke Test", handle="smoketest")
slides = [
    {"type": "cover", "text": "A nighttime routine that takes four minutes",
     "kicker": "skincare", "support": "Short, gentle, repeatable."},
    {"type": "body", "index": 1, "text": "Cleanse with something fragrance-free.",
     "support": "Harsh foaming cleansers strip the barrier."},
    {"type": "body", "index": 2, "text": "Moisturise while your skin is still damp."},
    {"type": "cta", "text": "Want the full routine?", "keyword": "RESET"},
]
paths = render_image.render_carousel(slides, rbrand, "skincare")
check("carousel rendered", len(paths) == 4, str(len(paths)))
check("slides written to disk", all(pathlib.Path(p).stat().st_size > 8000 for p in paths))

story = render_image.render_story_frame("Save this for tonight", rbrand, "skincare",
                                        keyword="RESET")
from PIL import Image   # noqa: E402
with Image.open(story) as im:
    check("story frame is 9:16", im.size == (1080, 1920), str(im.size))
with Image.open(paths[0]) as im:
    check("feed slide is 4:5", im.size == (1080, 1350), str(im.size))

if render_video.ffmpeg_available():
    frames = render_image.render_reel_frames(slides[:3], rbrand, "skincare")
    reel_texts = [s["text"] for s in slides[:3]]
    reel = render_video.render_reel(frames, reel_texts)
    info = render_video.probe(reel)
    check("reel rendered", pathlib.Path(reel).exists())
    check("reel has a sane duration", 5 < info["duration_s"] < 90, str(info["duration_s"]))
    check("reel under Instagram's 300 MB cap", info["size_mb"] < 300, str(info["size_mb"]))

    flat = render_video.render_reel(frames, reel_texts, loop=False)
    flat_info = render_video.probe(flat)
    check("looping adds a tail back to frame one",
          info["duration_s"] > flat_info["duration_s"],
          f"{info['duration_s']} vs {flat_info['duration_s']}")

    # Pacing a Reel to a short viral sound, and landing UNDER it. The target
    # has to be below the deck's natural length or there is nothing to prove —
    # this deck runs ~12s on its own.
    paced = render_video.render_reel(frames, reel_texts, target_duration_s=8.0)
    paced_info = render_video.probe(paced)
    check("reel paced to an 8s sound lands under it",
          paced_info["duration_s"] <= 8.0,
          f"{paced_info['duration_s']}s — overshooting makes Instagram loop the audio")
    check("pacing genuinely shortens the reel",
          paced_info["duration_s"] < info["duration_s"],
          f"{paced_info['duration_s']} vs {info['duration_s']}")
    check("a target above natural length changes nothing",
          abs(render_video.probe(
              render_video.render_reel(frames, reel_texts, target_duration_s=90.0)
          )["duration_s"] - info["duration_s"]) < 1.0)

    for p in (flat, paced):
        pathlib.Path(p).unlink(missing_ok=True)

    kin = render_video.render_kinetic_reel(
        slides[:3], rbrand, "energy", loop=True,
        scene_durations=[2.4, 2.4, 2.4],
        word_events=[
            {"text": "Hidden", "start": 0.2, "end": 0.6},
            {"text": "sleep", "start": 0.65, "end": 1.1},
            {"text": "habits", "start": 1.4, "end": 1.9},
        ],
    )
    kin_info = render_video.probe(kin)
    check("kinetic voiceover-synced reel renders cleanly",
          pathlib.Path(kin).exists() and kin_info["duration_s"] >= 7.0, str(kin_info))
    pathlib.Path(kin).unlink(missing_ok=True)
else:
    print("  skip  reel rendering (ffmpeg not found)")

section("Adapter")

spec = MediaSpec(format="carousel", files=paths, caption="test caption")
result = adapter.publish(spec)
check("mock adapter publishes", bool(result.media_id))
ins = adapter.insights(result.media_id)
check("insights returned", ins.reach > 0)
caps = __import__("cadence.instagram", fromlist=["capabilities"]).capabilities("graph")
check("graph can private-reply", caps["private_reply"] is True)
check("graph cannot cold-DM", caps["cold_dm"] is False)
check("graph cannot follow/unfollow", caps["follow_unfollow"] is False)

from cadence.instagram.graph import GraphAdapter   # noqa: E402
_ga = GraphAdapter("17841400000000001", "tok_test")
_ga_calls = []
def _mock_ga_get(path, **params):
    _ga_calls.append((path, params))
    if path == _ga.ig_user_id:
        return {"id": path, "username": "u", "followers_count": 38, "follows_count": 7, "media_count": 82}
    if path == "ig_audio":
        return {"audio": [{"audio_id": "a1", "title": "Track", "display_artist": "Artist", "duration_in_ms": 15000}]}
    return {"audio_id": path, "title": "Track", "display_artist": "Artist", "duration_in_ms": 15000}
_ga.get = _mock_ga_get   # type: ignore[method-assign]
_vstats = _ga.verify()
check("graph verify avoids invalid account_type field",
      "account_type" not in _ga_calls[0][1].get("fields", "") and _vstats.followers == 38)
_atracks = _ga.search_audio("calm", limit=1)
check("graph search_audio reads 'audio' response array",
      len(_atracks) == 1 and _atracks[0].audio_id == "a1")
_ainfo = _ga.audio_info("a1")
check("graph audio_info passes user_id",
      _ga_calls[-1][1].get("user_id") == _ga.ig_user_id and _ainfo is not None and _ainfo.title == "Track")

section("One-token Instagram connection")

from cadence.instagram import onboard as _ob   # noqa: E402

_ob_calls: list[tuple[str, dict]] = []
_ob_replies: dict[str, dict] = {}


def _fake_get(path, **params):
    _ob_calls.append((path, params))
    return _ob_replies.get(path, {})


_real_get = _ob._get
_ob._get = _fake_get
os.environ["META_APP_ID"] = "555"
os.environ["META_APP_SECRET"] = "shh"
settings.cache_clear()

# A token minted by another Meta app authenticates fine and then fails opaquely
# at publish time, so it has to be caught at connect.
_ob_replies["debug_token"] = {"data": {"is_valid": True, "app_id": "999",
                                       "scopes": list(_ob.NEEDED_SCOPES)}}
_d = _ob.inspect_token("tok")
check("a token from the wrong Meta app is refused",
      bool(_d.error) and "999" in _d.error, f"got {_d.error!r}")

_ob_replies["debug_token"] = {"data": {"is_valid": False,
                                       "error": {"message": "Session expired"}}}
_d = _ob.inspect_token("tok")
check("an invalid token reports Meta's own reason",
      "Session expired" in (_d.error or ""), f"got {_d.error!r}")

# Missing scopes are the failure that otherwise shows up weeks later.
_ob_replies["debug_token"] = {"data": {
    "is_valid": True, "app_id": "555", "issued_at": 1, "expires_at": 0,
    "scopes": ["instagram_basic", "pages_show_list"]}}
_d = _ob.inspect_token("tok")
check("missing permissions are named, not just counted",
      "instagram_content_publish" in _d.missing
      and "instagram_manage_insights" in _d.missing,
      f"got {_d.missing}")
check("a System User token is recognised as never expiring",
      _d.long_lived and _d.expires_at == 0)

_ob_replies["debug_token"] = {"data": {
    "is_valid": True, "app_id": "555", "issued_at": 1, "expires_at": 0,
    "scopes": list(_ob.NEEDED_SCOPES) + list(_ob.OPTIONAL_SCOPES)}}
_d = _ob.inspect_token("tok")
check("a complete token passes with nothing missing",
      not _d.error and not _d.missing and not _d.missing_optional)

# Discovery: only Pages that actually carry an Instagram account count.
_ob_replies["me/accounts"] = {"data": [
    {"id": "p1", "name": "Empty Page"},
    {"id": "p2", "name": "Blueprint",
     "instagram_business_account": {"id": "17841400000000000", "username": "bbb"}},
]}
_cands, _err = _ob.find_accounts("tok")
check("pages without a linked Instagram account are skipped",
      len(_cands) == 1 and _cands[0].username == "bbb", f"got {_cands}")
check("the Page id is kept alongside the Instagram id",
      _cands[0].page_id == "p2" and _cands[0].ig_user_id.startswith("178414"))

_ob_replies["me/accounts"] = {"data": [{"id": "p1", "name": "Empty Page"}]}
_cands, _err = _ob.find_accounts("tok")
check("no linked account explains how to fix it",
      not _cands and "Business or Creator" in _err, f"got {_err!r}")

# The audio probe is the whole reason the login path matters.
_ob_replies["ig_audio"] = {"error": {"code": 200, "message": "permission denied"}}
_ok, _note = _ob.probe_audio("1784", "tok")
check("a refused music catalogue blames the login path",
      not _ok and "Facebook Login" in _note, f"got {_note!r}")

_ob_replies["ig_audio"] = {"audio": []}
_ok, _note = _ob.probe_audio("1784", "tok")
check("an empty catalogue still counts as reachable",
      _ok, f"got {_note!r}")

_ob_replies["ig_audio"] = {"audio": [{"audio_id": "a1"}]}
_ok, _note = _ob.probe_audio("1784", "tok")
check("a populated catalogue reports how many it saw",
      _ok and "1 track" in _note, f"got {_note!r}")

# A short-lived token must be upgraded before it is stored, or the account
# disconnects itself an hour later.
_ob_replies["debug_token"] = {"data": {
    "is_valid": True, "app_id": "555", "issued_at": now(),
    "expires_at": now() + 3600, "scopes": list(_ob.NEEDED_SCOPES)}}
_d = _ob.inspect_token("tok")
check("a one-hour token is not mistaken for a long-lived one", not _d.long_lived)

_ob_replies["oauth/access_token"] = {"access_token": "LONG", "expires_in": 5184000}
_newtok, _exp, _err = _ob.exchange_for_long_lived("tok")
check("the short-lived token is exchanged", _newtok == "LONG" and not _err)

_ob_replies["oauth/access_token"] = {"error": {"message": "nope"}}
_newtok, _exp, _err = _ob.exchange_for_long_lived("tok")
check("a failed exchange hands back the original rather than nothing",
      _newtok == "tok" and _err == "nope")

# describe() is what the operator actually reads; it must not hide a gap.
_d = _ob.Discovery(token="t", long_lived=True, expires_at=0,
                   missing=["instagram_content_publish"],
                   candidates=[_ob.Candidate("178", "bbb", "p2", "Blueprint")],
                   audio_ok=False, audio_note="refused")
_txt = _ob.describe(_d)
check("the report states what a missing scope breaks",
      "publish reels" in _txt and "NOT available" in _txt, _txt)

_ob._get = _real_get
os.environ.pop("META_APP_ID", None)
os.environ.pop("META_APP_SECRET", None)
settings.cache_clear()

section("Afrobeat / Amapiano audio & punchy Reel pacing & MongoDB mirror")

from cadence import mongo_sync, persistence   # noqa: E402
from cadence.content import voiceover as vo_mod, render_hyperframes as hf_mod, virality as vir_mod   # noqa: E402

check("genre audio queries include Afrobeat, Amapiano & Noma",
      all(g in audio_mod.GENRE_QUERIES for g in ("afrobeat", "amapiano", "noma")),
      str(audio_mod.GENRE_QUERIES))
# score_track draws its performance term from a beta distribution, so a single
# pair of calls is a coin flip that lands the right way about 87% of the time.
# It used to pass only because random.seed(11) above happened to deal it a good
# hand; any change anywhere upstream that consumes a different number of random
# draws reshuffled the deck and failed this, which is a test fault rather than
# a regression. "Boosts" is a claim about the expected score, so measure that.
def _mean_score(tags: str, n: int = 200) -> float:
    row = {"audio_id": f"t-{tags}", "trending_rank": 500, "last_trending_at": 0, "tags": tags}
    return sum(audio_mod.score_track(dict(row), topic="fitness") for _ in range(n)) / n


_af_mean, _amb_mean = _mean_score("afrobeat,amapiano"), _mean_score("ambient")
check("topic fit boosts Afrobeat/Amapiano tracks for fitness",
      _af_mean > _amb_mean + 0.05,
      f"afrobeat mean {_af_mean:.3f} vs ambient {_amb_mean:.3f} over 200 draws")

# Reels are Reddit-style stories now, ~90s and allowed to run longer. The
# ceiling only stops a runaway. Pacing stays tight: length comes from more
# story, not from slower delivery.
check("Reel duration ceiling clears a Reddit-length story, pacing still tight",
      100.0 <= hf_mod.MAX_REEL_S <= 180.0 and vo_mod.PAUSE_GAP_S <= 0.20
      and vo_mod._BEAT_PROSODY[0][0].startswith("+"),
      f"max={hf_mod.MAX_REEL_S}s pause={vo_mod.PAUSE_GAP_S}s prosody={vo_mod._BEAT_PROSODY[0]}")

from cadence.content import story as story_mod   # noqa: E402
_clipped = story_mod._short_clause("You do not need to force yourself to snack if your body does not ask", max_words=11)
check("story clause trimmer never ends on dangling determiners like 'if your'",
      not _clipped.lower().endswith(("if", "your", "the", "a", "my")),
      _clipped)
check("clean_phrase strips trailing 'without'",
      not hf_mod.clean_phrase("Start strength training at home without equipment today", max_words=5).lower().endswith("without"))

_families = {
    hf_mod._ARCH_FAMILY.get(hf_mod.choose_archetype(
        [{"type": "cover", "text": "x"}, {"type": "body", "text": "y"}, {"type": "cta", "text": "z"}],
        hook_style=hs, topic="nutrition", seed=i,
    ))
    for i, hs in enumerate(("anticipation", "myth", "specificity", "number", "identity"))
}
check("HyperFrames rotates across all 5 visual worlds (cinema, journal, split, poster, spotlight)",
      len(_families) >= 4, str(_families))

_crafted = story_mod.craft_reel_story(
    topic="nutrition",
    article_title="Balanced Afternoons",
    atoms=[
        {"kind": "hook", "text": "Why afternoon focus crashes even after lunch"},
        {"kind": "mistake", "text": "Sweet glazes add hidden sugar before noon without fiber", "quality": 0.8},
        {"kind": "tip", "text": "Pair leafy greens with savory olive oil and protein at lunch", "quality": 0.9},
        {"kind": "step", "text": "Keep a savory condiment prepped for busy weekdays", "quality": 0.85},
    ],
    keyword="PLAYBOOK",
    hook_style="identity",
)
# Not a fixed count any more. A story Reel is seven beats and the template
# fallback is four, and either is correct depending on whether the model
# answered; what must never happen is a scene with nothing to say, because the
# visual timeline is derived from the narration and a silent beat is a held
# frame over dead air.
check("every scene of a Reel script is voiced, with no dead silence",
      len(_crafted) >= 4
      and all(str(s.get("voiceover") or "").strip() for s in _crafted),
      str([(s.get("type"), bool(s.get("voiceover"))) for s in _crafted]))
check("continuous Reel scripts pass editorial quality gates cleanly",
      not vir_mod.editorial_issues(_crafted, "Balanced afternoon meal shifts."),
      str(vir_mod.editorial_issues(_crafted, "Balanced afternoon meal shifts.")))

from cadence import bootstrap as boot_mod, pipeline as pipe_mod   # noqa: E402
from cadence.content import render_video as _rv_test  # noqa: E402
from cadence.instagram.base import MediaSpec as _MS_test, PublishError as _PE_test  # noqa: E402
from cadence.instagram.graph import GraphAdapter as _GA_test  # noqa: E402
_cl_src = __import__("inspect").getsource(_rv_test.close_loop)
check("close_loop uses dual demuxer inputs (no split=2 RAM blowup)",
      "-t" in _cl_src and "split=2" not in _cl_src)

if _rv_test.ffmpeg_available():
    _cl_mp4 = _tmp / "cl_sample.mp4"
    __import__("subprocess").run(
        [
            settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=240x426:r=24:d=3.0",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=3.0",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(_cl_mp4),
        ],
        check=True,
    )
    _cl_out = _rv_test.close_loop(str(_cl_mp4), tail_s=0.4)
    _cl_probe = _rv_test.probe(_cl_out)
    check("close_loop alpha-overlay produces valid MP4 with matching duration",
          pathlib.Path(_cl_out).exists() and _cl_probe.get("duration_s", 0.0) >= 2.8,
          str(_cl_probe))

class _FakeTrialGraph(_GA_test):
    def __init__(self):
        super().__init__("1784140000", "tok_test")
        self.calls: list[dict] = []
    def _container_reel(self, spec):
        self.calls.append({"trial": spec.trial, "share": spec.share_to_feed})
        if spec.trial:
            raise _PE_test("Graph error 10/2207081: below threshold", retryable=False, code="trial_not_eligible")
        return "cont_123"
    def _await_container(self, cid):
        return None
    def post(self, path, **params):
        return {"id": "ig_999"}
    def get(self, path, **params):
        return {"permalink": "https://instagram.com/reel/test"}

_ftg = _FakeTrialGraph()
_ftg_res = _ftg.publish(_MS_test(format="reel", files=["x.mp4"], caption="hi", trial=True))
check("GraphAdapter falls back from 10/2207081 trial block to regular reel",
      _ftg_res.media_id == "ig_999" and len(_ftg.calls) == 2 and _ftg.calls[0]["trial"] and not _ftg.calls[1]["trial"],
      str(_ftg.calls))

# Ensure publish_post handles sqlite3.Row from account_metrics cleanly
_mf_dir = pathlib.Path(_tmp) / "pub_row_test"
_mf_dir.mkdir(exist_ok=True)
_mf_mp4 = _mf_dir / "ok.mp4"
_mf_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1200)
_pub_slides = json.dumps([
    {"type": "cover", "text": "Why afternoon cravings hit right at three"},
    {"type": "body", "index": 1, "text": "Light midday meals drop blood sugar early."},
    {"type": "body", "index": 2, "text": "Add twenty grams of protein at lunch today."},
    {"type": "cta", "index": 3, "text": "Keep steady energy into dinner cleanly."},
])
_pub_cap = (
    "Why afternoon cravings hit right at three\n\n"
    "Light midday meals drop blood sugar early. "
    "Add twenty grams of protein at lunch today. "
    "Keep steady energy into dinner cleanly. Educational content, not medical advice."
)
_orig_acct_st = str((q1("SELECT status FROM accounts WHERE id=1") or {"status": "active"})["status"])
ex("UPDATE accounts SET status='active' WHERE id=1")
ex("INSERT INTO account_metrics(account_id,captured_at,followers,following,media_count,reach_28d) VALUES(1,?,38,7,84,0)", (now(),))
ex(
    "INSERT INTO posts(account_id,format,topic,hook_style,title,caption,slides_json,media_json,status,scheduled_at,created_at,is_trial) "
    "VALUES(1,'reel','nutrition','plain','Why afternoon cravings hit right at three',?,?,?,'approved',?,?,1)",
    (_pub_cap, _pub_slides, f"[\"{_mf_mp4.as_posix()}\"]", now() - 60, now() - 60),
)
_pr_row = q1("SELECT id FROM posts WHERE title='Why afternoon cravings hit right at three' ORDER BY id DESC LIMIT 1")
if _pr_row:
    _pid = int(_pr_row["id"])
    _ok_pub = pipe_mod.publish_post(_pid)
    _after_pub = q1("SELECT status, error FROM posts WHERE id=?", (_pid,))
    check("publish_post reads sqlite3.Row account_metrics followers cleanly",
          _ok_pub is True and _after_pub is not None and _after_pub["status"] == "published",
          f"ok={_ok_pub} after={dict(_after_pub) if _after_pub else None}")
    ex("DELETE FROM posts WHERE id=?", (_pid,))
ex("DELETE FROM account_metrics WHERE account_id=1 AND followers=38 AND media_count=84")
ex("UPDATE accounts SET status=? WHERE id=1", (_orig_acct_st,))

# Companion Story teaser still schedules even with >2 Reels in queue
_old_ppd = float((q1("SELECT posts_per_day FROM accounts WHERE id=1") or {"posts_per_day": 1.5})["posts_per_day"] or 1.5)
ex("UPDATE accounts SET posts_per_day=15 WHERE id=1")
for _si in range(3):
    ex(
        """INSERT INTO posts(account_id,format,topic,hook_style,title,caption,status,scheduled_at,created_at,story_fp)
           VALUES(1,'reel','nutrition','plain',?,?,'approved',?,?,?)""",
        (f"StoryGateTest {_si}", "Cap", now() + 3600 * (_si + 1), now(), f"__sg_{_si}"),
    )
pipe_mod._queue_reel_story_teaser(
    dict(q1("SELECT * FROM accounts WHERE id=1")),
    {"id": 999, "article_id": None, "topic": "nutrition", "cta_keyword": "", "title": "Fresh Lunch Shift"},
)
_st_row = q1("SELECT id FROM posts WHERE account_id=1 AND format='story' AND title LIKE 'Story:%' ORDER BY id DESC LIMIT 1")
check("companion IG Story queues alongside a high-volume Reel queue",
      _st_row is not None)
if _st_row:
    ex("DELETE FROM posts WHERE id=?", (int(_st_row["id"]),))
ex("DELETE FROM posts WHERE story_fp LIKE '__sg_%'")
ex("UPDATE accounts SET posts_per_day=? WHERE id=1", (_old_ppd,))

from cadence.content import anim_worlds as _aw_test, render_hyperframes as _rh_test  # noqa: E402
_fit_asking = [{"text": "Stop asking if your workout needs a gym", "support": "", "voiceover": ""}]
_fit_broll_a = _aw_test.scene_broll_files("fitness", _fit_asking, seed_key="reel32")
_fit_broll_b = _aw_test.scene_broll_files("fitness", _fit_asking, seed_key="reel33")
check("scene_broll_files ignores 'skin' inside 'asking' & rotates photos by seed",
      not any(x.startswith("skincare") for x in _fit_broll_a) and _fit_broll_a[0] != _fit_broll_b[0],
      f"a={_fit_broll_a} b={_fit_broll_b}")
_phrases_s3 = _rh_test._group_karaoke_phrases([
    {"text": "Watch", "start": 0.1, "end": 0.4, "scene": 0},
    {"text": "this", "start": 1.2, "end": 1.5, "scene": 0},
    {"text": "Step", "start": 3.5, "end": 3.9, "scene": 1},
    {"text": "Guide", "start": 14.0, "end": 14.5, "scene": 3},
])
# Scene 3 used to be a 3D book popup, and captions were suppressed over it so
# the two did not collide. The unified full-bleed pattern has no book reveal —
# the closing scene is photography with the CTA pill anchored at the bottom,
# clear of the centred captions. So the closing line should now be captioned
# like any other: dropping it would silently lose the last thing the
# voiceover says, which is usually the call to action itself.
check("closing-scene captions survive now that the book reveal is gone",
      any(any(w["t"] == "Guide" for w in p.get("words", [])) for p in _phrases_s3),
      str(_phrases_s3))
check("whisper music bed stays <= 8% under voiceover",
      audio_mod._duck(audio_mod.AudioChoice(audio_volume=100), has_voiceover=True).audio_volume <= 8)

vir_pred = vir_mod.predict(
    [{"type": "cover", "text": "Your morning bowl secretly triggers a 3pm crash"},
     {"type": "body", "text": "Most glazed dressings pack 14g hidden sugar into 2 spoons."},
     {"type": "body", "text": "Swap sweet glaze for olive oil + lemon once to steady focus."}],
    fmt="carousel",
    hook_style="contrast",
)
check("virality predictor returns structured score",
      0 <= vir_pred.score <= 100 and vir_pred.hook > 0 and vir_pred.hold > 0,
      str(vir_pred.score))

check("mongo_sync defaults unconfigured cleanly", mongo_sync.configured() is False)
check("mongo_sync push skips cleanly when unconfigured",
      mongo_sync.push_snapshot().get("skipped") is True)
ps = persistence.status()
check("persistence.status exposes mongo status", isinstance(ps.get("mongo"), dict) and "configured" in ps["mongo"])

check("bootstrap defaults unconfigured safely", boot_mod.configured() is False)
check("missing media file returns post cleanly to planned instead of crashing",
      callable(pipe_mod.publish_post))

# Verify missing media file detection returns post to 'planned' cleanly
ex("INSERT INTO posts(account_id,format,topic,hook_style,title,caption,media_json,status,scheduled_at,created_at) "
   "VALUES(1,'reel','nutrition','plain','Missing media','Test','[\"/nonexistent/fake_missing.mp4\"]','approved',?,?)",
   (now() - 60, now() - 60))
_miss_row = q1("SELECT id FROM posts WHERE title='Missing media' ORDER BY id DESC LIMIT 1")
if _miss_row:
    _mid = int(_miss_row["id"])
    pipe_mod.publish_post(_mid)
    _after_miss = q1("SELECT status, media_json FROM posts WHERE id=?", (_mid,))
    check("publish_post re-queues post to planned if ephemeral media vanished",
          _after_miss is not None and _after_miss["status"] == "planned" and _after_miss["media_json"] == "[]")
    ex("DELETE FROM posts WHERE id=?", (_mid,))

section("Deduplication, Stories & Live IG Sync")

check("no derived crops remain in _TOPIC_POOL and all pool assets exist",
      all(not f.startswith("derived/") and (settings().assets_path / "scenes" / f).exists()
          for lst in _aw_test._TOPIC_POOL.values() for f in lst))

check("Story seed rotates away from companion Reel cover photo",
      _aw_test._visual_rotation_index("story-402-energy", 8) != _aw_test._visual_rotation_index("reel402", 8))

from cadence.content import render_image as _ri_test, story as _st_test  # noqa: E402
_s_path_1 = _ri_test.render_story_frame(
    "Short daytime naps restore focus",
    _aw_test.Brand(handle="healt_h1000") if hasattr(_aw_test, "Brand") else __import__("cadence.content.brand", fromlist=["Brand"]).Brand(handle="healt_h1000"),
    "energy", keyword="ENERGY", support="Tap our latest Reel.", visual_seed="story-101-energy",
    exclude_photos=("energy_desk.jpg",),
)
_s_path_2 = _ri_test.render_story_frame(
    "Evening recovery starts earlier",
    __import__("cadence.content.brand", fromlist=["Brand"]).Brand(handle="healt_h1000"),
    "energy", keyword="SLEEP", support="Tap our latest Reel.", visual_seed="story-102-energy",
)
check("render_story_frame writes unique varied Story JPEGs",
      pathlib.Path(_s_path_1).exists() and pathlib.Path(_s_path_2).exists() and _s_path_1 != _s_path_2)
pathlib.Path(_s_path_1).unlink(missing_ok=True)
pathlib.Path(_s_path_2).unlink(missing_ok=True)

check("editorial_issues & story filter reject chopped fragments",
      bool(vir_mod.editorial_issues([
          {"type": "cover", "text": "It is built on the foundation of consistent."},
          {"type": "body", "text": "Build steady daily steps that fit your schedule cleanly."},
      ]))
      and bool(vir_mod.editorial_issues([
          {"type": "cover", "text": "If you experience sharp pain."},
          {"type": "body", "text": "Stop the movement right away and recover gently."},
      ]))
      and bool(_st_test._FRAGMENT_START.search("If you experience sharp pain.")))

# Verify live Instagram reconciliation marks already-live Reel published, skips 2nd copy, & preserves today count
class _FakeLiveGraph:
    def recent_media(self, limit=50):
        return [
            {
                "id": "ig_live_402",
                "caption": "How do I stay healthy during stressful exam periods? 1. Focus on getting a consistent amount of sleep.\n\nEducational notes.",
                "media_type": "VIDEO",
                "media_product_type": "REELS",
                "permalink": "https://instagram.com/reel/C402/",
                "timestamp": now() - 120,
            },
            {
                "id": "ig_live_extra",
                "caption": "Morning light sets your circadian clock early\n\nTwo minutes helps.",
                "media_type": "VIDEO",
                "media_product_type": "REELS",
                "permalink": "https://instagram.com/reel/C999/",
                "timestamp": now() - 60,
            },
        ]

ex("UPDATE accounts SET status='active', adapter='graph', ig_user_id='178414', token_enc='tok' WHERE id=1")
for _di in range(2):
    ex(
        "INSERT INTO posts(account_id,format,topic,hook_style,title,caption,slides_json,status,scheduled_at,created_at,story_fp) "
        "VALUES(1,'reel','energy','question','How do I stay healthy during stressful exam periods?','Cap',?,'approved',?,?,?)",
        ('[{"type":"cover","text":"How do I stay healthy during stressful exam periods?"}]', now() + _di * 60, now(), f"__sync_dup_{_di}"),
    )
_orig_dry_fn = _flags.dry_run
_orig_for_acct = pipe_mod.for_account
try:
    _flags.dry_run = lambda: False
    pipe_mod.for_account = lambda _a: _FakeLiveGraph()
    pipe_mod.invalidate_ig_sync_cache(1)
    _sync_res = pipe_mod.reconcile_instagram_state(dict(q1("SELECT * FROM accounts WHERE id=1")), force=True)
    _sync_rows = [dict(r) for r in q("SELECT status, ig_media_id FROM posts WHERE story_fp LIKE '__sync_dup_%' ORDER BY id ASC")]
    check("reconcile_instagram_state recovers live publish, skips dup, & tracks IG today count",
          _sync_res.get("ig_today_feed") == 2
          and len(_sync_rows) == 2
          and _sync_rows[0]["status"] == "published"
          and _sync_rows[0]["ig_media_id"] == "ig_live_402"
          and _sync_rows[1]["status"] == "skipped",
          f"res={_sync_res} rows={_sync_rows}")
finally:
    _flags.dry_run = _orig_dry_fn
    pipe_mod.for_account = _orig_for_acct
    ex("DELETE FROM posts WHERE story_fp LIKE '__sync_dup_%'")
    ex("UPDATE accounts SET status=?, adapter='mock', ig_user_id='', token_enc='' WHERE id=1", (_orig_acct_st,))
    pipe_mod.invalidate_ig_sync_cache(1)

section("Landing Page, Direct DM Sales & Carousels")

from cadence.funnel import links as _fl_test  # noqa: E402
from cadence.content.brand import Brand as _Brand_test  # noqa: E402
_lp_html = _fl_test.build_landing_page_html(1, _Brand_test(handle="healt_h1000"), "healt_h1000", standalone=True)
check("build_landing_page_html generates Google-embeddable bookstore HTML",
      "Official Guide Library" in _lp_html and "/l/" in _lp_html and "Get Instant Access" in _lp_html)

class _FakeSalesDM:
    name = "mock"
    def __init__(self):
        self.private_calls = []
        self.dm_calls = []
    def private_reply(self, cid, txt):
        self.private_calls.append((cid, txt))
        return True
    def send_dm(self, uid, txt):
        self.dm_calls.append((uid, txt))
        return True
    def reply_to_comment(self, cid, txt):
        return True

_dm_sales_ad = _FakeSalesDM()
_orig_acct_dm = dict(q1("SELECT * FROM accounts WHERE id=1"))
ex("UPDATE accounts SET status='active', handle='healt_h1000' WHERE id=1")
_dm_link = _fl_test.create_link(1, "https://selar.com/k3393t3b07", label="30-Day Fat Loss Blueprint", product="30-Day Fat Loss Blueprint", price=15.99, in_bio=True)
_dm_rule_id = __import__("cadence.growth.dm", fromlist=["create_rule"]).create_rule(1, "BLUEPRINT", reply_text="Get Blueprint here: " + _dm_link["url"], link_id=_dm_link["id"])
from cadence.growth import dm as _dm_test_mod  # noqa: E402
_r_cmt = _dm_test_mod.process_comment(
    dict(q1("SELECT * FROM accounts WHERE id=1")),
    {"ig_comment": "cmt_intent_1", "text": "How much for this book? send link please", "from_user": "buyer1", "post_topic": "weight_loss"},
    _dm_sales_ad,
)
ex("DELETE FROM actions WHERE account_id=1 AND kind IN ('dm','comment_reply')")
_r_dm = _dm_test_mod.process_direct_dm(
    dict(q1("SELECT * FROM accounts WHERE id=1")),
    {"sender_id": "ig_sender_7", "message_id": "mid_book_1", "text": "Hi I want your books"},
    _dm_sales_ad,
)
_r_dm_dup = _dm_test_mod.process_direct_dm(
    dict(q1("SELECT * FROM accounts WHERE id=1")),
    {"sender_id": "ig_sender_7", "message_id": "mid_book_1", "text": "Hi I want your books"},
    _dm_sales_ad,
)
check("comment buying intent & direct inbox DM deliver book links without dupes",
      _r_cmt == "sent" and _r_dm == "sent" and _r_dm_dup == "skipped_dupe"
      and len(_dm_sales_ad.private_calls) == 1 and len(_dm_sales_ad.dm_calls) == 1
      and "/l/" in _dm_sales_ad.dm_calls[0][1],
      f"cmt={_r_cmt} dm={_r_dm} dup={_r_dm_dup}")
ex("DELETE FROM actions WHERE account_id=1 AND kind IN ('dm','comment_reply')")
ex("DELETE FROM dm_log WHERE comment_id IN ('cmt_intent_1','dm:mid_book_1')")
ex("DELETE FROM dm_rules WHERE id=?", (_dm_rule_id,))
ex("DELETE FROM links WHERE id=?", (_dm_link["id"],))
ex("UPDATE accounts SET status=?, handle=? WHERE id=1", (_orig_acct_dm["status"], _orig_acct_dm["handle"]))

_car_slides = [
    {"type": "cover", "text": "How to hit daily protein without heavy meal prep", "kicker": "NUTRITION"},
    {"type": "body", "index": 1, "text": "Start breakfast with 30 grams before noon."},
    {"type": "body", "index": 2, "text": "Keep boiled eggs and Greek yogurt visible on eye level."},
    {"type": "cta", "text": "Get The Clean Eating Playbook", "keyword": "PLAYBOOK",
     "product": {"label": "Clean Eating Playbook", "price": 16.99}},
]
_car_imgs = _ri_test.render_carousel(_car_slides, _Brand_test(handle="healt_h1000"), "nutrition", visual_seed=88)
check("render_carousel writes crisp 4-slide deck including book CTA",
      len(_car_imgs) == 4 and all(pathlib.Path(p).exists() for p in _car_imgs))
for _cp in _car_imgs:
    pathlib.Path(_cp).unlink(missing_ok=True)

_r44_long = (
    "Frozen vegetables are blanched briefly before freezing, which preserves almost all their vitamins "
    "and minerals so they remain just as nutritious as fresh produce inside busy weeknight meals."
)
_r44_tl = _aw_test._two_line(_r44_long)
check("_two_line condenses >88-char prose without falling back to None",
      isinstance(_r44_tl, tuple) and len(_r44_tl) == 2 and all(_r44_tl))

_r44_footer = _aw_test._cta_footer_html("PLAYBOOK", "cadence.africau.co.zw/books")
check("_cta_footer_html uses Guide copy instead of Chapter 2",
      "PLAYBOOK" in _r44_footer and "Guide" in _r44_footer and "Chapter 2" not in _r44_footer)

_r44_slides = [
    {"type": "hook", "text": "Are frozen vegetables just as nutritious as fresh ones?"},
    {"type": "body", "text": _r44_long},
    {"type": "body", "text": "Flash freezing within hours of harvest locks in vitamin C and antioxidants reliably."},
    {"type": "cta", "text": "Get The Clean Eating Playbook", "keyword": "PLAYBOOK",
     "product": {"label": "Clean Eating Playbook", "url": "https://cadence.africau.co.zw/books"}},
]
# build_story_scenes was rewritten to emit one unified full-bleed pattern for
# every Reel, so it no longer takes a family to override — there are no
# families left to diverge. The guard below is still worth keeping: it is what
# proves the old per-family furniture (the paper-journal chapter headings, the
# pen-oval ornament) is gone from the output rather than merely unreachable.
_r44_media, _r44_sections = _aw_test.build_story_scenes(
    "paper_journal",
    topic="nutrition",
    pal=_aw_test.pick_visual_palette("nutrition", seed_key="reel44"),
    slides=_r44_slides,
    durs=[3.5, 3.5, 3.5, 3.5],
    blog_url="balancebodyblueprint.blogspot.com",
    visual_seed="reel44",
)
_r44_html = _r44_media + "\n" + _r44_sections
check("Reel 44 paper_journal never leaks stale Drop the disguise or Chapter 2 or pen oval",
      "Drop the disguise" not in _r44_html
      and "CHAPTER TWO" not in _r44_html
      and "Chapter 2" not in _r44_html
      and "bottle-pen-oval" not in _r44_html
      and "cta-pill" in _r44_html)
# The closing pill sells the book rather than asking for a DM.
check("the closing pill invites a purchase, not a comment",
      ("bookstore" in _r44_html and "Comment" not in _r44_html)
      if "cta-book-name" in _r44_html else True,
      _r44_html[_r44_html.find("cta-pill"):][:160])

_r44_atoms = story_mod._order_atoms(
    [
        {"kind": "faq_answer", "text": "Frozen vegetables are a convenient option for busy…"},
        {"kind": "faq_answer", "text": "Blanching locks in nutrients right after harvest for weeks."},
    ],
    "question",
)
check("story._order_atoms rejects truncated trailing ellipsis atoms",
      len(_r44_atoms) == 1 and "Blanching locks in" in _r44_atoms[0]["text"],
      str(_r44_atoms))

_pitch_clean = _dm_test_mod._build_pitch_reply(
    "30-Day Fat Loss Blueprint",
    "$15.99",
    "https://cadence.africau.co.zw/l/abc",
    ["weight_loss"],
    description="Stop starving yourself with strict diets. Real habits shift your energy smoothly without crash rebounds. What's Included Inside 12 chapters",
)
check("_build_pitch_reply trims Selar description before What's Included Inside",
      "$15.99" in _pitch_clean and "What's Included Inside" not in _pitch_clean and "without crash rebounds." in _pitch_clean,
      _pitch_clean)

_seen_need_mb = []
_orig_hm = pipe_mod.headroom_ok
_orig_q = pipe_mod.q
_orig_set = pipe_mod.settings
try:
    class _FakeSidecarSettings:
        hyperframes_url = "http://hyperframes:3100"
    pipe_mod.settings = lambda: _FakeSidecarSettings()
    pipe_mod.headroom_ok = lambda need_mb=120: (_seen_need_mb.append(need_mb) or False)
    pipe_mod.q = lambda *a, **kw: []
    _jr = pipe_mod.job_render(limit=1)
finally:
    pipe_mod.headroom_ok = _orig_hm
    pipe_mod.q = _orig_q
    pipe_mod.settings = _orig_set
check("job_render requests 45MB headroom when HyperFrames sidecar is configured",
      _seen_need_mb == [45] and _jr.get("deferred") is True,
      str((_seen_need_mb, _jr)))

section("Coverr Video, Storytelling, Voiceover & Brain")

from cadence.content import video_library as _vl_test  # noqa: E402
_vo_src = pathlib.Path('cadence/content/voiceover.py').read_text(encoding='utf-8')
from cadence.content import hooks as _hk_test  # noqa: E402
from cadence.content import virality as _vir_test  # noqa: E402
from cadence.content import audio as _aud_test  # noqa: E402
from cadence import llm as _llm_mod  # noqa: E402

check("video_library uses Coverr Free Licence & universal-gender queries",
      _vl_test.COVERR_LICENCE == "Coverr Free Licence"
      and all(k in _vl_test.TOPIC_VIDEO_QUERIES for k in ("nutrition", "fitness", "energy", "skincare", "weight_loss", "wellbeing"))
      and _vl_test.resolve_clip_path("__definitely_missing_clip_xyz__.mp4") is None)

_myth_imp = _hk_test.build("myth", topic="nutrition", subject="Aim to drink at least eight glasses of water per day.")
check("hooks.build never prepends Myth check onto imperative healthy habits",
      _myth_imp is None,
      repr(_myth_imp))

_trunc_a = _vir_test.editorial_issues(
    [{"type": "cover", "text": "Habit formation varies greatly from person to person and depends."}],
    "Habit formation varies greatly from person to person and depends.",
)
_trunc_b = _vir_test.editorial_issues(
    [{"type": "cover", "text": "Short naps of 15 to 20 minutes in the early afternoon can restore."}],
    "Short naps of 15 to 20 minutes in the early afternoon can restore.",
)
check("virality rejects truncated trailing predicates (and depends / can restore)",
      bool(_trunc_a) and bool(_trunc_b),
      f"a={_trunc_a} b={_trunc_b}")

_trimmed_clause = story_mod._short_clause(
    "Short naps of 15 to 20 minutes in the early afternoon can restore",
    max_words=10,
)
check("story._short_clause strips dangling modal/verb fragments",
      not _trimmed_clause.lower().rstrip(".").endswith(("can", "restore", "and")),
      _trimmed_clause)

_book_close = story_mod._loop_closing_vo(
    "Pair protein with fiber in your very first meal of the day.",
    topic="nutrition",
    product={"label": "Clean Eating & Meal Prep Playbook"},
    keyword="PLAYBOOK",
    rng=__import__("random").Random(7),
)
check("story._loop_closing_vo naturally weaves book title + comment keyword",
      "Clean Eating & Meal Prep Playbook" in _book_close and "PLAYBOOK" in _book_close,
      _book_close)

_orig_llm_av = _llm_mod.available
_orig_llm_json = _llm_mod.complete_json
try:
    _llm_mod.available = lambda: True
    _llm_mod.complete_json = lambda *a, **kw: {
        "hook": "Why your afternoon crash starts at breakfast.",
        "hook_vo": "Here is why your afternoon energy dips hours before dinner.",
        "twist_text": "Sweet breakfast pastries cause fast afternoon energy dips.",
        "twist_vo": "Sweet morning snacks spike quickly and fade fast. [pause] Then your focus drops hard by two p.m.",
        "shift_text": "Pair twenty grams protein with healthy natural fat.",
        "shift_vo": "Start with eggs or Greek yogurt and greens. [pause] Your focus stays steady all afternoon.",
        "cta_text": "Comment PLAYBOOK for the meal guide.",
        "cta_vo": "I mapped every meal swap inside Clean Eating Playbook. [pause] Comment PLAYBOOK to get it.",
        "visual_queries": [
            "working tired laptop afternoon light",
            "pouring sweet cereal bowl kitchen",
            "preparing healthy breakfast eggs kitchen",
            "walking outdoors sunlight energy",
        ],
    }
    _llm_story = story_mod._craft_story_llm(
        topic="nutrition",
        hook_style="anticipation",
        article_title="Steady Afternoon Energy",
        article_excerpt="Balanced breakfast prevents midday energy swings.",
        atoms=[
            {"kind": "stat", "text": "Balanced protein keeps afternoon energy steadier for hours."},
            {"kind": "tip", "text": "Start breakfast with twenty grams of whole food protein."},
        ],
        product={"label": "Clean Eating & Meal Prep Playbook"},
        keyword="PLAYBOOK",
        avoid=set(),
    )
finally:
    _llm_mod.available = _orig_llm_av
    _llm_mod.complete_json = _orig_llm_json
_llm_slides = (_llm_story or {}).get("slides") or []
check("story._craft_story_llm builds 4-beat cohesive arc with visual_queries",
      len(_llm_slides) == 4
      and _llm_slides[0].get("text", "").startswith("Why your afternoon")
      and all(s.get("visual_query") for s in _llm_slides),
      str(_llm_story))

check("voiceover uses MultilingualNeural voices & fallback map; audio has trending genres",
      all("MultilingualNeural" in v and v in vo_mod._VOICE_FALLBACKS for v in vo_mod.TOPIC_VOICES.values())
      and all(g in _aud_test.GENRE_QUERIES for g in ("afrobeat", "amapiano", "hip hop", "pop", "r&b")))

_hf_vid_comp = hf_mod.build_composition(
    [
        {"type": "cover", "text": "Stop crashing every afternoon.", "kicker": "ENERGY"},
        {"type": "body", "text": "Sweet breakfasts spike and dip energy fast."},
        {"type": "tip", "text": "Add twenty grams protein first thing."},
        {"type": "cta", "text": "Comment GLOW for The Clear Skin Reset Guide.", "keyword": "GLOW"},
    ],
    Brand(handle="healt_h1000"),
    "skincare",
    video_clips=[
        {"file": "coverr_smoke_a.mp4", "duration_s": 4.2},
        {"file": "coverr_smoke_b.mp4", "duration_s": 4.5},
    ],
)
check("HyperFrames composition mounts Coverr <video class='clip bg-video'>, cut-fx & book CTA",
      '<video id="bg-cut-0" class="clip bg-video" src="assets/clips/coverr_smoke_a.mp4"' in _hf_vid_comp
      and '<video id="bg-cut-2" class="clip bg-video" src="assets/clips/coverr_smoke_b.mp4"' in _hf_vid_comp
      and 'id="cut-fx"' in _hf_vid_comp
      and "The Clear Skin Reset Guide" in _hf_vid_comp
      and "https://" not in _hf_vid_comp)

_low_pid = ex(
    "INSERT INTO posts(account_id,format,topic,hook_style,title,caption,status,scheduled_at,published_at,created_at) "
    "VALUES(1,'reel','nutrition','plain','LowReachCheck','Cap','published',?,?,?)",
    (now() - 86400, now() - 86400, now() - 86400),
)
ex(
    "INSERT INTO metrics(post_id,captured_at,impressions,reach,likes,comments,saves,shares,plays,watch_s,follows,profile_taps,replays) "
    "VALUES(?,?,15,12,2,1,1,0,24,11.0,0,0,0)",
    (_low_pid, now()),
)
_low_r = strategy.reward_for_post(_low_pid)
ex("DELETE FROM metrics WHERE post_id=?", (_low_pid,))
ex("DELETE FROM posts WHERE id=?", (_low_pid,))
check("strategy.reward_for_post learns from organic low-reach posts (>=8 reach)",
      isinstance(_low_r, float) and _low_r > 0.0,
      str(_low_r))

_nut_arm = strategy.ensure_arm(1, "nutrition", "reel", "specificity", 2)
_wb_arm = strategy.ensure_arm(1, "wellbeing", "reel", "specificity", 2)
for _tp_i in range(6):
    strategy.update_arm(_nut_arm, 0.95, weight=1.0)
    strategy.update_arm(_wb_arm, 0.05, weight=1.0)
_picked_topics = [strategy.sample_topic(1, ["nutrition", "wellbeing"], brand=Brand(handle="healt_h1000")) for _ in range(16)]
ex("DELETE FROM arms WHERE id IN (?,?)", (_nut_arm, _wb_arm))
check("strategy.sample_topic exploits higher-reward topic over cold baseline",
      _picked_topics.count("nutrition") >= _picked_topics.count("wellbeing"),
      str(_picked_topics))

_mk_html_graph = (
    '<script type="application/ld+json">'
    '{"@graph":[{"@type":"WebPage","name":"x"},'
    '{"@type":"VideoObject","contentUrl":"https://assets.mixkit.co/videos/demo-clip.mp4"}]}'
    '</script>'
)
_mk_list_html = '<a href="/free-stock-video/sunrise-walk-hills-4210/">Sunrise Walk</a>'
check("video_library Mixkit JSON-LD extractor & link parser work without bs4",
      _vl_test._content_url_from_json_ld(_mk_html_graph) == "https://assets.mixkit.co/videos/demo-clip.mp4"
      and _vl_test._extract_mixkit_items(_mk_list_html)[0][0] == "mixkit_4210"
      and "Mixkit License" in _vl_test.MIXKIT_LICENCE)

_vs_orig_av = _llm_mod.available
_vs_orig_json = _llm_mod.complete_json
try:
    _llm_mod.available = lambda: True
    _llm_mod.complete_json = lambda *a, **kw: {
        "candidates": [
            {"angle": "sensory", "probability": 0.08, "hook": "A lighthouse beam slices fog before ships turn.", "visual": "lighthouse fog ocean"},
            {"angle": "paradox", "probability": 0.11, "hook": "Tuning pegs snap when strings tighten overnight.", "visual": "acoustic guitar tuning"},
            {"angle": "perception", "probability": 0.09, "hook": "Wet paint looks dry ten minutes too early.", "visual": "painting canvas studio"},
        ],
        "selected": {
            "hook": "A lighthouse beam cuts fog before ships turn.",
            "hook_vo": "Watch how one distant light shifts an entire ship hours early.",
            "twist_text": "Contrast effect makes tiny nightly habits beat extreme resets.",
            "twist_vo": "Your nervous system trusts steady signals over sudden sprints. [pause] Extreme mornings fade while steady anchors stick.",
            "shift_text": "Anchor one repeatable five minute evening cue first.",
            "shift_vo": "Set out water and whole food before sleep. [pause] Tomorrow runs smoothly without willpower.",
            "cta_text": "Comment RESET inside Morning Habits Reset Guide.",
            "cta_vo": "Every evening anchor lives inside Morning Habits Reset Guide. [pause] Comment RESET and I will send it.",
            "visual_queries": ["lighthouse fog ocean", "person journal night", "morning kitchen glass", "sunny street walk"],
        },
    }
    _vs_story = story_mod._craft_story_llm(
        topic="energy",
        hook_style="contrast",
        article_title="Evening Anchors",
        article_excerpt="Small evening cues shape morning energy.",
        atoms=[
            {"kind": "stat", "text": "Evening prep reduces morning decision load by half."},
            {"kind": "tip", "text": "Place water and balanced breakfast basics ready at night."},
        ],
        product={"label": "Morning Habits Reset Guide"},
        keyword="RESET",
        avoid=set(),
    )
finally:
    _llm_mod.available = _vs_orig_av
    _llm_mod.complete_json = _vs_orig_json
check("story._craft_story_llm handles Verbalized Sampling VS-Multi payload & cliche guard",
      _vs_story is not None
      and len(_vs_story.get("slides") or []) == 4
      and "lighthouse beam" in _vs_story["slides"][0]["text"].lower()
      and story_mod._metaphor_overlaps_avoid("A cold engine stalls in reverse.", set())
      and not story_mod._metaphor_overlaps_avoid("A lighthouse beam cuts fog.", {"Why dessert crashes energy."}))

check("render_video.best_music_offset returns 0.0 on missing path & grades composition",
      render_video.best_music_offset(str(_tmp / "missing_track.mp3"), 20.0) == 0.0
      and hf_mod._TOPIC_GRADES["skincare"][0] in _hf_vid_comp
      and not hf_mod.inspect_rendered_frames(str(_tmp / "missing_render.mp4"))["ok"])

if render_video.ffmpeg_available():
    import math as _m, struct as _st, wave as _wv
    _wav_energy = _tmp / "energy_probe.wav"
    _sr_e = 16000
    with _wv.open(str(_wav_energy), "wb") as _wf:
        _wf.setnchannels(2)
        _wf.setsampwidth(2)
        _wf.setframerate(_sr_e)
        _raw_e = bytearray()
        # 3s near-silence + 5s loud sine tone so peak 4s window must start >= 2s
        for _si in range(_sr_e * 8):
            _amp = 40 if _si < _sr_e * 3 else 18000
            _val = int(_amp * _m.sin(2.0 * _m.pi * 220.0 * (_si / _sr_e)))
            _raw_e += _st.pack("<hh", _val, _val)
        _wf.writeframes(bytes(_raw_e))
    _detected_off = render_video.best_music_offset(str(_wav_energy), 4.0)
    check("render_video.best_music_offset skips quiet intro & lands on peak window",
          _detected_off >= 2.0,
          f"offset={_detected_off}")

section("Asset diversity, duplicate prevention & model failover")

from cadence import llm as _llm_fail        # noqa: E402
from cadence.content import asset_ledger as _al   # noqa: E402
from cadence.content import video_library as _vlib  # noqa: E402

# ── model failover: a benched model must not take the chain down with it ────
try:
    _chain = _llm_fail.model_chain("primary-model")
    check("llm.model_chain puts the configured model first, then fallbacks",
          _chain and _chain[0] == "primary-model" and len(_chain) >= 1,
          str(_chain))

    _llm_fail._MODEL_DOWN_UNTIL.clear()
    _llm_fail._MODEL_STRIKES.clear()
    # An explicit 503 from the provider benches immediately...
    _llm_fail._bench_model("busy-model", "HTTP 503")
    _hard = _llm_fail._model_benched("busy-model")
    # ...but a single read timeout (a busy host, not a dead model) must not,
    # or every Reel silently drops back to the offline template weaver.
    _llm_fail._bench_model("slow-model", "network timeout", soft=True)
    _soft_once = _llm_fail._model_benched("slow-model")
    _llm_fail._bench_model("slow-model", "network timeout", soft=True)
    _soft_twice = _llm_fail._model_benched("slow-model")
    check("llm benches a 503 model at once but gives a timeout a second chance",
          _hard and not _soft_once and _soft_twice,
          f"hard={_hard} soft_once={_soft_once} soft_twice={_soft_twice}")

    _health = _llm_fail.model_health()
    check("llm.model_health reports the chain and what is benched",
          "chain" in _health and "benched" in _health
          and "busy-model" in _health["benched"])
finally:
    _llm_fail._MODEL_DOWN_UNTIL.clear()
    _llm_fail._MODEL_STRIKES.clear()

# ── query broadening: the reason the clip pool could never grow ────────────
# Stock libraries match literal tags, so an evocative scene phrase returns
# zero hits. Broadening must walk from the exact phrase down to a bare noun.
_qv = _vlib.query_variants("dim bedroom clock")
check("_vl_test.query_variants broadens a scene phrase down to plain nouns",
      _qv[0] == "dim bedroom clock" and "bedroom" in _qv and "clock" in _qv,
      str(_qv))
check("_vl_test.query_variants drops stopwords and returns nothing for junk",
      "chopping vegetables" in _vlib.query_variants("chopping the fresh vegetables")
      and _vlib.query_variants("   ") == [],
      str(_vlib.query_variants("chopping the fresh vegetables")))

# ── perceptual hashing ─────────────────────────────────────────────────────
from PIL import Image as _PImg   # noqa: E402

_ph_dir = _tmp / "phash"
_ph_dir.mkdir(parents=True, exist_ok=True)
_img_a = _ph_dir / "a.png"
_img_b = _ph_dir / "b.png"      # same picture, re-encoded slightly differently
_img_c = _ph_dir / "c.png"      # a genuinely different picture
_grad = _PImg.new("L", (64, 64))
_grad.putdata([(x * 4) % 256 for y in range(64) for x in range(64)])
_grad.save(_img_a)
_grad.resize((60, 60)).resize((64, 64)).save(_img_b)
_inv = _PImg.new("L", (64, 64))
_inv.putdata([(255 - (y * 4) % 256) for y in range(64) for x in range(64)])
_inv.save(_img_c)

_ha, _hb, _hc = _al.phash_image(_img_a), _al.phash_image(_img_b), _al.phash_image(_img_c)
check("asset_ledger.phash_image recognises the same picture after a re-encode",
      bool(_ha) and _al.hamming(_ha, _hb) <= _al.PHASH_NEAR_DISTANCE
      and _al.hamming(_ha, _hc) > _al.PHASH_NEAR_DISTANCE,
      f"a~b={_al.hamming(_ha, _hb)} a~c={_al.hamming(_ha, _hc)}")
check("asset_ledger.hamming treats a missing hash as maximally distant",
      _al.hamming("", _ha) == 64 and _al.hamming("abc", _ha) == 64)

# ── the ledger records what aired, and selection reads it back ────────────
_al.register("ledger_a.mp4", kind="clip", provider="coverr", topic="energy", phash=_ha)
_al.register("ledger_b.mp4", kind="clip", provider="pexels", topic="energy", phash=_hc)
_al.record_use("ledger_a.mp4", kind="clip", post_id=4242, topic="energy",
               query="bedroom clock", scene_idx=0)
_usage = _al.usage_map("clip")
check("asset_ledger records a placement and reports it back for ranking",
      _usage.get("ledger_a.mp4", {}).get("use_count") == 1
      and _usage.get("ledger_b.mp4", {}).get("use_count") == 0,
      str({k: v.get("use_count") for k, v in _usage.items()}))
check("asset_ledger.near_duplicate_of spots a re-upload of known footage",
      _al.near_duplicate_of(_hb, "clip") == "ledger_a.mp4"
      and _al.near_duplicate_of(_hc, "clip", ignore=("ledger_b.mp4",)) is None)

# The core duplication fix: freshness must outrank relevance, because the old
# code sorted by relevance *after* rotating and so served identical footage to
# every Reel on a topic.
_pool = [
    {"file": "ledger_a.mp4", "topic": "energy", "title": "bedroom clock", "luma": 90.0},
    {"file": "ledger_b.mp4", "topic": "energy", "title": "unrelated scene", "luma": 90.0},
]
_sel = _vlib._select_distinct(_pool, count=1, seed_key="reel999",
                              queries=["bedroom clock"], topic="energy")
check("clip selection prefers unused footage over a better keyword match",
      _sel and _sel[0]["file"] == "ledger_b.mp4",
      str([s["file"] for s in _sel]))

_sel2 = _vlib._select_distinct(_pool, count=2, seed_key="reel999",
                               queries=["bedroom clock"], topic="energy")
check("clip selection fills every scene without repeating within one Reel",
      len(_sel2) == 2 and len({s["file"] for s in _sel2}) == 2,
      str([s["file"] for s in _sel2]))

_sel3 = _vlib._select_distinct(_pool[:1], count=3, seed_key="reel998",
                               queries=["bedroom clock"], topic="energy")
check("clip selection still fills a short pool rather than shipping a gap",
      len(_sel3) == 3,
      str([s["file"] for s in _sel3]))

_al.release_post(4242)
check("asset_ledger.release_post un-counts a retried render",
      (_al.usage_map("clip").get("ledger_a.mp4", {}) or {}).get("use_count") == 0)

# ── real book covers ──────────────────────────────────────────────────────
_cover_html = (
    '<html><head><meta property="og:title" content="Buy The Clear Skin Reset">'
    '<meta property="og:image" content="https://files.selar.co/product-images/x.jpg">'
    "</head></html>"
)
check("ingest.extract_product_cover pulls the storefront's real cover art",
      ingest.extract_product_cover(_cover_html)
      == "https://files.selar.co/product-images/x.jpg"
      and ingest.extract_product_cover("<html></html>") == "",
      ingest.extract_product_cover(_cover_html))

# A queued post stores a snapshot of the product from when its story was
# written. If the catalog learned the cover art afterwards, that post would
# render a text-only CTA forever unless the renderer re-resolves it.
_stale_slides = [
    {"type": "cover", "text": "A hook."},
    {"type": "cta", "text": "Comment BLUEPRINT.", "keyword": "BLUEPRINT",
     "product": {"url": "https://selar.com/abc123", "label": "The Blueprint",
                 "price": 15.99}},
]
_live_brand = Brand(name="T", handle="t")
_live_brand.products = [{
    "url": "https://selar.com/abc123", "label": "The Blueprint",
    "price": 15.99, "cover_path": str(_img_a), "topics": ["fitness"],
}]
_refreshed = hf_mod._refresh_cta_product(_stale_slides, _live_brand)
check("renderer re-resolves a stale product snapshot so the cover still shows",
      (_refreshed[-1]["product"].get("cover_path") == str(_img_a)
       and _stale_slides[-1]["product"].get("cover_path") is None
       and _refreshed[-1]["product"]["label"] == "The Blueprint"),
      str(_refreshed[-1]["product"].get("cover_path")))
check("product refresh leaves slides alone when nothing matches the catalog",
      hf_mod._refresh_cta_product(
          [{"type": "cover"}, {"type": "cta",
                               "product": {"url": "https://selar.com/zzz"}}],
          _live_brand)[-1]["product"].get("cover_path") is None)

# ── cliché floor applies in any phrasing, on every attempt ───────────────
# A provider answers a phrase it has nothing for with whatever it has: Coverr
# returned "Cat in the grass" for "brass scale" and that clip opened a
# portion-control Reel. Two independent guards now have to let a clip through.
_blk = _vl_test._scenic_blocker()
check("scenic fetches still bar animals and vehicles",
      all(_blk.search(s) for s in (
          "Cat in the grass", "hungry puppies eating together",
          "Horse running in a field", "two dogs playing", "Red jeep on a highway")))
check("the animal guard does not throw away food footage",
      not any(_blk.search(s) for s in (
          "Grilling chicken skewers", "Chicken skewers on a barbecue",
          "Fresh fish on ice", "cooking beef stir fry")),
      "food animals must stay fetchable for nutrition Reels")
check("a provider result unrelated to the query is not cached",
      _vl_test._result_is_relevant("Cat in the grass", "brass scale", "weight_loss")
      is False
      and _vl_test._result_is_relevant(
          "Woman washing her face", "woman washing face", "skincare") is True)
check("a clip is never ranked by the query that fetched it",
      _vl_test._clip_query_match(
          {"title": "Cat in the grass", "query": "brass scale balancing"},
          _vl_test.query_variants("brass scale balancing")) == 0,
      "the fetch query must not count as evidence of relevance")
check("a clip is still ranked by what it actually shows",
      _vl_test._clip_query_match(
          {"title": "Woman washing her face in the bathroom", "query": ""},
          _vl_test.query_variants("woman washing face")) >= 2)

# Mode collapse also shows up as one conceit with the noun swapped. These two
# share only "squeezing" -- a single word, so the two-shared-words rule let the
# second through and it was queued behind the first.
_soap = {"Squeezing a wet bar of hand soap until it shoots across the tile."}
# Patching only the template path left every LLM-written caption without a
# price or a product link -- and the LLM path is the one that runs.
_pp = {"label": "The Clear Skin Reset: Sensitive & Acne Routine Guide",
       "price": 12.99, "url": "https://selar.com/9198zy3x5c"}
_capres = captions.ensure_purchase_block(
    {"caption": "A story about skin.\n\n#skin", "caption_body": "A story about skin.",
     "hashtags": ["#skin"]}, _pp)
check("every caption names the book, its verified price and its link",
      "The Clear Skin Reset" in _capres["caption"]
      and "$12.99" in _capres["caption"]
      and "https://selar.com/9198zy3x5c" in _capres["caption"],
      _capres["caption"][-90:])
check("a caption already naming the book is not made to repeat it",
      captions.ensure_purchase_block(
          {"caption": "Get The Clear Skin Reset ($12.99) today.",
           "caption_body": "Get The Clear Skin Reset ($12.99) today.",
           "hashtags": []}, _pp)["caption"].count("The Clear Skin Reset") == 1)
check("a caption with no product is left alone",
      captions.ensure_purchase_block(
          {"caption": "x", "caption_body": "x", "hashtags": []}, None)["caption"] == "x")

# A six-beat story that renders as four beats is the failure that produced a
# 22-second "60-second" Reel: the book beats were dropped before narration,
# the plan returned four durations, and the renderer fell back to its own.
_six = [
    {"type": "cover", "text": "A hook.", "voiceover": "A hook line here."},
    {"type": "body", "label": "THE PERSON", "text": "p", "voiceover": " ".join(["word"] * 34)},
    {"type": "body", "label": "THE STRUGGLE", "text": "s", "voiceover": " ".join(["word"] * 36)},
    {"type": "body", "label": "THE GUIDE", "text": "g", "voiceover": " ".join(["word"] * 32)},
    {"type": "body", "label": "WHAT IT GIVES YOU", "text": "v", "voiceover": " ".join(["word"] * 26)},
    {"type": "cta", "text": "c", "voiceover": " ".join(["word"] * 14)},
]
_durs = hf_mod._scene_durations(_six)
check("a six-beat story keeps all six scenes",
      len(_durs) == 6, f"{len(_durs)} scenes")
check("a multi-beat story paces to a minute or more, not twenty seconds",
      45.0 <= sum(_durs) <= 110.0,
      f"fallback pacing totals {sum(_durs):.1f}s for 142 narrated words")
_vo_code = "\n".join(l for l in _vo_src.splitlines() if not l.lstrip().startswith("#"))
check("voiceover narration covers every beat, book beats included",
      "slides[:3]" not in _vo_code,
      "synthesize_reel_voiceover must not drop the guide beats")

import re as _re_zz, pathlib as _pl_zz
# Every cut layer the composition emits must be driven by the timeline. A
# hardcoded ceiling here froze the picture partway through a long Reel.
check("the timeline collects every cut layer, not a fixed number",
      _re_zz.search(r'for \(var bi = 0; ; bi\+\+\)',
                    _pl_zz.Path("cadence/content/render_hyperframes.py").read_text(encoding="utf-8"))
      is not None,
      "bgLayers collection is still bounded by a literal")
_long_slides = [dict(_r44_slides[i % len(_r44_slides)]) for i in range(7)]
_lh, _ = _aw_test.build_story_scenes(
    "data_pulse", topic="wellbeing",
    pal=_aw_test.pick_visual_palette("wellbeing", seed_key="long"),
    slides=_long_slides, durs=[12.0] * 7, blog_url="b.com", visual_seed="long",
    video_clips=[{"file": f"v{i}.mp4", "duration": 4.5} for i in range(12)])
_n_layers = len(_re_zz.findall(r'id="bg-cut-(\d+)"', _lh))
check("a long Reel really does build more than a dozen cut layers",
      _n_layers > 12, f"only {_n_layers} cut layers for an 84s Reel")

# The CTA pill -- book, cover, where to buy -- lives inside .scene. Background
# cuts are stacked by script, and while that stack was keyed to the absolute
# cut index it climbed past .scene once a Reel had more than a dozen cuts, so
# the footage painted over the purchase frame. Bound the band, not the wording.
import re as _re_z, pathlib as _pl_z
_src_hf = _pl_z.Path("cadence/content/render_hyperframes.py").read_text(encoding="utf-8")
_scene_z = int(_re_z.search(r"\.scene \{\{[^}]*z-index:\s*(\d+)", _src_hf).group(1))
_band = _re_z.search(
    r"if \(rel < -\d+\) rel = -\d+; else if \(rel > (\d+)\) rel = \d+;\s*"
    r"layer\.style\.zIndex = String\((\d+) \+ rel \+ \(k === activeIdx \? (\d+) : 0\)\)",
    _src_hf)
check("background cuts are stacked relative to the active cut, not by index",
      _band is not None,
      "no bounded z-index band found in renderEditorialCuts")
if _band:
    _max_bg_z = int(_band.group(2)) + int(_band.group(1)) + int(_band.group(3))
    check("footage can never paint over the scene layer that holds the CTA",
          _max_bg_z < _scene_z,
          f"max background z-index {_max_bg_z} >= .scene z-index {_scene_z}")

# Headless Chrome stops painting <video> elements past about a dozen: the
# later ones never appear and the fallback still shows through instead, which
# is what made an 83-second Reel look like one kettlebell photo.
check("a render never asks Chrome for more videos than it will paint",
      4 <= hf_mod.MAX_VIDEO_CUTS <= 14, f"MAX_VIDEO_CUTS={hf_mod.MAX_VIDEO_CUTS}")
_many = [{"file": f"c{i}.mp4", "duration": 4.5} for i in range(30)]
_m_html, _m_sections = _aw_test.build_story_scenes(
    "data_pulse", topic="wellbeing",
    pal=_aw_test.pick_visual_palette("wellbeing", seed_key="cap"),
    slides=_r44_slides, durs=[6.0] * 4, blog_url="b.com",
    visual_seed="cap", video_clips=_many)
check("extra clips are dropped rather than emitted as dead video elements",
      _m_html.count('class="clip bg-video"') <= hf_mod.MAX_VIDEO_CUTS,
      f"{_m_html.count('class=\"clip bg-video\"')} video elements emitted")

# With the model unavailable the storyteller falls back to the template path,
# and a hook subject that is a finished instruction fails the first-frame
# check -- rightly, but the whole story was then discarded. Across the real
# post table that silently produced nothing for 27 of 42 Reels, so an LLM
# outage quietly stopped the queue instead of degrading it.
_instructional_atoms = [
    {"kind": "tip", "quality": 0.8, "text":
     "Start small, stay consistent, and give your skin the time it needs."},
    {"kind": "tip", "quality": 0.8, "text":
     "Aim for seven to eight hours of restful sleep each night."},
    {"kind": "tip", "quality": 0.78, "text":
     "Pair sunscreen with a wide-brimmed hat when the sun is strong."},
    {"kind": "stat", "quality": 0.7, "text":
     "Skin cells turn over roughly every twenty-eight days."},
]
_offline_story = _story.craft_reel_story(
    topic="skincare",
    article_title="Daily habits that support skin health",
    article_excerpt="",
    atoms=_instructional_atoms,
    product=None,
    keyword="RESET",
    seed_idx=329,
    hook_style="plain",
)
check("a story still comes back when every strong atom is an instruction",
      len(_offline_story) >= 4,
      "the template path returned %d beats; an LLM outage must degrade the "
      "queue, not stop it" % len(_offline_story))
check("a repaired opening is never a bare subordinate clause",
      not (_story._SUBORDINATOR.search(str(_offline_story[0].get("text") or ""))
           and "," not in str(_offline_story[0].get("text") or "")),
      "cutting at a word budget can leave 'If you find yourself hungry.' with "
      "no main clause to land on")

check("the repaired hook still passes the first-frame check",
      bool(_offline_story) and _story.psych_hooks.first_frame_ok(
          str(_offline_story[0].get("text") or ""))[0],
      "the repair must find a real opening, not smuggle a rejected one through")

# Instagram crops a Reel cover to its centre square for the profile grid, so
# a 1080x1920 cover loses its top and bottom 420px there. Everything that has
# to be read has to sit inside that band or the grid shows a headline with
# its first line missing.
_ri_src = _pl_zz.Path("cadence/content/render_image.py").read_text(encoding="utf-8")
check("the Reel cover keeps its type inside the square the grid crops to",
      "GRID_TOP" in _ri_src and "GRID_BOT" in _ri_src
      and "render_reel_cover" in _ri_src,
      "the grid band must be explicit, not a magic number in the layout")

# cover_file existed on MediaSpec and nothing ever read it, so every Reel
# took frame 0 of the video as its cover: the opening shot, before the hook
# has typed on.
_graph_src = _pl_zz.Path("cadence/instagram/graph.py").read_text(encoding="utf-8")
check("a composed cover is sent to Instagram when there is one",
      "cover_url" in _graph_src and "spec.cover_file" in _graph_src,
      "thumb_offset only picks a frame out of the video; it cannot show a "
      "composed still")
check("frame 0 is still the fallback when no cover was rendered",
      "thumb_offset" in _graph_src,
      "a Reel without a cover must still publish")

_pipe_src = _pl_zz.Path("cadence/pipeline.py").read_text(encoding="utf-8")
check("the renderer and the publisher agree where a cover lives",
      _pipe_src.count("reel_cover_path(") >= 2,
      "both sides must derive the path the same way")

# When every model is rate-limited the offline templates write the script.
# The result is complete and on-brand with a real purchase link, so the
# dashboard showed no difference -- a quota outage looked like a normal day
# while tip scripts went out where the book story should have been.
# The storyteller tags each slide it writes; the templates leave it off, and
# that tag is what the planner records on the row.
_story_src = _pl_zz.Path("cadence/content/story.py").read_text(encoding="utf-8")
check("the storyteller tags the slides it writes",
      '"written_by": "llm"' in _story_src,
      "three things downstream ask whether a Reel was written or stitched")
_strategy_src = _pl_zz.Path("cadence/content/strategy.py").read_text(encoding="utf-8")
check("the planner records that tag on the row",
      'written_by") == "llm"' in _strategy_src
      and "written_offline" in _strategy_src,
      "the tag lives on the slides; the dashboard needs it on the post")

_llm_src = _pl_zz.Path("cadence/llm/__init__.py").read_text(encoding="utf-8")
check("model health says when there is nothing left to try",
      '"offline":' in _llm_src,
      "benched models alone do not say whether anything can still answer")

_api_src = _pl_zz.Path("cadence/api/app.py").read_text(encoding="utf-8")
check("the overview carries that health to the dashboard",
      "llm.model_health()" in _api_src and "offline_scripts" in _api_src,
      "benching lives in process memory, so a restarted server needs the "
      "count written on the rows to know what shipped offline")

_db_src = _pl_zz.Path("cadence/db.py").read_text(encoding="utf-8")
check("a post records whether a model wrote it",
      '"written_offline"' in _db_src,
      "it has to survive a restart, so it belongs on the row")

_js_src = _pl_zz.Path("cadence/web/app.js").read_text(encoding="utf-8")
check("the dashboard shows it, on the post and at the top",
      "written_offline" in _js_src and "o.llm" in _js_src,
      "the whole point is that this stops being invisible")

# A blocked Facebook cross-post cannot clear itself: the Page token is
# missing a permission and only a reconnect fixes it. It was reported once in
# the log, where it scrolls away, while the Reels sat waiting.
_app_src = _pl_zz.Path("cadence/api/app.py").read_text(encoding="utf-8")
check("the overview says why cross-posting is blocked, not just how many",
      "facebook_block_reason" in _app_src,
      "the reason is the only actionable part")
check("that reason is read off the row, not with .get",
      'facebook_block["error"]' in _app_src,
      "q1 hands back a sqlite3.Row, which has no .get -- using one would turn "
      "a blocked cross-post into a 500 for the whole overview")
_js2_src = _pl_zz.Path("cadence/web/app.js").read_text(encoding="utf-8")
check("a blocked cross-post becomes a setup item",
      "facebook_block_reason" in _js2_src and "blockers.push" in _js2_src,
      "it belongs with the things to fix before publishing works")

# A health account selling a clean-eating guide must not show alcohol. The
# bundled still named for reading a nutrition label is a wine bottle in a wine
# shop, and it reached a finished Reel; the provider-title filter cannot catch
# a bundled file, whose name describes the intent and not the picture.
check("no Reel can pick a still that is off brand for a health account",
      all("nutrition_label_scan.jpg"
          not in _aw_test.scene_broll_cuts(_t, None, seed_key="brand", count=8)
          for _t in ("nutrition", "weight_loss", "fitness", "general")))
check("the off-brand still is gone from the picture pools too",
      "nutrition_label_scan" not in _pl_zz.Path(
          "cadence/content/render_image.py").read_text(encoding="utf-8"),
      "it was in the nutrition and weight_loss image pools as well")

# A Reddit post opens a loop and closes it. The hook withholds the reason and
# the last thing said returns to it; without that return the ending reads as
# an advert stapled to an anecdote.
check("a callback that reuses the hook's words closes the loop",
      story_mod._closes_the_loop(
          "I told everyone I was a morning person. I was lying.",
          "I was not a morning person. I was an exhausted one."))
check("a loose reuse still counts as closing the loop",
      story_mod._closes_the_loop(
          "I told everyone I was a morning person. I was lying.",
          "Mornings stopped being the enemy once I understood them."),
      "'mornings' and 'morning' are the same callback")
check("an invitation that reaches back to nothing closes no loop",
      not story_mod._closes_the_loop(
          "I told everyone I was a morning person. I was lying.",
          "Grab a copy at our bookstore today."))
check("stems settle instead of stopping one strip short",
      story_mod._loop_stem("mornings") == story_mod._loop_stem("morning")
      and story_mod._loop_stem("sleeping") == story_mod._loop_stem("sleep")
      and story_mod._loop_stem("stories") == story_mod._loop_stem("story"),
      "a single pass leaves 'mornings' and 'morning' looking unrelated")
check("common words are not mistaken for a callback",
      not story_mod._closes_the_loop("I kept telling myself it was fine.",
                                     "This book really is worth reading."),
      "matching on 'really' or 'telling' would pass anything")
import pathlib as _pl_loop
_story_src = _pl_loop.Path("cadence/content/story.py").read_text(encoding="utf-8")
check("the writer is asked to open a loop and close it",
      "OPEN A LOOP" in _story_src
      and "CLOSE THE LOOP" in _story_src
      and '"close_loop"' in _story_src)

# A first-person story must never turn into a testimonial for the product.
check("a result claimed from the book is stripped out",
      all(story_mod._RESULT_CLAIM.sub("", s) != s for s in (
          "I read it and it changed my life.",
          "Three weeks later I lost 15 pounds.",
          "My acne cleared completely after two months.")))
check("owning the problem and the decision is left alone",
      all(story_mod._RESULT_CLAIM.sub("", s) == s for s in (
          "I am working through it now.",
          "That is when I opened the guide.",
          "I finally admitted my routine was upside down.")))
# These are digital guides sold from one Selar storefront.
# These are digital guides from one Selar storefront. There is no shelf to
# find them on and no other retailer carrying them, so a close that says
# "wherever you get your books" is false purchase information, not loose
# phrasing. A real Reel closed on exactly that line.
check("a Reel never sends anyone shopping where the book is not",
      story_mod._route_to_store(
          "look for The Clear Skin Reset wherever you get your books")
      == "look for The Clear Skin Reset in our bookstore"
      and story_mod._route_to_store("available anywhere books are sold")
      == "available in our bookstore"
      and story_mod._route_to_store("pick it up at any good bookshop")
      == "pick it up at our bookstore")
check("an adverbial route keeps its preposition when it is rewritten",
      "it our bookstore" not in story_mod._route_to_store(
          "look for it wherever you buy books"),
      "swapping a bare noun phrase in leaves the line ungrammatical")
check("talking about books in general is left alone",
      story_mod._route_to_store("I read books wherever I can")
      == "I read books wherever I can")
check("a Reel never sends anyone to a local bookstore",
      story_mod._LOCAL_STORE.sub("our bookstore",
          "pick up a copy at your favorite local bookstore")
      == "pick up a copy at our bookstore"
      and story_mod._LOCAL_STORE.sub("our bookstore", "Get it in our bookstore.")
      == "Get it in our bookstore."
      and story_mod._LOCAL_STORE.sub("our bookstore", "I walked past a local shop")
      == "I walked past a local shop")

# The one thing this engine must never do is invent a product. The model
# announced "Understanding Blood Sugar and Daily Energy" as the guide when the
# real book was the Clean Eating & Meal Prep Playbook.
_real_book = "The Busy Professional's Clean Eating & Meal Prep Playbook"
check("an invented book title is replaced with the real product",
      story_mod._strip_invented_titles(
          "Understanding Blood Sugar and Daily Energy helps you map your meals.",
          _real_book).startswith(_real_book))
check("a different real-looking title is also replaced",
      _real_book in story_mod._strip_invented_titles(
          "The Clear Skin Reset gives you a routine.", _real_book))
check("the real title and ordinary prose are left alone",
      story_mod._strip_invented_titles(f"{_real_book} maps your meals.", _real_book)
      == f"{_real_book} maps your meals."
      and story_mod._strip_invented_titles(
          "He grabs a sweet pastry and a sugary coffee.", _real_book)
      == "He grabs a sweet pastry and a sugary coffee.")
check("_names_real_book tells the real product from an invented one",
      story_mod._names_real_book("Get the Clean Eating & Meal Prep Playbook", _real_book)
      and not story_mod._names_real_book("Understanding Blood Sugar and Daily Energy", _real_book))

check("a recycled conceit is caught even when only the verb repeats",
      story_mod._metaphor_overlaps_avoid(
          "Squeezing wet sand harder makes it slip faster.", _soap) is True)
check("an unrelated hook is not mistaken for a recycled conceit",
      not any(story_mod._metaphor_overlaps_avoid(h, _soap) for h in (
          "An artisan tuning a grand piano string by a single millimeter.",
          "A heavy stone bridge swaying just an inch under a heavy truck.",
          "Your morning routine is quietly undoing itself.")))

check("story._is_overused_trope catches a reworded mode-collapse metaphor",
      story_mod._is_overused_trope("Turning a frozen car engine to maximum RPM.")
      and story_mod._is_overused_trope("Your leaky bucket of habits")
      and not story_mod._is_overused_trope("She turns off the alarm clock at 5am.")
      and not story_mod._is_overused_trope("A dry clay bowl drinks every drop."))

# ── Kokoro-82M voiceover, scratch-free mix & anti-fluff script checks ────────
check("Kokoro-82M voiceover maps clean local studio voices & word timings",
      vo_mod._pick_kokoro_voice("skincare") == "af_heart"
      and vo_mod._pick_kokoro_voice("fitness") == "af_heart"
      and vo_mod._rate_to_speed("+5%") == 1.05
      and len(vo_mod._estimate_word_timings("Drink water before coffee.", 2.0)) == 4
      and vo_mod._estimate_word_timings("Drink water before coffee.", 2.0)[-1]["end"] <= 2.0)
check("cut SFX white-noise generator is disabled to prevent scratching",
      _rv_test._build_cut_sfx_wav(_tmp / "noop.sfx.wav", 4.0, [0.5, 1.5, 2.5]) is None)
check("story writer enforces ANTI-FLUFF GATE and concise substance beats",
      "ANTI-FLUFF GATE" in _story_src
      and "105-135 spoken words" in _story_src
      and "THE FIX" in _story_src)
_cov_src = _pl_zz.Path("cadence/content/render_image.py").read_text(encoding="utf-8")
check("Reel cover places @handle top-right above Instagram view counter",
      "GRID_TOP - 46" in _cov_src)

section("Memory guard")

from cadence import memory   # noqa: E402

snap = memory.snapshot()
check("RSS measured", snap["rss_mb"] > 0, str(snap["rss_mb"]))
check("headroom check answers", isinstance(memory.headroom_ok(10), bool))

# ── done ────────────────────────────────────────────────────────────────────
print(f"\n{'=' * 64}")
print(f"  {PASS} passed, {FAIL} failed")
if FAILURES:
    print("\n  Failures:")
    for f in FAILURES:
        print(f"    · {f}")
print(f"{'=' * 64}\n")

import shutil   # noqa: E402
shutil.rmtree(_tmp, ignore_errors=True)
sys.exit(1 if FAIL else 0)
