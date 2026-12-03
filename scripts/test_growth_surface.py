#!/usr/bin/env python3
"""Checks for the three things an account owner actually looks at.

Kept apart from smoke_test.py deliberately: these cover the dashboard's
movement figures, carousel audio, and cover typography — surfaces that are
easy to break without any other test noticing, because nothing downstream
depends on them being *right*, only on them existing.

A movement figure is the riskiest of the three. A number that says "+21 this
week" when the baseline is three weeks old is worse than no number at all,
so most of what follows is about refusing to report rather than reporting.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

_tmp = tempfile.mkdtemp(prefix="cadence-growth-")
os.environ["CADENCE_DB_PATH"] = str(pathlib.Path(_tmp) / "t.db")
os.environ["CADENCE_MEDIA_DIR"] = str(pathlib.Path(_tmp) / "media")
os.environ["CADENCE_DRY_RUN"] = "true"

from cadence import movement                                  # noqa: E402
from cadence.db import ex, init_db, now, q1                    # noqa: E402

PASS = FAIL = 0
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ok    {name}")
    else:
        FAIL += 1
        FAILURES.append(name)
        print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))


def section(title: str) -> None:
    print(f"\n{title}")


DAY = 86400
init_db()
ex("INSERT INTO accounts(id,handle,adapter,created_at) VALUES(1,'t','mock',?)", (now(),))


def reading(days_ago: float, followers: int, reach: int) -> None:
    ex("""INSERT INTO account_metrics(account_id,captured_at,followers,following,
              media_count,reach_28d) VALUES(1,?,?,0,0,?)""",
       (int(now() - days_ago * DAY), followers, reach))


# ── movement ────────────────────────────────────────────────────────────────
section("Dashboard movement")

m = movement.account_movement(1)
check("no readings means no change, not zero change",
      m["followers"]["change"] is None and m["followers"]["direction"] == "unknown",
      f"got {m['followers']}")

reading(0, 38, 121)
m = movement.account_movement(1)
check("a single reading still reports no baseline",
      m["followers"]["change"] is None,
      "one point cannot describe a trend")

ex("DELETE FROM account_metrics")
for d, f, r in [(9, 35, 0), (7, 35, 100), (3, 36, 106), (1, 38, 120), (0, 38, 121)]:
    reading(d, f, r)

m = movement.account_movement(1)
check("followers report the weekly change", m["followers"]["change"] == 3,
      f"got {m['followers']['change']}")
check("followers carry the window they describe",
      "day" in m["followers"]["label"] or "week" in m["followers"]["label"],
      f"got {m['followers']['label']!r}")
check("reach prefers the week over the day",
      m["reach_28d"]["change"] == 21,
      f"got {m['reach_28d']['change']} — a +1 daily wobble is not the trend")
check("reach says what a rolling window means",
      "rolling" in (m["reach_28d"].get("note") or ""),
      "a 28-day window moving is not 21 new people")
check("direction is derived, not guessed", m["reach_28d"]["direction"] == "up")

# A stale baseline is the failure that makes a number actively misleading.
ex("DELETE FROM account_metrics")
reading(40, 10, 10)
reading(0, 38, 121)
m = movement.account_movement(1)
check("a 40-day-old baseline is refused for a weekly figure",
      m["followers"]["change"] is None,
      f"got +{m['followers']['change']} attributed to a week it did not cover")

ex("DELETE FROM account_metrics")
for d, f, r in [(8, 50, 300), (0, 44, 240)]:
    reading(d, f, r)
m = movement.account_movement(1)
check("a fall is reported as a fall", m["followers"]["change"] == -6
      and m["followers"]["direction"] == "down", f"got {m['followers']}")

# ── publishing pace ─────────────────────────────────────────────────────────
section("Publishing pace")

pace = movement.publishing_movement(1)
check("no publishing history reports no comparison", pace["change"] is None)

for days_ago in (12, 11, 10):
    ex("""INSERT INTO posts(account_id,format,topic,status,scheduled_at,
              published_at,created_at) VALUES(1,'reel','x','published',?,?,?)""",
       (now(), int(now() - days_ago * DAY), now()))
for days_ago in (5, 4, 3, 2, 1):
    ex("""INSERT INTO posts(account_id,format,topic,status,scheduled_at,
              published_at,created_at) VALUES(1,'reel','x','published',?,?,?)""",
       (now(), int(now() - days_ago * DAY), now()))
pace = movement.publishing_movement(1)
check("pace compares this week with the one before",
      pace["value"] == 5 and pace["change"] == 2, f"got {pace}")

# ── cover typography ────────────────────────────────────────────────────────
section("Cover typography")

from cadence.content.render_image import cover_display_text  # noqa: E402

long_title = "Back Acne (‘Bacne’): Why Pimples Pop Up and How to Prevent and Get Rid of Them"
out = cover_display_text(long_title)
check("an over-long title is cut at its clause boundary",
      out.startswith("Why Pimples") and len(out) <= 72, f"got {out!r}")
check("the trim keeps the claim, not the label",
      "Pimples" in out, "the half after the colon is the headline")

short = "How long does it take to repair a damaged skin barrier?"
check("a title that already reads well is untouched",
      cover_display_text(short) == short)

check("no ellipsis is appended", "…" not in out and not out.endswith("..."),
      "a cover is a statement, not a truncated sentence")

dangling = ("Choose oil-free or non-comedogenic moisturizers that feel light "
            "on the skin and")
trimmed = cover_display_text(dangling)
check("a trim never ends on a dangling conjunction",
      not trimmed.lower().split()[-1] in {"and", "or", "the", "to", "of", "on"},
      f"got {trimmed!r}")

# ── carousel audio ──────────────────────────────────────────────────────────
section("Carousel soundtrack")

from cadence.content import render_carousel_video as rcv  # noqa: E402

res = rcv.render([], bed_path="", name="x")
check("no slides is handled, not crashed", not res.ok and res.error == "no slides")

res = rcv.render(["a.png", "b.png"], bed_path="/nope/missing.mp3", name="x")
check("a missing track falls back to the stills rather than failing the post",
      res.files == ["a.png", "b.png"] and "licensed" in res.error,
      f"got {res}")

check("slides are long enough to read", rcv.SLIDE_SECONDS >= 4.0)
check("clips are sized for upload, not for archival", rcv.CRF >= 20)

# ── what reaches the screen and the ear ─────────────────────────────────────
section("Leaked labels, overflow, and speech under speech")

from cadence.content import story as _story                   # noqa: E402

check("frame one carries a category, not a template name",
      not any(v in ("PAYOFF REVEAL", "THREE KEY SHIFTS", "ASKED & ANSWERED")
              for v in getattr(_story, "_TOPIC_TAGS", {}).values()),
      "internal style names were shipping on finished Reels")
check("every on-screen tag is short enough to read at a glance",
      all(len(v.split()) <= 2 for v in _story._TOPIC_TAGS.values()),
      f"got {_story._TOPIC_TAGS}")
check("no tag promises a count the body may not deliver",
      not any(any(w in v for w in ("THREE", "FIVE", "SEVEN"))
              for v in _story._TOPIC_TAGS.values()),
      "a viewer told to wait for a third thing that never comes feels tricked")

from PIL import Image, ImageDraw                              # noqa: E402

from cadence.content.render_image import fit_text, text_size  # noqa: E402

_probe = ImageDraw.Draw(Image.new("RGB", (1080, 1350)))
_long = ("Eating well on a budget is entirely possible by focusing on frozen "
         "produce, affordable proteins and one bulk staple per week without "
         "overspending on anything calling itself a superfood at checkout.")
for _label, _box in (("roomy", (960, 900)), ("tight", (960, 220)),
                     ("unfittable", (600, 90))):
    _f, _lines, _lh = fit_text(_probe, _long, _box, max_size=96, min_size=36)
    _widest = max(text_size(_probe, l, _f)[0] for l in _lines)
    check(f"text stays inside its box when {_label}",
          _widest <= _box[0] and len(_lines) * _lh <= _box[1],
          f"{_widest}px wide in a {_box[0]}px box, "
          f"{len(_lines) * _lh}px tall in {_box[1]}px")

from cadence.content.audio import pick_instagram_audio         # noqa: E402

ex("""INSERT INTO audio_tracks(account_id,audio_id,title,artist,audio_type,
          duration_ms,fetched_at,last_used_at,used_count,trials,reward_sum,
          last_trending_at,trending_rank)
        VALUES(1,'o1','Someone talking','@x','original_sound',
          30000,?,0,0,0,0,?,1)""", (now(), now()))
check("an original sound is refused under a voiceover",
      pick_instagram_audio(1, topic="skincare", prefer_instrumental=True) is None,
      "ducked to 6% it is chatter behind the narration, not music")
check("the same track is still usable when nothing is being spoken",
      pick_instagram_audio(1, topic="skincare", prefer_instrumental=False)
      is not None,
      "a silent Reel can ride someone's trending sound; only speech conflicts")


# ── POV framing ─────────────────────────────────────────────────────────────
section("POV hook")

from cadence.content import hooks as _hooks           # noqa: E402
from cadence.content.brand import HOOK_STYLES         # noqa: E402

second_person = "Your skin barrier takes about four weeks to rebuild after over-exfoliating."
third_person = "Retinol takes twelve weeks before results are visible."

check("POV is one more arm, not a replacement",
      "pov" in HOOK_STYLES and "identity" in HOOK_STYLES
      and "plain" in HOOK_STYLES and len(HOOK_STYLES) >= 8,
      f"got {HOOK_STYLES}")

pov = _hooks.build("pov", topic="skincare", subject=second_person)
check("POV frames a point the viewer is already inside",
      bool(pov) and pov.startswith("POV: your skin barrier"), f"got {pov!r}")

check("POV declines a third-person claim rather than inventing a scene",
      _hooks.build("pov", topic="skincare", subject=third_person) is None,
      "reframing it would mean writing an experience the source never described")

check("no style is listed twice",
      len(set(_hooks.styles())) == len(_hooks.styles()),
      f"got {_hooks.styles()} — a duplicate doubles that arm's odds")


# ── opening frame ───────────────────────────────────────────────────────────
section("Opening frame")

from cadence.content import virality  # noqa: E402

HOOK = "Three habits that clear acne faster than any serum"


def hook_score(**frames):
    return virality.score_hook(HOOK, frames=frames)


photo = dict(contrast=0.70, ink=0.38, texture=0.60, motion=0.04, lum=0.50)
card = dict(contrast=0.42, ink=0.11, texture=0.29, motion=0.01, lum=0.60)
dark = dict(contrast=0.42, ink=0.13, texture=0.31, motion=0.01, lum=0.15)
empty = dict(contrast=0.12, ink=0.003, texture=0.02, motion=0.02, lum=0.90)

s_photo, _ = hook_score(**photo)
s_card, w_card = hook_score(**card)
check("a frame showing a real scene beats one showing only type",
      s_photo > s_card, f"photo {s_photo} vs caption card {s_card}")
check("a caption card is named as one",
      any("caption card" in w.issue for w in w_card),
      "high ink over flat fill is the scroll-past pattern")

# The two ways a frame can be flat need opposite fixes, so they must not be
# reported as one fault: most of this account's failures are real photographs
# shot too dark, and telling the renderer to "use a photograph" wastes the note.
_, w_dark = hook_score(**dark)
check("a dark photograph is not called a caption card",
      not any("caption card" in w.issue for w in w_dark)
      and any("too dark" in w.issue for w in w_dark),
      f"got {[w.issue[:40] for w in w_dark]}")
check("the dark-frame fix is about exposure, not about using a photo",
      any("exposure" in w.fix for w in w_dark),
      "there is already a photograph there")

_, w_empty = hook_score(**empty)
check("an empty frame is not also charged for being flat",
      not any("caption card" in w.issue for w in w_empty),
      "it is already caught for being empty; charging twice would rank it "
      "below a card that at least says something")

# Without the measurement the scorer must not invent one.
s_blind, w_blind = virality.score_hook(HOOK, frames={"contrast": 0.42, "ink": 0.11})
check("a missing texture reading is silence, not a penalty",
      not any("caption card" in w.issue for w in w_blind),
      "ffmpeg failing to produce a frame is not evidence about the frame")

# -- reach restriction vs weak creative ------------------------------------
section("Reach audit")

from cadence.instagram import reach_audit as _ra       # noqa: E402


def _audit(reach_series, *, nf_share=None, skip=None, watch=2.0):
    a = _ra.Audit(handle="t", followers=38)
    for i, r in enumerate(reach_series):
        p = _ra.PostReach(post_id=i, media_id=str(i), published_at=1_700_000_000 + i * 86400,
                          format="reel", title="t")
        p.reach, p.views, p.watch_s, p.skip_rate = r, r, watch, skip
        if nf_share is not None and r > 0:
            p.breakdown_ok = True
            p.nonfollower_reach = int(r * nf_share)
            p.follower_reach = r - p.nonfollower_reach
        a.posts.append(p)
    _ra._interpret(a)
    return a


# The account's own shape: ~1000 views down to ~2, and nothing reaching
# non-followers any more. That is Instagram not recommending the account, and
# no amount of redesign puts those views back.
_cliff = _audit([1000, 940, 1100, 880, 6, 3, 2, 2], nf_share=0.02)
check("a reach cliff with no non-follower reach reads as restricted",
      "restricted" in _cliff.verdict.lower() and _cliff.confidence == "high",
      f"got {_cliff.confidence}: {_cliff.verdict[:70]}")
check("the restricted verdict says a redesign will not fix it",
      "not recover" in _cliff.verdict or "not being shown" in _cliff.verdict,
      "that is the whole point of running this before rebuilding")

# Small accounts often get no breakdown at all. An absent number is not a zero,
# so the verdict has to soften rather than assert.
_blind = _audit([1000, 940, 1100, 880, 6, 3, 2, 2], nf_share=None)
check("a missing breakdown lowers confidence instead of guessing",
      _blind.confidence == "medium" and "not confirmed" in _blind.verdict,
      f"got {_blind.confidence}: {_blind.verdict[:70]}")

# The opposite case, which is the one a redesign actually fixes.
_skip = _audit([400, 420, 390, 410, 380, 400, 395, 405], nf_share=0.55, skip=0.86)
check("intact reach with viewers bailing reads as a creative problem",
      "creative" in _skip.verdict.lower() and "opening frame" in _skip.verdict,
      f"got {_skip.verdict[:70]}")

_ok = _audit([300, 320, 290, 310, 305, 315, 300, 295], nf_share=0.5, skip=0.4)
check("ordinary numbers are not called a restriction",
      "restriction" not in _ok.verdict.lower() or "No restriction" in _ok.verdict,
      f"got {_ok.verdict[:70]}")

check("too little history refuses to call it either way",
      _audit([100, 2], nf_share=0.5).confidence == "low",
      "two posts is not a trend")



# -- the planned -> ready jam ------------------------------------------------
section("Render headroom")

from cadence import memory as _mem                  # noqa: E402
from cadence.config import settings as _settings    # noqa: E402

_real_rss, _real_sys = _mem.rss_mb, _mem.system_memory
_ceiling = _settings().max_rss_mb


def _headroom(rss, available):
    _mem.rss_mb = lambda: rss
    _mem.system_memory = (lambda: {}) if available is None else (lambda: {"available_mb": available})
    return _mem.headroom_ok(140)


try:
    # The jam: RSS on a long-lived CPython process is a high-water mark, so one
    # spike parked it above the ceiling and every later render tick was refused.
    # The queue filled to hundreds of 'planned' with nothing 'ready', and only a
    # restart cleared it. A host with memory to spare has to win that argument.
    check("a stale RSS high-water mark does not wedge the renderer",
          _headroom(_ceiling + 50, 4096) is True,
          "over the ceiling but 4 GB free on the host - refusing here is the jam")

    # The guard still has to do the job it was written for.
    check("a genuinely short host still defers",
          _headroom(50, 120) is False,
          "120 MB free cannot absorb a 140 MB render")
    check("room on both counts passes",
          _headroom(60, 4096) is True)
    check("over the ceiling on a tight host still defers",
          _headroom(_ceiling + 50, 300) is False,
          "300 MB is under the 4x margin that overrides the ceiling")
    check("a host it cannot read keeps the ceiling authoritative",
          _headroom(_ceiling + 50, None) is False,
          "blind and over the ceiling is the one case to stay cautious")
finally:
    _mem.rss_mb, _mem.system_memory = _real_rss, _real_sys



section("Story to Reel")

# A Story published through the Graph API cannot carry a tappable link, so the
# loop runs the other way: the Story asks for a one-word reply, and the reply
# arrives as a DM that *can* carry one. These checks cover the two ways that
# goes wrong - promising a link nothing answers, and answering with the wrong
# Reel after a newer one publishes.
from cadence.growth import dm as _dm                          # noqa: E402

REEL_A = "https://www.instagram.com/reel/AAAAAAAAAAA/"
REEL_B = "https://www.instagram.com/reel/BBBBBBBBBBB/"
_acct = {"id": 1, "handle": "t", "status": "active"}

check("with no rule yet, a Story is not allowed to promise a link",
      _dm.reel_rule_is_ready(1) is False,
      "a Story saying 'reply WATCH' that nothing answers is worse than silence")

check("a permalink that is not a URL is refused",
      _dm.point_reel_rule(1, permalink="pending", title="x") == 0
      and _dm.reel_rule_is_ready(1) is False)

_rule_id = _dm.point_reel_rule(1, permalink=REEL_A, title="Three signs you are dehydrated.")
check("publishing a Reel arms the Story-reply keyword",
      _rule_id > 0 and _dm.reel_rule_is_ready(1) is True)
check("the keyword is one a viewer can remember and type",
      _dm.reel_keyword(1) == "WATCH")

_body, _matched = _dm.build_book_catalog_dm(_acct, "WATCH")
check("replying with the keyword returns the Reel itself",
      REEL_A in _body,
      f"got: {_body[:80]!r}")
check("the reply names which Reel it is sending",
      "dehydrated" in _body.lower())
check("the link is raw, not a tracked redirect that opens a browser",
      "/l/" not in _body.split(REEL_A)[0])

_dm.point_reel_rule(1, permalink=REEL_B, title="Two minutes before bed.")
_body2, _ = _dm.build_book_catalog_dm(_acct, "WATCH")
check("a newer Reel repoints the same keyword rather than adding another",
      REEL_B in _body2 and REEL_A not in _body2)
check("repointing keeps the keyword stable",
      _dm.reel_keyword(1) == "WATCH"
      and q1("SELECT COUNT(*) n FROM dm_rules WHERE account_id=1 "
             "AND keyword IN ('WATCH','REELS','VIDEO')")["n"] == 1)

check("a reply that merely contains the word is not a request",
      _dm._matches("WATCH", "still watching it, thanks") is False,
      "word-boundary matching is what keeps this from firing on chatter")

# A second account whose book already claimed WATCH must not collide.
ex("INSERT INTO accounts(id,handle,adapter,created_at) VALUES(2,'u','mock',?)", (now(),))
_dm.create_rule(2, "WATCH", reply_text="an existing offer")
check("a keyword already in use is stepped over, not overwritten",
      _dm.reel_keyword(2) == "REELS")
_dm.point_reel_rule(2, permalink=REEL_A, title="x")
check("the pre-existing rule still says what it said",
      str(q1("SELECT reply_text t FROM dm_rules WHERE account_id=2 "
             "AND keyword='WATCH'")["t"]) == "an existing offer")

# The teaser frame itself: every keyword pill in the Story renderer has to be
# overridable. The default wording tells the viewer to comment on a Reel they
# are not looking at - the dead end this change exists to remove.
import inspect                                                # noqa: E402
from cadence.content import render_image as _ri                # noqa: E402

check("the Story renderer takes the pill wording from its caller",
      "cta_label" in inspect.signature(_ri.render_story_frame).parameters)

_src = inspect.getsource(_ri.render_story_frame)
_hard = [ln.strip() for ln in _src.splitlines()
         if "COMMENT {keyword" in ln and "pill or" not in ln]
check("no Story layout still hard-codes 'comment on the Reel'",
      not _hard,
      f"{len(_hard)} pill(s) ignore the caller: {_hard[:1]}")


section("Carousel deck")

from cadence.content import strategy as _st                   # noqa: E402

# 1. The CTA is not part of the reading path. "Move the best point last" used
#    to move it past the CTA, so the deck asked for the sale and then carried
#    on talking - visible on post 380 in the live database.
_deck = [
    {"type": "cover", "text": "Three things that wreck your sleep",
     "promised_payoff_kind": "action"},
    {"type": "body", "text": "Caffeine has a six hour half life.",
     "source_kind": "tip", "source_quality": 0.9, "index": 1},
    {"type": "body", "text": "Light at night delays melatonin by hours.",
     "source_kind": "tip", "source_quality": 0.4, "index": 2},
    {"type": "cta", "text": "Get the guide", "keyword": "ENERGY"},
]
_st._grade_and_repair(_deck, caption="c", hook_style="number", topic="energy",
                      fmt="carousel", cta_keyword="ENERGY", account_id=1)
check("the call to action is still the last slide after a repair",
      _deck[-1]["type"] == "cta",
      f"order: {[s['type'] for s in _deck]}")
check("the repair still reordered the body it was asked to reorder",
      [s["type"] for s in _deck] == ["cover", "body", "body", "cta"])

# A two-slide deck has nothing to reorder once the CTA is set aside.
_short = [
    {"type": "cover", "text": "One thing", "promised_payoff_kind": "action"},
    {"type": "body", "text": "A point.", "source_kind": "tip", "index": 1},
    {"type": "cta", "text": "Get the guide", "keyword": "ENERGY"},
]
_st._grade_and_repair(_short, caption="c", hook_style="number", topic="energy",
                      fmt="carousel", cta_keyword="ENERGY", account_id=1)
check("a deck too short to reorder is left alone",
      [s["type"] for s in _short] == ["cover", "body", "cta"])

# 2. A subtitle that only restates the headline.
check("a subtitle that repeats the headline is dropped",
      _st._distinct_support("Eat slowly and chew your food thoroughly.",
                            "Eat slowly and chew your food thoroughly to aid digestion.") == "")
check("a subtitle that adds something is kept",
      _st._distinct_support("It takes about twenty minutes.",
                            "Eat slowly to aid digestion.")
      == "It takes about twenty minutes.")
check("punctuation and case alone do not make a subtitle new",
      _st._distinct_support("EAT SLOWLY!", "Eat slowly") == "")

# 3. The cover badge is read by the audience, so it stops naming our strategy.
_jargon = [v for v in _st.CAROUSEL_STRATEGY_LABELS.values()
           if v and v.lower() in ("source-backed list", "payoff last",
                                  "relatable moment", "one specific detail",
                                  "clear takeaway")]
check("the cover badge no longer names the strategy that produced the post",
      not _jargon,
      f"still printing: {_jargon}")


section("Reel cover")

# Instagram's default cover is thumb_offset=0 - the literal first frame. The
# Reels now open on a kinetic caption, so frame zero is the first two words of
# a sentence ("Picture your"), which is what the owner was seeing in the grid.
import os as _os                                              # noqa: E402
import pathlib as _pl                                         # noqa: E402
from cadence.instagram.base import MediaSpec as _Spec          # noqa: E402
from cadence.instagram.graph import GraphAdapter as _Graph     # noqa: E402

_sent: dict = {}


class _FakeGraph(_Graph):
    def __init__(self):            # no network, no token
        self.ig_user_id = "17841400000000000"

    def _public_url(self, local_path):
        return "https://example.test/m/" + _os.path.basename(local_path)

    def post(self, _path, **params):
        _sent.clear()
        _sent.update(params)
        return {"id": "container-1"}


_cover = _pl.Path(_tmp) / "media" / "reel99_cover.jpg"
_cover.parent.mkdir(parents=True, exist_ok=True)
_cover.write_bytes(b"not really a jpeg, but it is on disk")

_FakeGraph()._container_reel(_Spec(format="reel", files=["reel99.mp4"],
                                   caption="c", cover_file=str(_cover)))
check("a Reel with a drawn cover sends it as the cover",
      _sent.get("cover_url", "").endswith("/m/reel99_cover.jpg"),
      f"sent: {_sent.get('cover_url')!r}")
check("thumb_offset is dropped when a cover is sent",
      "thumb_offset" not in _sent,
      "Meta ignores it anyway, and sending both only invites confusion")

_FakeGraph()._container_reel(_Spec(format="reel", files=["reel99.mp4"], caption="c"))
check("with no cover drawn it still falls back to the first frame",
      _sent.get("thumb_offset") == 0 and "cover_url" not in _sent)

_FakeGraph()._container_reel(_Spec(format="reel", files=["reel99.mp4"], caption="c",
                                   cover_file=str(_cover) + ".missing"))
check("a cover path that is not on disk is not advertised to Instagram",
      "cover_url" not in _sent and _sent.get("thumb_offset") == 0,
      "Meta would fetch the URL and fail the container")

# The grid crops a 9:16 cover towards its centre, so the words have to live in
# the middle of the frame.
from cadence.content import render_image as _ri2               # noqa: E402
from cadence.pipeline import brand_for as _brand_for           # noqa: E402

_b = _brand_for({"id": 1, "handle": "t"})
_img = _ri2.render_reel_cover("Three signs your skin barrier is gone", _b,
                              "skincare", handle="t", visual_seed="reel7",
                              kicker="THE ILLUSION")
check("the cover is a full 9:16 frame", _img.size == _ri2.STORY)

_px = _img.convert("L")
_w, _h = _px.size


def _brightest(y0: int, y1: int) -> int:
    from PIL import ImageStat
    return int(ImageStat.Stat(_px.crop((0, y0, _w, y1))).extrema[0][1])


# Headline type is near-white; the photo behind it is not. A very bright pixel
# in the outer bands means type sitting where a centre crop would cut it.
_mid = _brightest(int(_h * 0.25), int(_h * 0.75))
check("the headline is set in the middle of the frame",
      _mid > 230, f"brightest pixel mid-frame is only {_mid}")
check("nothing is set in the top band a grid crop would cut",
      _brightest(0, int(_h * 0.14)) < 235)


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
