#!/usr/bin/env python3
"""Checks the bridge between the Pick One studio and Cadence. No network, no Instagram.

    python scripts/test_studio.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "prototypes" / "pick_one")]
_tmp = pathlib.Path(tempfile.mkdtemp(prefix="cadence-studio-"))
os.environ.update(CADENCE_DB_PATH=str(_tmp / "test.db"), CADENCE_MEDIA_DIR=str(_tmp / "media"), CADENCE_DRY_RUN="true",
                  CADENCE_LLM_PROVIDER="offline", CADENCE_SECRET_KEY="studio-test-key-not-a-real-secret",
                  CADENCE_PUBLIC_URL="https://example.test", CADENCE_STUDIO="false", CADENCE_AUTOPILOT="false", CADENCE_ADMIN_PASSWORD="",
                  META_APP_ID="", META_APP_SECRET="", CADENCE_MONGO_URL="")

from cadence import mongo_sync, pipeline, studio  # noqa: E402
from cadence.db import ex, init_db, jload, now, q, q1  # noqa: E402

mongo_sync.configured = lambda: False         # never touch a real backup
FAILS = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}{'' if ok else '  ' + str(detail)}")
    if not ok:
        FAILS.append(name)


init_db()
check("does nothing while the studio is off", studio.job_studio() == {} and q1("SELECT COUNT(*) n FROM accounts")["n"] == 0)

entries = [{"id": "pick_one", "name": "Pick One", "handle": "@Test_Pick", "enabled": True},
           {"id": "flag_fight", "name": "Flag Fight", "handle": "", "enabled": True}]
out = _tmp / "out"
stamp = lambda hours: (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
for e in entries:
    week = out / e["id"] / "week_001"
    week.mkdir(parents=True)
    items = []
    for n, hours in enumerate((-40, -1, 30), 1):
        (week / f"{n}.mp4").write_bytes(b"finished video " + e["id"].encode() + bytes([n]))
        (week / f"{n}_cover.jpg").write_bytes(b"cover")
        (week / f"{n}.song.mp4").write_bytes(b"effects only " + e["id"].encode() + bytes([n]))
        items.append(dict(id=f"{e['id']}-w001d{n}", publish_at=stamp(hours), video=f"{n}.mp4", cover=f"{n}_cover.jpg",
                          caption="Four rings. Five balls. One way out.\n\nWho did you pick?", seconds=15.0,
                          song=("hits", "rising")[n % 2], song_video=f"{n}.song.mp4"))
    (week / "queue.json").write_text(json.dumps(items), encoding="utf-8")

check("queues finished Reels and drops one that is days late", [studio.import_queue(e, out) for e in entries] == [2, 2])
check("importing again adds nothing", [studio.import_queue(e, out) for e in entries] == [0, 0])
rows = [dict(r) for r in q("SELECT p.*,a.handle,a.posts_per_day,a.facebook_crosspost FROM posts p JOIN accounts a ON a.id=p.account_id ORDER BY p.id")]
check("each account gets only its own Reels", all(r["story_fp"].split(":")[1].startswith("pick_one" if r["account_id"] == rows[0]["account_id"] else "flag_fight") for r in rows))
check("waits for approval while autopilot is off", {r["status"] for r in rows} == {"awaiting_approval"})
check("accounts wait as drafts under a stand-in name", [(r["handle"], r["status"]) for r in q("SELECT * FROM accounts ORDER BY id")]
      == [("test_pick", "draft"), ("flag_fight", "draft")])

# -- connecting, with Instagram's answers faked: one login reaches three accounts, the wellness one first
from fastapi.testclient import TestClient         # noqa: E402
from cadence import config, flags                 # noqa: E402
from cadence.api import app as api                # noqa: E402
from cadence.instagram import onboard             # noqa: E402

wellness = ex("INSERT INTO accounts(handle,adapter,status,brand_json,ig_user_id,created_at) VALUES('wellness','graph','active','{}','111',?)", (now(),))
pages = [("111", "wellness"), ("222", "pick.one.daily"), ("333", "flagfight.daily")]


def graph(path, **params):
    if path == "me/accounts":
        return {"data": [{"id": "9" + i, "name": n, "instagram_business_account": {"id": i, "username": n}} for i, n in pages]}
    return {"data": []}


onboard._get = graph
onboard.inspect_token = lambda token: onboard.Discovery(token=token, long_lived=True, expires_at=0)
web = TestClient(api.app, raise_server_exceptions=False)
api.app.dependency_overrides[api.require_auth] = lambda: True
ids = {studio.studio_id(r): r["id"] for r in q("SELECT * FROM accounts")}
connect = lambda who, **body: web.post(f"/api/accounts/{who}/connect-token", json={"access_token": "fake", **body})  # noqa: E731
state = lambda who: dict(q1("SELECT handle,ig_user_id,status,token_expires_at FROM accounts WHERE id=?", (who,)))  # noqa: E731

unsure = connect(ids["flag_fight"])
check("refuses to guess between several Instagram accounts", unsure.status_code == 409 and "flagfight.daily" in unsure.text
      and state(ids["flag_fight"])["ig_user_id"] == "", unsure.text)
stolen = connect(ids["flag_fight"], username="wellness")
check("refuses an Instagram account another brand is using", stolen.status_code == 409 and state(ids["flag_fight"])["ig_user_id"] == "", stolen.text)
good = [connect(ids["pick_one"], username="@pick.one.daily"), connect(ids["flag_fight"], username="FlagFight.Daily")]
check("each game account connects to its own Instagram account", [r.status_code for r in good] == [200, 200]
      and state(ids["pick_one"]) == {"handle": "pick.one.daily", "ig_user_id": "222", "status": "active", "token_expires_at": -1}
      and state(ids["flag_fight"])["ig_user_id"] == "333", [r.text for r in good])
check("connecting changes nothing on the wellness account", state(wellness)["ig_user_id"] == "111")
check("a new name does not create a second account", [studio.import_queue(e, out) for e in entries] == [0, 0]
      and q1("SELECT COUNT(*) n FROM accounts")["n"] == 3)
check("connected accounts pass the go-live check", not [g for g in api._account_gaps([dict(r) for r in q("SELECT * FROM accounts")]) if "wellness" not in g])
ex("DELETE FROM accounts WHERE id=?", (wellness,))
check("one post a day, no Facebook copy", {(r["posts_per_day"], r["facebook_crosspost"]) for r in rows} == {(1.0, 0)})

keep = lambda: [(r["id"], r["title"], r["caption"], r["media_json"], r["slides_json"]) for r in q("SELECT * FROM posts ORDER BY id")]  # noqa: E731
before = keep()
web.post("/api/flags", json={"autopilot": True})
check("the dashboard's autopilot switch approves waiting Reels", {r["status"] for r in q("SELECT status FROM posts")} == {"approved"})
ex("UPDATE posts SET status='awaiting_approval'")
[studio.import_queue(e, out) for e in entries]
check("and Reels queued later need no approval", {r["status"] for r in q("SELECT status FROM posts")} == {"approved"})
from cadence.content import strategy              # noqa: E402
from cadence.db import rows_to_dicts              # noqa: E402
who = [dict(r) for r in q("SELECT * FROM accounts")]
ex("INSERT INTO posts(account_id,format,topic,title,status,scheduled_at,created_at,story_fp,archetype,media_json) VALUES(?,'reel','game','old','approved',?,?,'studio:old','studio','[]')",
   (who[0]["id"], now() - 3 * 86400, now()))
pipeline.job_watchdog()
check("a Reel that missed its day is left out, not posted late", q1("SELECT status FROM posts WHERE story_fp='studio:old'")["status"] == "skipped")
ex("DELETE FROM posts WHERE story_fp='studio:old'")
hold = [(p["id"], p["scheduled_at"]) for p in q("SELECT id,scheduled_at FROM posts")]
ex("UPDATE posts SET scheduled_at=scheduled_at+9000000")      # empty calendar: would the writer fill it?
made = [strategy.plan_ahead(a["id"], pipeline.brand_for(a)) + strategy.recycle_winners(a["id"], pipeline.brand_for(a))
        + strategy.generate_batch(a["id"], pipeline.brand_for(a), count=5)["created"] for a in who]
check("Cadence never writes wellness posts for a game account", made == [0, 0], made)
for post_id, at in hold:
    ex("UPDATE posts SET scheduled_at=? WHERE id=?", (at, post_id))
asked = []
pipeline.dm.scan_and_fulfil = lambda a: (asked.append(a), {"seen": 0, "sent": 0})[1]
pipeline.engage.triage = lambda a: (asked.append(a), {})[1]
pipeline.job_funnel(), pipeline.job_triage()
check("no book messages or stock replies to players", asked == [])
from cadence import memory                        # noqa: E402
memory.headroom_ok = lambda *a, **k: True         # how busy this computer is must not matter
if hasattr(pipeline, "headroom_ok"):
    pipeline.headroom_ok = memory.headroom_ok
for job in (pipeline.job_plan, pipeline.job_watchdog, pipeline.job_render, pipeline.job_recycle, pipeline.job_learn):
    job()
check("Cadence's other jobs leave studio Reels alone", keep() == before, [x for x in keep() if x not in before][:2])

sent = []
real = pipeline.for_account


def spying(account):
    adapter = real(account)
    publish = adapter.publish
    adapter.publish = lambda spec: (sent.append(spec), publish(spec))[1]
    return adapter


pipeline.for_account = spying
pipeline.check = lambda *a, **k: (True, "")       # the hour the test runs must not matter
due = [r["id"] for r in rows if r["story_fp"].endswith("d2")]
ex("UPDATE posts SET status='approved'")
def chart(account_id):
    """Instagram's trending list, faked: the biggest song is old news, the newest one sits lower."""
    ex("DELETE FROM audio_tracks WHERE account_id=?", (account_id,))
    for rank, (song, kind, secs, days) in enumerate((("talking", "original_sound", 30, 1), ("big", "music", 60, 9), ("short", "music", 6, 0),
                                                     ("steady", "music", 60, 8), ("new", "music", 60, 0))):
        ex("""INSERT INTO audio_tracks(account_id,audio_id,audio_type,title,artist,duration_ms,trending_rank,last_trending_at,discovered_at,fetched_at)
              VALUES(?,?,?,?,'Artist',?,?,?,?,?)""", (account_id, song, kind, song.title(), secs * 1000, rank, now(), now() - days * 86400, now()))


import random                                     # noqa: E402
random.betavariate = lambda a, b: a / (a + b)     # judge songs by their record, without the usual dice
for who_ in {r["account_id"] for r in rows}:
    chart(who_)
sample = lambda song, who_: {**dict(q1("SELECT * FROM posts WHERE id=?", (due[0],))), "audio_json": json.dumps({"song": song, "seconds": 15})}   # noqa: E731
acct = dict(q1("SELECT * FROM accounts WHERE id=?", (rows[0]["account_id"],)))
pick = lambda song: (studio.choose_song(sample(song, acct), acct, None) or {}).get("audio_id")   # noqa: E731
check("'hits' takes the biggest song, 'rising' the newest, never speech or a song too short", (pick("hits"), pick("rising")) == ("big", "new"),
      (pick("hits"), pick("rising")))
ex("UPDATE audio_tracks SET trials=4, reward_sum=0.2 WHERE audio_id='big'")
check("a song that did badly here loses its place", pick("hits") == "steady", pick("hits"))
ex("UPDATE audio_tracks SET trials=0, reward_sum=0")
ex("UPDATE accounts SET use_trending_audio=0")
off = dict(q1("SELECT * FROM accounts WHERE id=?", (acct["id"],)))
check("the dashboard's music switch turns songs off", studio.choose_song(sample("hits", off), off, None) is None)
ex("UPDATE accounts SET use_trending_audio=1")
check("publishes in preview mode", all(pipeline.publish_post(i) for i in due) and len(sent) == 2)
check("the two accounts never share a song in the same week", len({s.audio_id for s in sent}) == 2, [s.audio_id for s in sent])
check("the song plays over the effects-only copy, with the game still audible",
      all(pathlib.Path(s.files[0]).read_bytes().startswith(b"effects only") and 0 < s.video_volume < s.audio_volume for s in sent))
check("sends the right video with its cover, not marked as AI-made",
      all((b"pick_one" if s is sent[0] else b"flag_fight") in pathlib.Path(s.files[0]).read_bytes() and s.cover_file and not s.is_ai_generated for s in sent))
from cadence.instagram.base import PublishError   # noqa: E402
redo = due[1]
keep_row = dict(q1("SELECT * FROM posts WHERE id=?", (redo,)))
tried = []


def withdrawn(account):
    adapter = real(account)
    publish = adapter.publish

    def attempt(spec):
        tried.append((spec.audio_id, pathlib.Path(spec.files[0]).read_bytes()[:8]))
        if spec.audio_id:
            raise PublishError("audio is not available")
        return publish(spec)
    adapter.publish = attempt
    return adapter


pipeline.for_account = withdrawn
ex("UPDATE posts SET status='approved', published_at=0, ig_media_id='', scheduled_at=?, audio_json=? WHERE id=?",
   (now() - 60, json.dumps({"song": "hits", "seconds": 15}), redo))
went = pipeline.publish_post(redo)
check("a withdrawn song never blocks a Reel; it goes out with its own sound", went and len(tried) == 2 and tried[1] == ("", b"finished"), tried)
pipeline.for_account = spying
ex("UPDATE posts SET published_at=?, audio_json=? WHERE id=?", (keep_row["published_at"], keep_row["audio_json"], redo))
check("same title style is not mistaken for a repeat", q1("SELECT COUNT(*) n FROM posts WHERE status='skipped'")["n"] == 0)

later = q1("SELECT * FROM posts WHERE story_fp='studio:pick_one-w001d3'")
ex("UPDATE posts SET status='planned', media_json='[]' WHERE id=?", (later["id"],))
pipeline.render_post(later["id"])
again = q1("SELECT * FROM posts WHERE id=?", (later["id"],))
check("a re-render request restores the finished file", again["status"] == "approved" and jload(again["media_json"], []) == jload(later["media_json"], []))
pathlib.Path(jload(later["media_json"], [])[0]).unlink()
pipeline.publish_post(later["id"])
check("a lost file fails plainly and is never replaced", q1("SELECT status FROM posts WHERE id=?", (later["id"],))["status"] == "failed")

post = due[0]
at = q1("SELECT published_at FROM posts WHERE id=?", (post,))["published_at"]
for hours, reach in ((2, 90), (21, 800), (400, 5000)):
    ex("INSERT INTO metrics(post_id,captured_at,reach,shares,saves,likes,follows,watch_s) VALUES(?,?,?,?,?,?,?,?)",
       (post, at + hours * 3600, reach, 9, 4, 40, 3, 9.5))
check("preview posts never teach the brain", studio.export_results(entries[0], out) == 0)
ex("UPDATE posts SET ig_media_id='17900000000000001' WHERE id=?", (post,))
check("returns one settled result", studio.export_results(entries[0], out) == 1)
result = json.loads((out / "pick_one" / "results.json").read_text(encoding="utf-8"))
import brain                                      # noqa: E402
used = jload(q1("SELECT audio_json FROM posts WHERE id=?", (post,))["audio_json"], {})
if not used.get("credited"):                      # the post is new in real time; age it so its song can be judged
    ex("UPDATE posts SET published_at=? WHERE id=?", (now() - 30 * 3600, post))
    studio.learn_songs(q1("SELECT account_id FROM posts WHERE id=?", (post,))["account_id"])
count = lambda: q1("SELECT trials FROM audio_tracks WHERE audio_id=? AND account_id=?", (used["audio_id"], acct["id"]))["trials"]   # noqa: E731
first = count()
studio.learn_songs(acct["id"])
check("a song is judged by its Reel's result, once", (first, count()) == (1, 1) and result[0]["song"] == used["title"], (first, count(), result[0].get("song")))
state = brain.fresh_state()
state["posts"][result[0]["id"]] = {"week": 1, "choices": {"hour": "16"}}
check("the brain can learn from it", result[0]["reach"] == 800 and brain.record(state, result) == 1)

calls, run = [], subprocess.run
studio.subprocess.run = lambda cmd, **k: (calls.append(k["env"]), subprocess.CompletedProcess(cmd, 0, "", ""))[1]
studio.settings().studio = True
studio.sync = lambda *a: {}
studio.studio_accounts = lambda: entries
studio.job_studio()
subprocess.run = run
check("the studio job and Cadence use the same folder", calls and calls[0]["CADENCE_STUDIO_DIR"] == str(studio.OUTPUT))
moved = subprocess.run([sys.executable, "-c", "import brain; print(brain.OUT)"], cwd=studio.STUDIO, text=True, capture_output=True,
                       env={**os.environ, "CADENCE_STUDIO_DIR": str(out)})
check("that folder can be moved to the server's volume", moved.stdout.strip() == str(out), moved.stderr[-200:])

from cadence import scheduler                     # noqa: E402
sched = scheduler.start()
wait = (sched.get_job("studio").next_run_time - dt.datetime.now(dt.timezone.utc)).total_seconds()
scheduler.stop()
check("starts soon after a deploy, not six hours later", 0 < wait < 400, wait)

print(f"\n  {'All studio checks passed' if not FAILS else str(len(FAILS)) + ' FAILED'}\n")
shutil.rmtree(_tmp, ignore_errors=True)
sys.exit(1 if FAILS else 0)
