# Pick One

Code-made prediction Reels for two Instagram accounts. No stock footage, AI images or paid APIs.

| Account | Every week |
|---|---|
| **Pick One** | Five colour characters. League on Monday and Friday with a Sunday final; the brain chooses the other four days. |
| **Flag Fight** (working name) | Africa, Asia, Europe and Americas rounds Monday to Thursday. The top three of each meet in Sunday's final. The brain chooses Friday and Saturday. |

## Run it

```powershell
.venv\Scripts\python.exe prototypes\pick_one\autopilot.py
```

It makes this week and next for both accounts and skips anything already finished. Each week's folder, such as
`output/pick_one/pick_one/week_001/`, holds the videos, covers, `posting_plan.md` and `queue.json`.

## Obstacles

Every round has one: a spinning arm, bombs with a visible 3-2-1 count, or portals. League courses mix three surprise sections
(bumpers, boost, gate, warp) with two classic ones. The last half second before a win plays in slow motion. The same obstacle never
runs twice in a row, however well it does. All in `twists.py` and `games.py`.

## Trending songs

Each Reel is made twice: `name.mp4` with its own soundtrack, and `name.song.mp4` with game sounds only. When a Reel is due, Cadence
picks a song from the trending list Instagram gives apps, and Instagram adds it to the second file. So the song is current on
the day it posts, even if the Reel was made two weeks earlier. The song is never inside the file.

- The brain chooses between the biggest songs (`hits`) and the newest arrivals (`rising`). Songs that do well here are favoured.
- Neither account repeats a song either of them used in the last seven days.
- If no song fits, or Instagram refuses it, the Reel goes out with its own soundtrack.
- Only songs Instagram clears for apps are offered, so some songs trending in the app will be missing.
- It needs the Facebook Login connection in `CONNECT.md`. The volumes are `SONG_VOLUME` and `GAME_VOLUME` in `cadence/studio.py`.

## What changes by itself

- **Learning:** results come back from Cadence about 20 hours after each Reel is posted. The brain favours what works (game, opening, obstacle, song style), rests what
  clearly does not for four weeks, and undoes a change if results drop by a quarter. Each change is explained in that account's `brain.json`.
- **Trends:** dated events are in `trends.json`. Live headlines can add a country match. Countries in war, disaster or
  election news are left out that week.
- **Look:** the colours change monthly.

## What it cannot change

One post a day per account, the fixed weekly days, at most two themed Reels a week, and the approved wording. These are in
`LIMITS` in `brain.py` and only a person edits them.

## Going live

Step-by-step instructions, bios and profile pictures are in `CONNECT.md`. In short:

1. Set `CADENCE_STUDIO=true`. Both accounts appear in Cadence as drafts. Every six hours Cadence collects results, runs the
   autopilot and queues new Reels. To do the queue step by hand: `python run.py studio-sync`.
2. Connect each draft to its Instagram account. Its real username replaces the stand-in; nothing in this folder needs editing.
3. Reels wait for approval until autopilot is on. That switch covers every active account in Cadence.
4. On a server, keep `CADENCE_STUDIO_DIR` on the data volume (the Dokploy file uses `/app/data/studio`). It holds the Reels and
   everything the brain has learned. One render needs about 320 MB on top of Cadence, so give the container at least 1 GB
   (`CADENCE_MEM_LIMIT=1G`). Each run stops after 90 minutes and the next one carries on, so the first stocking may take several.

Cadence never writes wellness posts, sends book messages or posts stock comment replies on these accounts. A Reel more than 12 hours
late is left out. Cadence never rewrites, recycles or re-renders these Reels. They are not marked as AI-made, because a physics program draws them.

## Files

`games.py` the four games, `twists.py` the obstacles, `engine.py` drawing and sound, `flags.py` 51 flags, `make_week.py` rendering, `accounts.json` the two
accounts. `cadence/studio.py` is the link to Cadence.
Tests: `test_brain.py`, `test_year.py`, `scripts/test_studio.py`.
