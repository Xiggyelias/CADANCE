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



print(f"\n{'=' * 64}")

# -- the learner must not mistake a blackout for bad creative ---------------
section("Learner blackout guard")

from cadence.content import strategy as _st            # noqa: E402

_ACC = 7
ex("INSERT INTO accounts(id,handle,adapter,created_at) VALUES(?,'blackout','mock',?)",
   (_ACC, now()))
ex("""INSERT INTO arms(id,account_id,topic,format,hook_style,hour_bucket)
      VALUES(1,?,'fitness','reel','plain',2)""", (_ACC,))


def _dark_post(acct: int, days_ago: float, reach: int, readings: int = 3) -> int:
    """A published post with `readings` captures, all at the same reach."""
    published = int(now() - days_ago * DAY)
    ex("""INSERT INTO posts(account_id,format,topic,status,scheduled_at,
              published_at,arm_id,title,caption,slides_json,media_json,created_at)
          VALUES(?,'reel','fitness','published',?,?,?,'t','c','[]','[]',?)""",
       (acct, published, published, 1 if acct == 7 else 2, published))
    pid = int(q1("SELECT MAX(id) m FROM posts")["m"])
    for k in range(readings):
        ex("""INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,
                  comments,saves,shares,plays,watch_s,follows,profile_taps)
              VALUES(?,?,?,0,0,0,0,0,?,0,0,0)""",
           (pid, published + 13 * 3600 + k * 8 * 3600, reach, reach))
    return pid


# Three mature posts, every reading zero: the account's whole output going
# nowhere, which is the screenshot that prompted this guard.
_dark = [_dark_post(_ACC, 4 + i, 0) for i in range(3)]
_st._blackout_cache.clear()
check("three mature posts at zero reach reads as a blackout",
      _st.reach_blackout(_ACC) is True)
check("a zero-reach post scores nothing during a blackout",
      _st.reward_for_post(_dark[0]) is None,
      "recording 0.0 here punishes whichever arm drew the slot")
check("the learner folds nothing in rather than poisoning every arm",
      _st.learn(_ACC) == 0)
check("and says why, so a silent no-op is not read as health",
      "distribution" in str(q1(
          "SELECT message FROM events WHERE scope='strategy' "
          "ORDER BY id DESC LIMIT 1")["message"]))

# One post that reached somebody clears it at once — an account coming back
# must not stay paused for the two days its new posts take to mature.
_dark_post(_ACC, 0.5, 140)
_st._blackout_cache.clear()
check("a single post with real reach clears the blackout at once",
      _st.reach_blackout(_ACC) is False)
check("outside a blackout a mature zero is still a real failure signal",
      _st.reward_for_post(_dark[0]) == 0.0,
      "the guard must not disarm the honest-failure path")

# Too little history to call it anything. Two dark posts is a quiet week.
ex("INSERT INTO accounts(id,handle,adapter,created_at) VALUES(8,'quiet','mock',?)", (now(),))
ex("""INSERT INTO arms(id,account_id,topic,format,hook_style,hour_bucket)
      VALUES(2,8,'fitness','reel','plain',2)""")
_dark_post(8, 4, 0)
_dark_post(8, 5, 0)
_st._blackout_cache.clear()
check("two dark posts is not enough to declare a blackout",
      _st.reach_blackout(8) is False,
      f"needs {_st.BLACKOUT_MIN_POSTS}")

# -- the reward must rank on what the platform ranks on --------------------
section("Reward signals")

_ACC3 = 9
ex("INSERT INTO accounts(id,handle,adapter,created_at) VALUES(?,'reward','mock',?)",
   (_ACC3, now()))
ex("""INSERT INTO arms(id,account_id,topic,format,hook_style,hour_bucket)
      VALUES(3,?,'fitness','reel','plain',2)""", (_ACC3,))


def _scored(*, watch: float, shares: int = 2, reach: int = 200, likes: int = 6,
            saves: int = 4, follows: int = 1, replays: int = 0) -> float | None:
    published = int(now() - 3 * DAY)
    ex("""INSERT INTO posts(account_id,format,topic,status,scheduled_at,
              published_at,arm_id,title,caption,slides_json,media_json,created_at)
          VALUES(?,'reel','fitness','published',?,?,3,'t','c','[]','[]',?)""",
       (_ACC3, published, published, published))
    pid = int(q1("SELECT MAX(id) m FROM posts")["m"])
    ex("""INSERT INTO metrics(post_id,captured_at,reach,impressions,likes,
              comments,saves,shares,plays,watch_s,follows,profile_taps,replays)
          VALUES(?,?,?,?,?,0,?,?,?,?,?,0,?)""",
       (pid, published + 20 * 3600, reach, reach, likes, saves, shares,
        reach, watch, follows, replays))
    _st._blackout_cache.clear()
    return _st.reward_for_post(pid)


_finished = _scored(watch=11.5)
_bailed = _scored(watch=1.2)
check("a Reel people watched outscores one they bailed on",
      _finished is not None and _bailed is not None and _finished > _bailed,
      f"watched {_finished}, bailed {_bailed}")
check("watch time moves the score materially, not by a rounding",
      (_finished - _bailed) > 0.10,
      f"gap was {_finished - _bailed:.3f}; retention is a ranking signal, not a garnish")

# An account with no sales must not have a quarter of its scale permanently
# zeroed — that capped every reward at 0.76 and banked failure on every arm.
check("an unmonetised account can still score a clean sweep",
      _scored(watch=20.0, shares=60, likes=40, saves=20, follows=10,
              replays=100) > 0.99,
      "revenue is renormalised away until a sale is actually recorded, so a "
      "post that maxes every measurable signal is not capped below 1.0")

check("sends still carry the most weight of any single signal",
      max(_st.WEIGHTS, key=_st.WEIGHTS.get) == "send_rate")
check("the weights are a distribution, not an accident",
      abs(sum(_st.WEIGHTS.values()) - 1.0) < 1e-9,
      f"sum was {sum(_st.WEIGHTS.values())}")

# -- the opening must not start talking on frame 0 -------------------------
from cadence.content import voiceover as _vo          # noqa: E402

check("there is a silent beat before the first spoken word",
      0.3 <= _vo.LEAD_IN_S <= 1.2,
      f"got {_vo.LEAD_IN_S}s; a Reel that talks over frame 0 reads as rushed")


def _raises(fn) -> bool:
    try:
        fn()
    except Exception:
        return True
    return False


# -- the scene library refuses what it cannot account for ------------------
section("Scene library")

import json as _json                                   # noqa: E402
from cadence.content import scene_library as _sl       # noqa: E402
from cadence.config import settings as _settings       # noqa: E402

_scenes = _settings().assets_path / "scenes"


class _FakeResponse:
    def __init__(self, payload=None, content=b"") -> None:
        self._payload, self.content = payload, content

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


class _FakePexels:
    """Answers one search then serves bytes for any image URL."""

    def __init__(self, photos) -> None:
        self.photos, self.downloads = photos, 0

    def get(self, url, headers=None, params=None):
        if url.startswith(_sl.PEXELS_SEARCH):
            return _FakeResponse({"photos": self.photos})
        self.downloads += 1
        return _FakeResponse(content=bytes([255, 216, 255]) + b"0" * 64)


_photo = {"id": 999001, "photographer": "A Name",
          "url": "https://www.pexels.com/photo/999001/",
          "src": {"portrait": "https://images.example/999001-portrait.jpg"}}

_added = _sl.fetch_topic("nutrition", count=1, api_key="test-key",
                         queries=("healthy breakfast bowl",),
                         client=_FakePexels([_photo]))
check("a fetched photograph lands on disk and in the manifest",
      _added["added"] == 1 and (_scenes / _added["files"][0]).exists())
check("its provenance is recorded, not assumed",
      any(r["source_id"] == "999001" and r["licence"] == _sl.PEXELS_LICENCE
          and r["photographer"] == "A Name" for r in _sl.load_library()))
check("the fetched image joins its topic's pool",
      _added["files"][0] in _sl.topic_pool("nutrition"))

# Running it again must grow the pool, not re-download what is already held.
_again = _sl.fetch_topic("nutrition", count=1, api_key="test-key",
                         queries=("healthy breakfast bowl",),
                         client=_FakePexels([_photo]))
check("a second run skips a source id already held",
      _again["added"] == 0)

# The whole point of the manifest: an entry that cannot say why it is allowed
# to be used does not get used.
_mf = _json.loads(_sl.manifest_path().read_text(encoding="utf-8"))
_mf["images"].append({"file": _added["files"][0], "topic": "fitness", "licence": ""})
_sl.manifest_path().write_text(_json.dumps(_mf), encoding="utf-8")
check("an entry with no licence recorded is refused",
      _added["files"][0] not in _sl.topic_pool("fitness"),
      "no licence, no use — the same rule the music library runs under")

# A manifest entry pointing at a file that is not there is skipped, not raised.
_mf["images"].append({"file": "ghost_pexels_1.jpg", "topic": "energy",
                      "licence": "Pexels Licence"})
_sl.manifest_path().write_text(_json.dumps(_mf), encoding="utf-8")
check("a manifest entry with no file behind it is skipped quietly",
      "ghost_pexels_1.jpg" not in _sl.topic_pool("energy"))

check("fetching without a key refuses rather than guessing a licence",
      _raises(lambda: _sl.fetch_topic("nutrition", api_key="", count=1)))


section("Coverr")


class _CoverrResponse:
    def __init__(self, payload=None, content=b"", status_code=200):
        self._payload, self.content = payload, content
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class _FakeCoverr:
    """One search page, then bytes for any cdn URL. Records download pings."""

    def __init__(self, hits, status=200):
        self.hits, self.status = hits, status
        self.pings, self.n = [], 0

    def get(self, url, params=None, headers=None):
        if url.startswith(_sl.COVERR_SEARCH):
            if self.status != 200:
                return _CoverrResponse(status_code=self.status)
            return _CoverrResponse({"hits": self.hits, "total": len(self.hits)})
        self.n += 1
        return _CoverrResponse(content=b"fake-mp4-" + str(self.n).encode() + bytes(64))

    def patch(self, url, params=None):
        self.pings.append(url)
        return _CoverrResponse({})


def _clip(cid, *, premium=False, duration=8.0, ai=False, vertical=True):
    return {
        "id": cid, "slug": f"slug-{cid}", "title": f"Clip {cid}",
        "is_premium": premium, "is_ai_generated": ai, "is_vertical": vertical,
        "duration": duration, "max_width": 1920, "max_height": 1080,
        "contributor": {"fullname": "Sasha", "username": "roadrunner",
                        "email": "private@example.invalid"},
        "urls": {"mp4": f"https://cdn.coverr.co/videos/{cid}/1080p.mp4"},
    }


check("fetching Coverr without a key refuses rather than guessing a licence",
      _raises(lambda: _sl.fetch_topic_coverr("nutrition", api_key="", count=1)))

_cov_client = _FakeCoverr([
    _clip("aa1"),
    _clip("aa2", ai=True),
    _clip("aa3", premium=True),
    _clip("aa4", duration=90.0),
])
_cov = _sl.fetch_topic_coverr(
    "nutrition", count=10, api_key="test-key",
    queries=("breakfast",), client=_cov_client)

check("a premium clip is skipped - the account cannot licence it",
      _cov["added"] == 2 and not any("aa3" in f for f in _cov["files"]))
check("a clip longer than the cap is skipped",
      not any("aa4" in f for f in _cov["files"]))
check("whether a clip is AI-generated is recorded, not assumed",
      _cov["ai_generated"] == 1
      and sum(1 for r in _sl.load_library() if r.get("is_ai_generated")) == 1,
      "pipeline.is_ai_generated has been declaring this blind")

_rows = [r for r in _sl.load_library() if r.get("source") == "coverr"]
_blob = _json.dumps(_json.loads(_sl.manifest_path().read_text(encoding="utf-8")))
check("the contributor's email address never reaches the manifest",
      "private@example.invalid" not in _blob
      and all(r.get("photographer") == "Sasha" for r in _rows),
      "scenes.json is committed to git and baked into the image")

check("the download endpoint is pinged, as the terms require",
      len(_cov_client.pings) == 2
      and all("/stats/downloads" in u for u in _cov_client.pings))

check("the free plan records that a credit is owed",
      _cov["attribution_required"] is True
      and all(r.get("attribution_required") for r in _rows))
check("required_credits names the creator and links the source",
      any("Sasha" in line and "coverr.co" in line
          for line in _sl.required_credits()))

check("a rate-limited run reports being throttled, not an empty library",
      _sl.fetch_topic_coverr(
          "fitness", count=3, api_key="test-key", queries=("yoga",),
          client=_FakeCoverr([], status=429))["throttled"] is True,
      "0 added and 0 matched are very different facts")

_pro = _sl.fetch_topic_coverr(
    "fitness", count=1, api_key="test-key", plan="pro",
    queries=("yoga",), client=_FakeCoverr([_clip("bb1")]))
check("a Pro plan owes no credit",
      _pro["attribution_required"] is False)

for _r in _sl.load_library():
    if _r.get("source") == "coverr":
        try:
            (_scenes / _r["file"]).unlink()
        except OSError:
            pass
try:
    _sl.manifest_path().unlink()
except OSError:
    pass



section("Credits in the caption")

from cadence import pipeline as _pipe                      # noqa: E402
from cadence.content import anim_worlds as _aw             # noqa: E402

_cred_client = _FakeCoverr([_clip("cc1"), _clip("cc2")])
_sl.fetch_topic_coverr("nutrition", count=2, api_key="test-key",
                       queries=("breakfast",), client=_cred_client)
_cc = [r["file"] for r in _sl.load_library() if r.get("source") == "coverr"]

# Both clips are by the same creator, so they render the same credit line.
# Deduplicating before the filter would drop the second file's claim with the
# duplicate text, and a Reel using only that file would credit nobody.
check("a file is credited even when another file says the same words",
      len(_cc) == 2 and len(_sl.credits_for([_cc[1]])) == 1,
      "dedupe has to come after the filter, not during the walk")
check("a file that owes nothing asks for nothing",
      _sl.credits_for(["energy_dark.jpg"]) == [])
check("two files, one creator, one line",
      len(_sl.credits_for(_cc)) == 1)

_real_assets = _aw.scene_assets_for


def _with_assets(names, fn):
    _aw.scene_assets_for = lambda *a, **k: list(names)
    try:
        return fn()
    finally:
        _aw.scene_assets_for = _real_assets


_plain = _with_assets(
    ["energy_dark.jpg"],
    lambda: _pipe._with_scene_credits("Protein at breakfast.", "nutrition", [], 7))
check("a Reel owing no credit keeps the caption it was given",
      _plain == "Protein at breakfast.")

_credited = _with_assets(
    _cc, lambda: _pipe._with_scene_credits("Protein at breakfast.",
                                           "nutrition", [], 7))
check("a Reel using Coverr footage carries the credit",
      "Coverr" in _credited and _credited.startswith("Protein at breakfast."))
check("the credit names the creator and links an address that exists",
      "Sasha" in _credited and "coverr.co" in _credited,
      "the API gives no profile URL, so none is invented")

_twice = _with_assets(
    _cc, lambda: _pipe._with_scene_credits(_credited, "nutrition", [], 7))
check("rendering twice does not stack the same credit up",
      _twice == _credited)

_full = "x" * (_pipe.MAX_IG_CAPTION - 5)
_squeezed = _with_assets(
    _cc, lambda: _pipe._with_scene_credits(_full, "nutrition", [], 7))
check("a caption with no room is left whole, not cut mid-credit",
      _squeezed == _full and len(_squeezed) <= _pipe.MAX_IG_CAPTION,
      "a half-written credit is worse than a logged warning")

for _n in _cc:
    try:
        (_scenes / _n).unlink()
    except OSError:
        pass
try:
    _sl.manifest_path().unlink()
except OSError:
    pass



section("Dead links never leave the building")

from cadence.growth import dm as _dm                       # noqa: E402

_dm_settings = _dm.settings


class _PubUrl:
    def __init__(self, inner, url):
        self._inner, self.public_url = inner, url

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _at_host(url, fn):
    _dm.settings = lambda: _PubUrl(_dm_settings(), url)
    try:
        return fn()
    finally:
        _dm.settings = _dm_settings


_stale = ("Here is your copy of The Clear Skin Reset ($12.99)" + chr(10)
          + "http://localhost:8080/l/o6lxj1s" + chr(10) + chr(10) + "Inside you get:")

_live, _dead = _at_host("https://cadence.example",
                        lambda: _dm.deliverable(_stale))
check("a rule written on a laptop is re-pointed at the live host",
      "https://cadence.example/l/o6lxj1s" in _live and _dead == [],
      "the short link is baked into the reply when the rule is written")
check("re-pointing keeps the slug intact",
      "localhost" not in _live and _live.endswith("Inside you get:"))

_same, _still = _at_host("http://localhost:8080",
                         lambda: _dm.deliverable(_stale))
check("with nothing public configured the link is reported dead",
      _still == ["http://localhost:8080/l/o6lxj1s"])

_body, _refusal = _at_host(
    "http://localhost:8080", lambda: _dm._send_guard(_stale, 1, "keyword RESET"))
check("a DM carrying a dead link is refused, not sent",
      _refusal == "unreachable_link",
      "it spends the one private reply that comment is allowed")

_ok_body, _ok_refusal = _at_host(
    "https://cadence.example", lambda: _dm._send_guard(_stale, 1, "keyword RESET"))
check("the same DM goes out once the host is real",
      _ok_refusal == "" and "cadence.example" in _ok_body)

_plain, _none = _at_host("https://cadence.example",
                         lambda: _dm.deliverable("No links in this one at all."))
check("a reply with no link is left exactly as written",
      _plain == "No links in this one at all." and _none == [])

_ext = "Grab it at https://selar.com/9198zy3x5c today"
_kept, _fine = _at_host("https://cadence.example", lambda: _dm.deliverable(_ext))
check("a real external checkout link is not touched",
      _kept == _ext and _fine == [])



section("What earns the first three seconds")

from cadence.content import hooks as _hk                   # noqa: E402
from cadence.content import virality as _vir               # noqa: E402
from cadence.content import story as _story                # noqa: E402
import random as _random                                   # noqa: E402
import re as _re                                           # noqa: E402

# Every one of these is a real hook this system generated and then threw
# away, because the ban list had grown to hold our own templates.
_withholding = [
    "Everything in this routine works. One thing cancels it out.",
    "Every week you keep this up costs you another restart on Monday.",
    "Get this wrong for a month and you start from zero.",
    "The price of getting this wrong: the evening you wanted.",
]
check("an open loop is not bait and is allowed to open a Reel",
      all(_hk.first_frame_ok(t)[0] for t in _withholding),
      "repetition is caught by the fingerprint; the device is not the fault")

# And these are real hooks it kept.
check("a finished instruction is refused, however sound the advice",
      not _hk.first_frame_ok(
          "Eat slowly and chew your food thoroughly to aid digestion.")[0])
check("so is a tip dressed as an opening",
      not _hk.first_frame_ok(
          "Limit your daily task list to three essential priorities.")[0])

check("bait that names nothing is still refused",
      not _hk.first_frame_ok("You won't believe what happens next here")[0])

check("an imperative that withholds is allowed through",
      _hk.first_frame_ok("Stop doing this one thing at 3pm")[0]
      and _hk.withholds("Stop doing this one thing at 3pm"),
      "the verb is not the problem; handing over the whole tip is")

check("a raw article headline is too long for frame one",
      not _hk.first_frame_ok(
          "Back Acne: Why Pimples Pop Up and How to Prevent and Get Rid of Them")[0])
check("a two-word fragment says nothing to a new viewer",
      not _hk.first_frame_ok("The marathon myth")[0])

check("is_finished_advice reads the line, not the first word",
      _hk.is_finished_advice("Add more fibre to your breakfast.")
      and not _hk.is_finished_advice("Add more fibre, but not like this."))



section("A label the learner can trust")

check("a hook filed as a number must hold a number",
      not _hk.style_matches("number", "The marathon myth")
      and _hk.style_matches("number", "Three things cancel it out."))
check("a clock time is a moment, not a quantity",
      not _hk.style_matches("number", "It always hits at 3pm at your desk.")
      and _hk.detect_style("It always hits at 3pm at your desk.") == "time_anchor")
check("a count outranks an ambient time of day",
      _hk.detect_style("Three things cancel out your morning routine.") == "number",
      "otherwise the word morning sends a list to a time-anchor template")
check("identity means a stance, not the word your",
      _hk.detect_style("Eat slowly and chew your food thoroughly.") == "plain"
      and _hk.detect_style(
          "If you have ever called a coffee a meal, this is for you.") == "identity")
check("an earned label is left alone",
      _hk.honest_style("question", "How long does this actually take?") == "question")
check("an unearned label is corrected to what was really shown",
      _hk.honest_style("number", "The marathon myth") == "myth",
      "the arm is credited for what the viewer saw, not what was ordered")


section("Long enough to read")

from cadence.content import render_hyperframes as _rh      # noqa: E402

_pace_slides = [
    {"text": "Everything in this routine works. One thing cancels it out.",
     "type": "hook"},
    {"text": "Thirty grams of protein before ten in the morning", "type": "body"},
    {"text": "Steadier energy, fewer cravings by three", "type": "body"},
    {"text": "Full breakdown on the blog", "type": "cta"},
]
_durs = _rh._scene_durations(_pace_slides)
_need = 0.6 + len(_pace_slides[0]["text"].split()) / 2.6
_hold = _aw._hook_hold_seconds(_pace_slides[0]["text"], _durs[0])

check("a ten-word hook gets long enough on screen to be read",
      _hold + 0.01 >= _need,
      "84px type reads at about 2.6 words a second, not 4.2")
check("the opening card never outlives its own cut",
      _hold <= _durs[0] + 0.01)
check("a short hook is not padded out to match",
      _rh._scene_durations(
          [{"text": "The mirror feels like a liar.", "type": "hook"}]
          + _pace_slides[1:])[0] < _durs[0],
      "it lengthens for the hook that needs it, not for every hook")
check("the film still fits the Reel budget",
      sum(_durs) <= _rh.MAX_REEL_S)
check("there is a beat of silence before the first spoken word",
      _vo.LEAD_IN_S > 0)



section("The books get a mention, not the microphone")

_cta_html = _aw._cta_footer_html(
    "PLAYBOOK", "https://balancebodyblueprint.blogspot.com",
    book_title="The Busy Professional's Clean Eating & Meal Prep Playbook")

check("the closing frame names the book it leads to",
      "Clean Eating &amp; Meal Prep Playbook" in _cta_html,
      "a viewer who never comments should still learn what is on offer")
check("a long title is trimmed from the front, keeping its name",
      _aw._book_label("The Busy Professional's Clean Eating & Meal Prep Playbook")
      == "Clean Eating & Meal Prep Playbook",
      "cutting the tail would leave a title that names no book")
# The Reel sells the book now, so the closing frame names it and invites a
# purchase. It used to lead with "Comment PLAYBOOK for the Guide", which asks
# for a DM rather than a sale and contradicts the spoken close.
check("the closing frame names the book, then says where to buy it",
      _cta_html.index("cta-book-name") < _cta_html.index("cta-action")
      and "bookstore" in _cta_html,
      "the purchase frame is the one thing the Reel is built to deliver")
check("no book, no empty line",
      "cta-book-name" not in _aw._cta_footer_html("PLAYBOOK", "https://x.y"))
check("the closing line is spoken, not just shown",
      "PLAYBOOK" in _story._loop_closing_vo(
          "Keep a savory condiment prepped for busy weekdays",
          topic="nutrition", product=None, keyword="PLAYBOOK",
          rng=_random.Random(1)),
      "a viewer with their eyes half elsewhere gets no prompt at all")
check("a question in the hook is answered, not met with a stray keyword",
      "the answer" in _story._loop_closing_vo(
          "Keep a condiment prepped", topic="nutrition", product=None,
          keyword="PLAYBOOK", rng=_random.Random(1),
          hook="Why does this keep happening?"),
      "being asked something and handed an unrelated word is a non-sequitur")
check("the spoken ask claims nothing about price",
      not any(w in _story._loop_closing_vo(
                  "Keep a savory condiment prepped", topic="nutrition",
                  product=None, keyword="PLAYBOOK", rng=_random.Random(1)).lower()
              for w in ("free", "yours", "no cost")),
      "the books are paid; the DM tells the truth about that")
check("with no keyword there is nothing to ask for",
      _story._loop_closing_vo("Keep a condiment prepped", topic="n",
                              product=None, keyword="", rng=_random.Random(1))
      == "Keep a condiment prepped.")


section("One instruction, not three")

check("a hook that is a finished instruction is refused, whatever the verb",
      not _hk.first_frame_ok("Extend your daily walk to 20 or 25 minutes.")[0],
      "this one shipped: the gate only knew the verbs someone had written down")
check("the older verbs still hold",
      not _hk.first_frame_ok("Eat more fibre at breakfast.")[0])
check("a noun that happens to be a verb is not an instruction",
      all(_hk.first_frame_ok(s)[0] for s in (
          "Sleep debt is the thing nobody counts.",
          "Rest is not the opposite of progress.",
          "Balance is not what the plan was missing.")),
      "banning these would cost more good hooks than it saves bad ones")
check("an imperative that still withholds is allowed through",
      _hk.first_frame_ok("Stop doing this before bed, or you undo the whole day.")[0],
      "the rule is about withholding, not about the mood of the verb")

check("three different walk lengths in one Reel is caught",
      _vir._quantity_clash([
          {"text": "Walk 20 minutes."},
          {"text": "Aim for 30 minutes of brisk walking."},
          {"text": "Walk for 15 minutes every day."}]) == "15, 20, 30 minutes",
      "the viewer leaves with three instructions, so with none")
check("a stated range is one instruction, not a disagreement",
      not _vir._quantity_clash([{"text": "Walk 20 or 25 minutes a day."}]))
check("the same unit spelled differently still clashes",
      _vir._quantity_clash([{"text": "Walk 20 mins."},
                            {"text": "Try 45 minutes."}]) == "20, 45 minutes")
check("different units are not a contradiction",
      not _vir._quantity_clash([{"text": "20 minutes of walking"},
                                {"text": "30 grams of protein"}]))
check("the contradiction is reported as an editorial issue",
      any("different numbers" in i for i in _vir.editorial_issues(
          [{"type": "cover", "text": "The walk nobody finishes."},
           {"type": "body", "text": "Walk 20 minutes every morning without fail."},
           {"type": "cta", "text": "Walk 45 minutes every morning without fail.",
            "source_kind": "tip"}], "")))


section("The ask is actually on screen")

_bs_slides = [
    {"type": "cover", "text": "Everything in this routine works.", "kicker": "NUTRITION"},
    {"type": "body", "index": 1, "text": "Thirty grams of protein before ten"},
    {"type": "body", "index": 2, "text": "Steadier energy by three"},
    {"type": "cta", "index": 3, "text": "Keep a condiment prepped",
     "keyword": "PLAYBOOK",
     "product": {"label": "The Busy Professional's Clean Eating & Meal Prep Playbook"}},
]
_media, _sections = _aw.build_story_scenes(
    "story_cinema", topic="nutrition", pal={}, slides=_bs_slides,
    durs=[4.0, 3.5, 3.5, 3.5], blog_url="balancebodyblueprint.blogspot.com",
    visual_seed="t")

check("the closing pill is rendered at all", 'id="cta-pill"' in _sections)
# The pill now rides inside the closing <section>, which is safe only because
# the composition's own renderAt sets every .scene's opacity frame by frame
# instead of leaving the sections to HyperFrames. Parking it inside one and
# letting something else decide when that paints is what kept the ask off
# screen before. Assert the thing that makes it safe, not the placement.
check("the composition drives its own scene visibility",
      ".scene" in _rh._TIMELINE_ENGINE_JS
      and "style.opacity" in _rh._TIMELINE_ENGINE_JS,
      "a pill inside a section nobody paints is a pill nobody sees")
check("the pill is carried by the closing scene, not left after the film",
      'id="cta-pill"' in _sections
      and _sections.index('id="cta-pill"') < _sections.rindex("</section>"))
# The closing ask now rides inside the final <section> and is timed by that
# section's own data-start, rather than hanging outside with a data-cta-from.
# The properties worth protecting are the same either way: it must begin
# inside the film and stay long enough to be read.
def _closing_ask(sections_html):
    secs = _re.findall(
        r'<section[^>]*data-start="([0-9.]+)" data-duration="([0-9.]+)"[^>]*>(.*?)</section>',
        sections_html, _re.S)
    assert secs, "no sections emitted"
    for start, dur, body in secs:
        if "cta-pill" in body:
            return float(start), float(dur)
    return float(secs[-1][0]), float(secs[-1][1])


check("the pill knows when the closing scene starts",
      _closing_ask(_sections)[0] == 11.00,
      "the ask is timed by the scene it sits in")
check("the book is named on the closing frame",
      "Clean Eating &amp; Meal Prep Playbook" in _sections)
check("the hook card still rides inside scene 0",
      _sections.index("hook-card") < _sections.index("scene-1"))

# A three-scene Reel is now the common case, so the closing ask has to land
# inside one. The scene list used to be padded out to four, which put the
# pill at 12.60s in a film that ended at 12.58s - rendered correctly, into
# dead air, where no viewer could ever see it.
_3durs = [5.0, 3.8, 3.8]
_, _s3 = _aw.build_story_scenes(
    "story_cinema", topic="fitness", pal={}, slides=_bs_slides[:2] + _bs_slides[3:],
    durs=_3durs, blog_url="balancebodyblueprint.blogspot.com", visual_seed="t")
_cta_at, _cta_dur = _closing_ask(_s3)

check("three durations make three scenes, not four",
      _s3.count("<section") == 3,
      "a padded scene starts after the video has already ended")
check("the closing ask starts inside the film",
      _cta_at < sum(_3durs),
      f"pill at {_cta_at}s of a {sum(_3durs)}s Reel")
check("the ask gets real time on screen, not a last gasp",
      min(_cta_dur, sum(_3durs) - _cta_at) >= 2.5,
      "a prompt nobody has time to read is a prompt nobody acts on")


section("The voice sets the pace, not the other way round")

_vd = [2.9, 3.4, 3.1, 2.8]
_slides4 = [
    {"text": "Everything in this routine works. One thing cancels it out.",
     "type": "hook"},
    {"text": "Thirty grams of protein before ten", "type": "body"},
    {"text": "Steadier energy by three", "type": "body"},
    {"text": "Full breakdown on the blog", "type": "cta"},
]
check("a voiced scene 0 is never stretched to its reading time",
      _rh._scene_durations(_slides4, voice_durs=_vd)[0] == 2.9,
      "the audio already exists; holding the card longer slides every later "
      "scene behind its own narration")
check("the voiced timeline is the voiceover's timeline, untouched",
      _rh._scene_durations(_slides4, voice_durs=_vd) == _vd)


section("Importing by hand")

import pathlib as _pl                                      # noqa: E402
from PIL import Image as _Image                            # noqa: E402

_drop = _pl.Path(_tmp) / "downloads"
_drop.mkdir(parents=True, exist_ok=True)
_Image.new("RGB", (1080, 1920), (40, 90, 60)).save(_drop / "tall.jpg", quality=70)
_Image.new("RGB", (1920, 1080), (40, 60, 90)).save(_drop / "wide.jpg", quality=70)
(_drop / "same-again.jpg").write_bytes((_drop / "tall.jpg").read_bytes())
(_drop / "readme.txt").write_text("not a picture", encoding="utf-8")

check("an import that cannot name its licence is refused",
      _raises(lambda: _sl.import_folder(_drop, "energy", source="someplace")),
      "the keyless route does not get to skip the rule the fetcher follows")

_imp = _sl.import_folder(_drop, "energy", source="unsplash")

check("a known source fills its licence in",
      _imp["licence"] == "Unsplash License" and _imp["added"] == 2)
check("a byte-identical file is held once, not twice",
      _imp["duplicates"] == 1)
check("a file that is neither image nor clip is skipped",
      _imp["skipped"] == 1)
check("a landscape photo is counted, not refused",
      _imp["landscape"] == 1,
      "it still renders; it just throws most of a 1080x1920 frame away")
check("imported files are copied, so the originals survive",
      (_drop / "tall.jpg").exists() and (_drop / "wide.jpg").exists())
check("an imported photograph joins its topic's pool",
      all(f in _sl.topic_pool("energy") for f in _imp["files"]))
check("the manifest records the licence that was claimed",
      all(r["licence"] == "Unsplash License" and r.get("checksum")
          for r in _sl.load_library() if r["file"] in _imp["files"]))

_again = _sl.import_folder(_drop, "energy", source="unsplash")
check("running the same import twice adds nothing",
      _again["added"] == 0 and _again["duplicates"] == 3)

for _n in _imp["files"]:
    try:
        (_scenes / _n).unlink()
    except OSError:
        pass
try:
    _sl.manifest_path().unlink()
except OSError:
    pass



section("Stock video b-roll")

from cadence.content import render_hyperframes as _rh      # noqa: E402
from cadence.content.brand import Brand as _Brand          # noqa: E402

_real_settings = _aw.settings


class _VideoOn:
    """The real settings with CADENCE_SCENE_VIDEO forced on."""

    scene_video = True

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _with_video(fn):
    _aw.settings = lambda: _VideoOn(_real_settings())
    try:
        return fn()
    finally:
        _aw.settings = _real_settings


def _plant_clips(names, topic="nutrition", licence=_sl.PEXELS_LICENCE):
    """Put clip files on disk and in the manifest, as a fetch would."""
    _scenes.mkdir(parents=True, exist_ok=True)
    data = {"images": []}
    if _sl.manifest_path().exists():
        data = _json.loads(_sl.manifest_path().read_text(encoding="utf-8"))
    for n in names:
        (_scenes / n).write_bytes(bytes(32))
        data["images"].append({
            "file": n, "topic": topic, "kind": _sl.KIND_VIDEO,
            "licence": licence, "source": "pexels", "source_id": n.split("_")[-1],
            "photographer": "A Name",
        })
    _sl.manifest_path().write_text(_json.dumps(data), encoding="utf-8")
    return [_scenes / n for n in names]


_slides = [
    {"text": "Protein at breakfast changes your day", "type": "hook"},
    {"text": "Thirty grams before ten", "type": "body"},
    {"text": "Steadier energy by three", "type": "body"},
    {"text": "Full breakdown on the blog", "type": "cta"},
]

_planted = _plant_clips(["nutrition_pexels_t901.mp4"])

# anim_worlds.scene_broll_clips and the CADENCE_SCENE_VIDEO gate are gone.
# Motion now comes from video_library, which keeps each clip's licence in its
# own clips.json, and it is no longer opt-in: a Reel that sells a book may not
# be a slideshow, so every Reel carries footage. The scene_library video pool
# below still exists and still has to keep its licence rules, so those checks
# stay; what went with the consumer are the checks that drove it.
check("clips and photographs do not leak into each other's pools",
      "nutrition_pexels_t901.mp4" in _sl.video_pool("nutrition")
      and "nutrition_pexels_t901.mp4" not in _sl.topic_pool("nutrition"))

_planted += _plant_clips(["fitness_pexels_t904.mp4"], topic="fitness", licence="")
check("a clip with no licence recorded is refused too",
      "fitness_pexels_t904.mp4" not in _sl.video_pool("fitness"))


def _comp(clips=None):
    return _rh.build_composition(
        _slides, _Brand(), "nutrition", archetype="story_cinema",
        blog_url="https://example.invalid", visual_seed="t-seed",
        video_clips=clips if clips is not None else [
            {"file": "nutrition_pexels_t901.mp4", "duration": 4.5}])


_html_off = _comp()
check("a Reel is never a slideshow, with no flag to turn motion on",
      "<video" in _html_off,
      "motion is no longer opt-in; a static Reel is ruled out")
check("with no clips at all it still renders rather than failing",
      "<img class=\"bg-img\"" in _comp([]))
check("the renderer drives the clips itself; nothing may autoplay",
      "autoplay" not in _html_off and "data-media-start" in _html_off)
check("clips are served as files, never inlined as base64",
      "data:video" not in _html_off and "assets/clips/" in _html_off)

for _f in _planted:
    try:
        _f.unlink()
    except OSError:
        pass
for _f in (_real_settings().media_path).glob("nutrition_pexels_t90*.mp4"):
    try:
        _f.unlink()
    except OSError:
        pass


# Clean up: this test writes into the real assets folder.
try:
    (_scenes / _added["files"][0]).unlink()
except OSError:
    pass
try:
    _sl.manifest_path().unlink()
except OSError:
    pass






# ---------------------------------------------------------------------------
# Pixabay. The reason it exists is that Pexels will not issue new keys, so this
# is the fetcher a fresh install can actually turn on.

class _FakePixabay:
    """One search page per endpoint, then bytes for any cdn URL."""

    def __init__(self, hits, status=200):
        self.hits, self.status = hits, status
        self.n = 0
        self.seen_params = []

    def get(self, url, params=None, headers=None):
        if url.startswith("https://pixabay.com/api"):
            self.seen_params.append(dict(params or {}))
            if self.status != 200:
                return _CoverrResponse(status_code=self.status)
            return _CoverrResponse({"hits": self.hits, "total": len(self.hits)})
        self.n += 1
        return _CoverrResponse(content=b"fake-bytes-" + str(self.n).encode())


def _pix_video(vid, *, portrait=False):
    wide = {"url": f"https://cdn.pixabay.com/v/{vid}/large.mp4",
            "width": 1920, "height": 1080}
    tall = {"url": f"https://cdn.pixabay.com/v/{vid}/medium.mp4",
            "width": 1080, "height": 1920}
    return {"id": vid, "pageURL": f"https://pixabay.com/videos/{vid}/",
            "user": "Mila", "duration": 12,
            "videos": {"large": wide, "medium": tall if portrait else wide}}


def _pix_image(iid):
    return {"id": iid, "pageURL": f"https://pixabay.com/photos/{iid}/",
            "user": "Mila", "largeImageURL": f"https://cdn.pixabay.com/p/{iid}.jpg",
            "imageWidth": 1280, "imageHeight": 1920}


check("fetching Pixabay without a key refuses rather than guessing a licence",
      _raises(lambda: _sl.fetch_topic_pixabay("nutrition", api_key="", count=1)))

_pix_client = _FakePixabay([_pix_video("p1", portrait=True), _pix_video("p2")])
_pix = _sl.fetch_topic_pixabay("nutrition", count=10, api_key="test-key",
                               queries=("breakfast",), client=_pix_client)
check("Pixabay clips land in the library", _pix["added"] == 2)
check("a clip is saved as .mp4, not under _safe_name's .jpg",
      all(f.endswith(".mp4") for f in _pix["files"]))
check("the video endpoint is asked for film, and not for an orientation "
      "it does not support",
      _pix_client.seen_params[0].get("video_type") == "film"
      and "orientation" not in _pix_client.seen_params[0])

_pix_rows = {r["source_id"]: r for r in _sl.load_library()
             if r.get("source") == "pixabay"}
check("a portrait variant is preferred when the clip has one",
      _pix_rows["p1"]["height"] == 1920 and _pix_rows["p1"]["is_vertical"])
check("a landscape-only clip is kept, and recorded as landscape rather than "
      "quietly passed off as vertical",
      _pix_rows["p2"]["width"] == 1920 and not _pix_rows["p2"]["is_vertical"])
check("the uploader is credited in the manifest even though the licence "
      "does not demand it",
      _pix_rows["p1"]["photographer"] == "Mila"
      and _pix_rows["p1"]["licence"] == _sl.PIXABAY_LICENCE
      and _pix_rows["p1"]["attribution_required"] is False)
check("Pixabay clips reach video_pool with no further wiring",
      any("pixabay" in f for f in _sl.video_pool("nutrition")))

_img_client = _FakePixabay([_pix_image("i1")])
_img = _sl.fetch_topic_pixabay("fitness", count=1, api_key="test-key",
                               queries=("gym",), kind=_sl.KIND_IMAGE,
                               client=_img_client)
check("photographs are asked for portrait, which that endpoint does support",
      _img_client.seen_params[0].get("orientation") == "vertical"
      and _img_client.seen_params[0].get("image_type") == "photo")
check("a photograph keeps the .jpg suffix", _img["files"][0].endswith(".jpg"))

_again = _sl.fetch_topic_pixabay("nutrition", count=10, api_key="test-key",
                                 queries=("breakfast",),
                                 client=_FakePixabay([_pix_video("p1")]))
check("an id already held is not downloaded twice", _again["added"] == 0)

_throttled = _sl.fetch_topic_pixabay(
    "nutrition", count=4, api_key="test-key", queries=("breakfast",),
    client=_FakePixabay([], status=429))
check("a 429 stops the run and says so, instead of hammering the endpoint",
      _throttled["throttled"] and _throttled["added"] == 0)

_broken = _sl.fetch_topic_pixabay(
    "nutrition", count=4, api_key="test-key", queries=("breakfast",),
    client=_FakePixabay([], status=500))
check("a failed search is survived rather than raised",
      _broken["added"] == 0 and not _broken["throttled"])

# Put the scenes directory back. These fetches write into the real
# cadence/assets/scenes, as every other block here does, so anything left
# behind is a file called "fake-bytes-1" sitting in the repository.
for _r in list(_sl.load_library()):
    if _r.get("source") == "pixabay":
        try:
            (_scenes / _r["file"]).unlink()
        except FileNotFoundError:
            pass
try:
    _sl.manifest_path().unlink()
except FileNotFoundError:
    pass


# ---------------------------------------------------------------------------
# The LLM scriptwriter. Every one of these is a reason to throw the model's
# answer away: the guards are the feature, not the prompt.

from cadence.content import story_llm as _sllm            # noqa: E402

_ATOMS = [
    {"kind": "tip", "text": "Most adults need seven to nine hours of sleep.",
     "support": "Short sleep raises ghrelin and lowers leptin."},
    {"kind": "fact", "text": "Sleep loss shifts the hormones that drive appetite.",
     "support": "Cravings for quick energy rise the next day."},
    {"kind": "tip", "text": "A consistent bedtime steadies the circadian rhythm.",
     "support": "Keep the room cool and dark."},
]


def _beats(*pairs):
    return {"beats": [{"text": t, "voiceover": v} for t, v in pairs]}


_GOOD = _beats(
    ("Staring at the ceiling at two in the morning.",
     "You lie awake staring at the ceiling again."),
    ("Short sleep shifts the hormones that drive appetite.",
     "Losing sleep shifts hormones that drive appetite and cravings."),
    ("Seven to nine hours steadies those hormones.",
     "Most adults need seven to nine hours of sleep."),
    ("A consistent bedtime holds the rhythm.",
     'Keep a steady bedtime. Comment "GLOW" for the guide.'),
)


class _FakeLLM:
    """Stands in for the provider so these checks never touch the network."""

    def __init__(self, payload, available=True):
        self.payload, self._available = payload, available
        self.calls = 0

    def available(self):
        return self._available

    def complete_json(self, prompt, system="", max_tokens=0):
        self.calls += 1
        self.prompt = prompt
        return self.payload


def _craft_with(payload, *, available=True, avoid=None):
    real = _sllm.llm
    _sllm.llm = _FakeLLM(payload, available)
    try:
        return _sllm.craft(topic="weight_loss", article_title="Sleep and weight",
                           atoms=_ATOMS, keyword="GLOW", avoid=avoid)
    finally:
        _sllm.llm = real


check("a clean script is accepted and shaped like the template's output",
      len(_craft_with(_GOOD)) == 4
      and _craft_with(_GOOD)[0]["type"] == "cover"
      and _craft_with(_GOOD)[-1]["type"] == "cta")

check("an offline provider writes nothing, so the template still runs",
      _craft_with(_GOOD, available=False) == [])

check("a hook that states a number is refused - the opening is a picture, "
      "not evidence",
      _craft_with(_beats(
          ("Seven hours of sleep is the number that matters.", "Seven hours is the number."),
          ("Short sleep shifts appetite hormones.", "Short sleep shifts the hormones driving appetite."),
          ("Seven to nine hours steadies them.", "Most adults need seven to nine hours."),
          ("A steady bedtime holds it.", "Keep a steady bedtime."))) == [])

check("a hook that promises a cure is refused",
      _craft_with(_beats(
          ("This cures your cravings for good.", "This cures cravings."),
          ("Short sleep shifts appetite hormones.", "Short sleep shifts the hormones driving appetite."),
          ("Seven to nine hours steadies them.", "Most adults need seven to nine hours."),
          ("A steady bedtime holds it.", "Keep a steady bedtime."))) == [])

check("a beat the article never supports is refused as invention",
      _craft_with(_beats(
          ("Standing in the kitchen at midnight.", "You stand in the kitchen at midnight."),
          ("Cold showers torch belly fat and reset metabolism.",
           "Cold showers torch belly fat and reset your metabolism entirely."),
          ("Seven to nine hours steadies hormones.", "Most adults need seven to nine hours."),
          ("A steady bedtime holds it.", "Keep a steady bedtime."))) == [])

check("two beats repeating each other are refused - no duplications",
      _craft_with(_beats(
          ("Staring at the ceiling at two in the morning.", "You lie awake again."),
          ("Most adults need seven to nine hours of sleep.", "Seven to nine hours of sleep."),
          ("Most adults need seven to nine hours of sleep.", "Seven to nine hours of sleep."),
          ("A steady bedtime holds it.", "Keep a steady bedtime."))) == [])

check("a script too long to fit 25 seconds is refused",
      _craft_with(_beats(
          ("Staring at the ceiling.", " ".join(["word"] * 15)),
          ("Short sleep shifts appetite hormones.", " ".join(["sleep"] * 15)),
          ("Seven to nine hours.", " ".join(["hours"] * 15)),
          ("A steady bedtime.", " ".join(["bedtime"] * 15)))) == [])

check("three beats instead of four is refused",
      _craft_with({"beats": _GOOD["beats"][:3]}) == [])

check("a non-JSON answer is refused rather than crashing",
      _craft_with(None) == [] and _craft_with("not json") == [])

_sc = _craft_with(_GOOD)
check("the model's lowercase clause is sentence-cased before it reaches a card",
      _craft_with(_beats(
          ("the third time the alarm rings", "the third time the alarm rings"),
          ("Short sleep shifts appetite hormones.", "Short sleep shifts the hormones driving appetite."),
          ("Seven to nine hours steadies them.", "Most adults need seven to nine hours."),
          ("A steady bedtime holds it.", "Keep a steady bedtime.")))[0]["text"].startswith("The third"))

_avoid_fake = _FakeLLM(_GOOD)
_real = _sllm.llm
_sllm.llm = _avoid_fake
try:
    _sllm.craft(topic="weight_loss", article_title="Sleep", atoms=_ATOMS,
                keyword="GLOW", avoid=["Staring at the bathroom mirror again."])
finally:
    _sllm.llm = _real
check("recent openings are named in the prompt so the model stops recycling them",
      "Staring at the bathroom mirror again." in _avoid_fake.prompt
      and '"staring at"' in _avoid_fake.prompt)

_rep = _FakeLLM(_GOOD)
_real = _sllm.llm
_sllm.llm = _rep
try:
    _out = _sllm.craft(topic="weight_loss", article_title="Sleep", atoms=_ATOMS,
                       keyword="GLOW", avoid=["Staring at the ceiling in the dark."])
finally:
    _sllm.llm = _real
check("an opening that repeats a recent one is asked again, then refused",
      _out == [] and _rep.calls == 2)


# ---------------------------------------------------------------------------
# The provider chain. One key is one point of failure, and Gemini answering 503
# for an afternoon is what this is for.

from cadence import llm as _llm                           # noqa: E402


class _Cfg:
    def __init__(self, provider="gemini", gemini="", groq="", anthropic="",
                 openai="", base="https://api.openai.com/v1"):
        self.ai_enabled = True
        self.llm_provider = provider
        self.gemini_api_key, self.groq_api_key = gemini, groq
        self.anthropic_api_key, self.openai_api_key = anthropic, openai
        self.openai_base_url = base


def _chain(cfg):
    real = _llm.settings
    _llm.settings = lambda: cfg
    try:
        return _llm._provider_chain(cfg)
    finally:
        _llm.settings = real


def _avail(cfg):
    real = _llm.settings
    _llm.settings = lambda: cfg
    try:
        return _llm.available()
    finally:
        _llm.settings = real


check("the configured provider is tried first",
      _chain(_Cfg("gemini", gemini="g", groq="q"))[0] == "gemini"
      and _chain(_Cfg("groq", gemini="g", groq="q"))[0] == "groq")

check("a second key becomes the fallback rather than sitting unused",
      _chain(_Cfg("gemini", gemini="g", groq="q")) == ["gemini", "groq"])

check("a configured provider with no key is skipped, not called to be refused",
      _chain(_Cfg("gemini", groq="q")) == ["groq"])

check("no keys means no chain and nothing reported as available",
      _chain(_Cfg("gemini")) == [] and _avail(_Cfg("gemini")) is False)

check("a key on any provider in the chain counts as available",
      _avail(_Cfg("gemini", groq="q")) is True)

check("offline is never put in the chain",
      _chain(_Cfg("offline", gemini="g")) == ["gemini"])

_tried: list[str] = []


def _fail_then_work(provider, prompt, system, max_tokens, temperature):
    _tried.append(provider)
    if provider == "gemini":
        raise RuntimeError("503 high demand")
    return "from the fallback"


_real_dispatch, _real_settings = _llm._dispatch, _llm.settings
_llm._dispatch = _fail_then_work
_llm.settings = lambda: _Cfg("gemini", gemini="g", groq="q")
try:
    _got = _llm.complete("write something")
finally:
    _llm._dispatch, _llm.settings = _real_dispatch, _real_settings

check("a provider outage moves to the next key instead of giving up",
      _got == "from the fallback" and _tried == ["gemini", "groq"])

_all_dead: list[str] = []


def _always_fail(provider, prompt, system, max_tokens, temperature):
    _all_dead.append(provider)
    raise RuntimeError("down")


_real_dispatch, _real_settings = _llm._dispatch, _llm.settings
_llm._dispatch = _always_fail
_llm.settings = lambda: _Cfg("gemini", gemini="g", groq="q")
try:
    _none = _llm.complete("write something")
finally:
    _llm._dispatch, _llm.settings = _real_dispatch, _real_settings

check("every provider failing returns empty so the template path still runs",
      _none == "" and _all_dead == ["gemini", "groq"])


# ---------------------------------------------------------------------------
# Rate limiting. The production log showed four 429s inside one second, all of
# them downloads, because a refused download was treated as that file's problem
# and the loop carried on into the next one.

class _ThrottlingPixabay:
    """Serves the search, then refuses downloads after the first few."""

    def __init__(self, hits, allow_downloads=1):
        self.hits, self.allow = hits, allow_downloads
        self.downloads = 0
        self.refused = 0

    def get(self, url, params=None, headers=None):
        if url.startswith("https://pixabay.com/api"):
            return _CoverrResponse({"hits": self.hits, "total": len(self.hits)})
        self.downloads += 1
        if self.downloads > self.allow:
            self.refused += 1
            return _CoverrResponse(status_code=429)
        return _CoverrResponse(content=b"fake-bytes-" + str(self.downloads).encode())


_throttle_hits = [_pix_image(f"t{i}") for i in range(8)]
_throttle_client = _ThrottlingPixabay(_throttle_hits, allow_downloads=2)
_throttled = _sl.fetch_topic_pixabay("nutrition", count=8, api_key="test-key",
                                     queries=("breakfast",), kind=_sl.KIND_IMAGE,
                                     client=_throttle_client)

check("a 429 while downloading stops the run instead of asking seven more times",
      _throttle_client.refused == 1)

check("what landed before the limit is kept, not thrown away",
      _throttled["added"] == 2)

check("the run reports it was throttled so the caller can back off",
      bool(_throttled.get("throttled")) is True)

import time as _time                                       # noqa: E402

_spaced = _FakePixabay([_pix_image(f"s{i}") for i in range(4)])
_t0 = _time.monotonic()
_sl.fetch_topic_pixabay("skincare", count=4, api_key="test-key",
                        queries=("serum",), kind=_sl.KIND_IMAGE, client=_spaced)
_elapsed = _time.monotonic() - _t0
check("downloads are spaced rather than fired back to back",
      _elapsed >= 3 * _sl._PIXABAY_DOWNLOAD_GAP_S * 0.8)

# This suite writes into the real scene library, so it clears up after itself.
for _r in list(_sl._read_manifest()["images"]):
    _name = str(_r.get("file") or "")
    if "_pixabay_t" in _name or "_pixabay_s" in _name:
        _p = _scenes / _name
        if _p.exists():
            _p.unlink()
_sl._write_manifest({"images": [r for r in _sl._read_manifest()["images"]
                                if "_pixabay_t" not in str(r.get("file") or "")
                                and "_pixabay_s" not in str(r.get("file") or "")]})


class _KeyedSettings:
    """The real settings, but with a Pixabay key, which the test env lacks."""

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name == "pixabay_api_key":
            return "test-key"
        return getattr(self._real, name)


_real_settings_fn = _sl.settings
_sl.settings = lambda: _KeyedSettings(_real_settings_fn())
_sl._pixabay_quiet_until = 0.0
_cool_client = _ThrottlingPixabay([_pix_image(f"t{i}") for i in range(6)],
                                  allow_downloads=0)
try:
    _sl.ensure_topic_pool("nutrition", want=99, kind=_sl.KIND_IMAGE,
                          client=_cool_client)
    _calls_after_first = _cool_client.downloads
    _sl.ensure_topic_pool("nutrition", want=99, kind=_sl.KIND_IMAGE,
                          client=_cool_client)
    _calls_after_second = _cool_client.downloads
finally:
    _sl.settings = _real_settings_fn
    _sl._pixabay_quiet_until = 0.0

check("the first top-up really reached the network, or this proves nothing",
      _calls_after_first >= 1)
check("a refusal buys quiet, so the next render does not ask again to be refused",
      _calls_after_second == _calls_after_first)


# ---------------------------------------------------------------------------
# Where the scene library lives. In the container /app/cadence/assets is owned
# by root while the process runs as `cadence`, so every fetched photograph died
# with "[Errno 13] Permission denied" - six identical lines a second, and an
# empty pool at the end of it.

import shutil as _shutil                                   # noqa: E402
import tempfile as _tempfile                               # noqa: E402


class _MovedScenes:
    """Real settings with the scene library pointed somewhere writable."""

    def __init__(self, real, target):
        self._real, self._target = real, pathlib.Path(target)

    def __getattr__(self, name):
        if name == "scenes_path":
            self._target.mkdir(parents=True, exist_ok=True)
            return self._target
        if name == "pixabay_api_key":
            return "test-key"
        return getattr(self._real, name)


_tmp_scenes = pathlib.Path(_tempfile.mkdtemp(prefix="cadence-scenes-"))
_real_settings_fn2 = _sl.settings
_sl.settings = lambda: _MovedScenes(_real_settings_fn2(), _tmp_scenes)
_sl._seeded = False
try:
    # A path that is already a directory refuses write_bytes with an OSError,
    # which is the same family as the permission error in production.
    (_tmp_scenes / "fitness_pixabay_w0.jpg").mkdir(parents=True, exist_ok=True)
    _unwritable = _ThrottlingPixabay([_pix_image(f"w{i}") for i in range(6)],
                                     allow_downloads=99)
    _blocked = _sl.fetch_topic_pixabay("fitness", count=6, api_key="test-key",
                                       kind=_sl.KIND_IMAGE, queries=("gym",),
                                       client=_unwritable)
    _downloads_when_blocked = _unwritable.downloads
finally:
    _sl.settings = _real_settings_fn2
    _sl._seeded = False

check("a directory it cannot write to stops the run instead of failing once "
      "per image",
      _downloads_when_blocked == 1)

check("a run that could not write reports itself as stopped",
      bool(_blocked.get("throttled")) is True
      and _blocked["added"] == 0)

# Seeding: moving the library must not cost the scenes that ship with the build
_seed_target = pathlib.Path(_tempfile.mkdtemp(prefix="cadence-seed-"))
_sl.settings = lambda: _MovedScenes(_real_settings_fn2(), _seed_target)
_sl._seeded = False
try:
    _resolved = _sl._scenes_dir()
    _seeded_files = len([f for f in _resolved.iterdir() if f.is_file()])
finally:
    _sl.settings = _real_settings_fn2
    _sl._seeded = False

check("moving the library seeds it from the scenes that ship with the build",
      _seeded_files >= 20)

for _d in (_tmp_scenes, _seed_target):
    _shutil.rmtree(_d, ignore_errors=True)


# ---------------------------------------------------------------------------
# Two sources. One vendor refusing should cost a Reel nothing, because the
# Pexels fetcher has been in this file all along and the top-up never used it.

class _TwoKeys:
    def __init__(self, real, pixabay="px-key", pexels="pe-key"):
        self._real, self._px, self._pe = real, pixabay, pexels

    def __getattr__(self, name):
        if name == "pixabay_api_key":
            return self._px
        if name == "pexels_api_key":
            return self._pe
        return getattr(self._real, name)


def _with_sources(*, pixabay_result, pexels_added, kind=None, **keys):
    """Run ensure_topic_pool with both fetchers stubbed; report who was asked."""
    calls = {"pixabay": 0, "pexels": 0, "pexels_count": None}

    def fake_pixabay(topic, **kw):
        calls["pixabay"] += 1
        if isinstance(pixabay_result, Exception):
            raise pixabay_result
        return dict(pixabay_result)

    def fake_pexels(topic, **kw):
        calls["pexels"] += 1
        calls["pexels_count"] = kw.get("count")
        return {"topic": topic, "added": pexels_added, "files": []}

    real_px, real_pe, real_vid = (_sl.fetch_topic_pixabay, _sl.fetch_topic,
                                  _sl.fetch_topic_videos)
    real_settings, real_pool = _sl.settings, _sl.topic_pool
    _sl.fetch_topic_pixabay, _sl.fetch_topic = fake_pixabay, fake_pexels
    _sl.fetch_topic_videos = fake_pexels
    _sl.settings = lambda: _TwoKeys(real_settings(), **keys)
    _sl.topic_pool = lambda *a, **k: []          # an empty pool, so it tops up
    _sl._pixabay_quiet_until = 0.0
    try:
        got = _sl.ensure_topic_pool("fitness", want=8,
                                    kind=kind or _sl.KIND_IMAGE)
    finally:
        (_sl.fetch_topic_pixabay, _sl.fetch_topic,
         _sl.fetch_topic_videos) = real_px, real_pe, real_vid
        _sl.settings, _sl.topic_pool = real_settings, real_pool
        _sl._pixabay_quiet_until = 0.0
    return got, calls


_ok, _c = _with_sources(pixabay_result={"added": 8, "throttled": False}, pexels_added=5)
check("when Pixabay supplies the lot, Pexels is not asked and not billed",
      _ok == 8 and _c["pexels"] == 0)

_fell, _c = _with_sources(
    pixabay_result={"added": 0, "throttled": True, "reset_after": 20.0},
    pexels_added=6)
check("a rate-limited Pixabay falls through to Pexels instead of giving up",
      _fell == 6 and _c["pexels"] == 1)

_part, _c = _with_sources(
    pixabay_result={"added": 3, "throttled": True, "reset_after": 20.0},
    pexels_added=5)
check("the fallback asks only for the shortfall, not the whole pool again",
      _part == 8 and _c["pexels_count"] == 5)

_broke, _c = _with_sources(pixabay_result=RuntimeError("boom"), pexels_added=4)
check("Pixabay raising is survivable, and Pexels still runs",
      _broke == 4 and _c["pexels"] == 1)

_novideo, _c = _with_sources(
    pixabay_result={"added": 0, "throttled": True, "reset_after": 20.0},
    pexels_added=2, kind=_sl.KIND_VIDEO)
check("a video top-up falls back to the Pexels video fetcher",
      _novideo == 2 and _c["pexels"] == 1)

_nokey, _c = _with_sources(pixabay_result={"added": 0, "throttled": True},
                           pexels_added=9, pexels="")
check("without a Pexels key nothing is invented, and Pixabay is still tried",
      _nokey == 0 and _c["pixabay"] == 1 and _c["pexels"] == 0)

check("the quiet window comes from Pixabay's own reset header",
      _sl._pixabay_reset_after(type("R", (), {"headers": {"X-RateLimit-Reset": "30"}})()) == 32.0
      and _sl._pixabay_reset_after(type("R", (), {"headers": {}})()) == _sl._PIXABAY_COOLDOWN_S)


print(f"  {PASS} passed, {FAIL} failed")
if FAILURES:
    print("\n  Failures:")
    for f in FAILURES:
        print(f"    · {f}")
print(f"{'=' * 64}\n")

import shutil   # noqa: E402
shutil.rmtree(_tmp, ignore_errors=True)
sys.exit(1 if FAIL else 0)
