"""Turn a planned week into seven finished Reels, covers and a posting queue.

Many rounds are simulated for each day and the most watchable are kept. League
tables and cup finalists come from the actual results. Run it through autopilot.py.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from concurrent.futures import ProcessPoolExecutor

from engine import FPS, NAMES, encode_part, join, safe_workers, song_version, total_frames
from flags import AFRICA, NAMES_BY_CODE, WORLD
from games import GAMES, draw, drop_camera

POINTS = (5, 3, 2, 1, 0)
TAGS = "#pickone #marblerace #simulation #satisfying"
WEEK = [
    ("Monday", "drop", "league_round_1", "Round 1 of the league. Pick your colour now, it plays for points all week.\n\nWho are you backing?"),
    ("Tuesday", "ring", "ring_escape", "Four rings. Five balls. One way out.\n\nPick before it starts, then send this to someone who always picks wrong."),
    ("Wednesday", "world", "country_knockout_world", "12 countries go in. One stays in.\n\nWhich country should be in the next one?"),
    ("Thursday", "tiles", "last_one_standing", "Every tile breaks after three touches.\n\nWho did you have surviving?"),
    ("Friday", "drop", "league_round_2", "Round 2. The table moves again before Sunday.\n\nStill backing the same colour?"),
    ("Saturday", "africa", "country_knockout_africa", "12 African flags. Last one inside wins.\n\nSend this to a friend from a rival country."),
    ("Sunday", "drop", "league_final", "The final. Double points, one champion.\n\nWho did you back on Monday?"),
]


PACE = {"short": .1, "medium": .45, "long": .85}
SPAN = {"ring": (9.5, 15), "tiles": (10, 18), "flags": (12, 18)}      # seconds, with the slow-motion finish
USUAL = {"ring": "portals", "tiles": "bombs", "flags": "sweeper"}


def simulate(slot, seed):
    game = GAMES[slot["game"]][0]
    if slot["game"] == "drop":                           # league courses always mix several obstacles
        return game(seed)
    twist = slot.get("twist") or USUAL[slot["game"]]
    return game(seed, slot["codes"], twist) if slot["game"] == "flags" else game(seed, twist)


def attempt(job):
    """Try one seed for one slot. The value rewards a close round of the length the slot asked for."""
    key, slot, seed = job
    race = simulate(slot, seed)
    if race is None:
        return None
    value = race["score"]
    if slot.get("pace") and slot["game"] in SPAN:
        low, high = SPAN[slot["game"]]
        value -= 1.2 * abs(len(race["frames"]) / FPS - low - (high - low) * PACE[slot["pace"]])
    return key, value, seed, race["winner"], race.get("order")


def hand_planned(start):
    """The first week of Pick One, written by hand but recorded so the brain can learn from it too."""
    # The USA is swapped for Canada in this week's world round: it was in conflict news when the week was made.
    codes = {"world": [c for c in WORLD if c != "USA"] + ["CAN"], "africa": AFRICA}
    slots = []
    for n, (day, game, stem, caption) in enumerate(WEEK):
        kind = "flags" if game in codes else game
        choices = dict(game=kind, ask="send" if "end this to" in caption else "comment", hour="16", song=("hits", "rising")[n % 2])
        if kind != "drop":
            choices.update(hook="pick", pace="medium", twist="bombs" if day == "Saturday" else USUAL[kind])
        slots.append(dict(id=f"pick_one-w001d{n + 1}", date=(start + dt.timedelta(days=n)).isoformat(), day=day, hour="16", game=kind,
                          codes=codes.get(game), stem=stem, caption=caption, choices=choices, twist=choices.get("twist"), theme=None))
    return slots


def add_points(before, order, double=1):
    after = list(before)
    for place, i in enumerate(order):
        after[i] += POINTS[place] * double
    return after


def pick_league(found):
    """Best three rounds that leave the title open until the final."""
    top = sorted((r for r in found if r[0] == "drop"), key=lambda r: -r[1])[:26]
    best = None
    for a in top:
        one = add_points([0] * 5, a[4])
        for b in top:
            two = add_points(one, b[4])
            for c in top:
                if len({a[2], b[2], c[2]}) < 3:
                    continue
                end = add_points(two, c[4], 2)
                ranked = sorted(end, reverse=True)
                value = (a[1] + b[1] + 1.5 * c[1] + 3 * len({a[3], b[3], c[3]}) - 1.5 * (max(two) - sorted(two)[2])
                         + (4 if ranked[0] > ranked[1] else -20))
                if best is None or value > best[0]:
                    best = (value, a, b, c)
    if best is None:
        raise RuntimeError("Not enough league rounds; raise tries")   # not SystemExit, which would stop the other account too
    return best[1:]


def make_week(slots, base, out, tries=96, workers=None, only=(), stills=False, tags=TAGS, alive=lambda: None):
    """Find races for seven planned slots, render them, and write queue.json last, as the mark of a finished week."""
    began, workers = time.time(), workers or safe_workers()
    out.mkdir(parents=True, exist_ok=True)
    slots = [{k: tuple(v) if k in ("bg", "accent") else v for k, v in s.items()} for s in slots]
    names, rounds = {"ring": "ring_escape", "tiles": "last_one_standing", "flags": "country_knockout"}, iter(("round_1", "round_2", "final"))
    for s in slots:
        s.setdefault("stem", f"league_{next(rounds)}" if s["game"] == "drop" else names[s["game"]])
    # League days share one pool of races; every other day searches its own. Finalists are not known yet,
    # but the physics does not depend on which flag a ball wears, so stand-ins are swapped out afterwards.
    searches = {("drop" if s["game"] == "drop" else n): {**s, "codes": WORLD if s.get("codes") == "qualified" else s.get("codes")}
                for n, s in enumerate(slots)}
    for s in searches.values():
        if s["game"] == "drop":
            s.pop("pace", None)
    with ProcessPoolExecutor(workers) as pool:
        jobs = [(key, slot, base + k * 100_000 + t) for t in range(tries) for k, (key, slot) in enumerate(searches.items())]
        found = [r for r in pool.map(attempt, jobs, chunksize=6) if r]
        print(f"{len(found)} of {len(jobs)} rounds were watchable, {time.time() - began:.0f}s, {workers} workers", flush=True)
        league = list(pick_league(found)) if "drop" in searches else []
        races, used, points, qualified = [], set(), [0] * 5, []
        for n, slot in enumerate(slots):
            if slot["game"] == "drop":
                race = simulate(slot, league.pop(0)[2])
                final = not league
                after = add_points(points, race["order"], 2 if final else 1)
                table = sorted(range(5), key=lambda i: (-after[i], race["order"].index(i)))
                race.update(before=points, after=after, final=final, round=3 - len(league), table=table, champion=table[0],
                            camera=drop_camera(race))
                points = after
                race.update({"bg": slot["bg"]} if "bg" in slot else {})
            else:
                rows = [r for r in found if r[0] == n]
                if not rows:
                    raise RuntimeError(f"No watchable round for {slot['day']}; raise tries")
                fresh = [r for r in rows if slot["game"] == "flags" or r[3] not in used]   # spread the wins around
                race = simulate(searches[n], max(fresh or rows, key=lambda r: r[1])[2])
                if slot["game"] != "flags":
                    used.add(race["winner"])
                else:
                    if slot["codes"] == "qualified":
                        race["codes"] = list(qualified)
                    elif slot["stem"].endswith("_round"):
                        out_order = race["frames"][-1][1]
                        qualified += [race["codes"][i] for i in (race["winner"], out_order[-1], out_order[-2])]
                race.update({k: slot[k] for k in ("title", "sub", "bg", "accent") if k in slot})
            races.append((f"{n + 1}_{slot['day'].lower()}_{slot['stem']}", slot, race))
        todo = [r for n, r in enumerate(races, 1) if not only or n in only]
        if stills:
            for stem, _, race in todo:
                total = total_frames(race)
                for k, at in enumerate((0, .3, .55, .8, 1)):
                    draw(race, min(total - 1, int(total * at))).save(out / f"still_{stem}_{k}.jpg", quality=88)
            return races
        for stem, _, race in todo:                       # one Reel at a time, so an interruption loses little
            alive()
            draw(race, 0).save(out / f"{stem}_cover.jpg", quality=93)
            if (out / f"{stem}.mp4").exists():
                continue
            total = total_frames(race)
            jobs = [(draw, race, total * k // workers, total * (k + 1) // workers, str(out / f"{stem}.part{k}.mp4")) for k in range(workers)]
            join(list(pool.map(encode_part, jobs)), race, out / f"{stem}.mp4")
        for left in out.glob("*.part?.mp4"):             # pieces from an earlier run that was cut off
            left.unlink()
    plan = [f"# Week of {slots[0]['date']}", "", "Results are listed so you can check them. Do not put them in the captions.", ""]
    queue = []
    for stem, slot, race in races:
        winner = NAMES_BY_CODE[race["codes"][race["winner"]]] if race["game"] == "flags" else NAMES[race["winner"]].title()
        result = winner + (f"; champion {NAMES[race['champion']].title()}" if race.get("final") else "")
        seconds = round(total_frames(race) / FPS, 1)
        caption = f"{slot['caption']}\n\n{tags}"
        queue.append(dict(id=slot["id"], publish_at=f"{slot['date']}T{slot['hour']}:00:00Z", video=f"{stem}.mp4", cover=f"{stem}_cover.jpg",
                          caption=caption, seconds=seconds, seed=race["seed"], result=result,
                          song=slot.get("choices", {}).get("song", "hits"), song_video=song_version(out / f"{stem}.mp4").name))
        plan += [f"## {slot['day']} {slot['date']}, {slot['hour']}:00 UTC", "", f"- Video: `{stem}.mp4` ({seconds:.0f}s)",
                 f"- Cover: `{stem}_cover.jpg`", f"- Result: {result}", "", caption, ""]
        print(f"  {slot['day']:<10}{slot['stem']:<26}{seconds:>5}s  {result}", flush=True)
    (out / "posting_plan.md").write_text("\n".join(plan), encoding="utf-8")
    (out / "queue.json").write_text(json.dumps(queue, indent=1), encoding="utf-8")
    print(f"  done in {time.time() - began:.0f}s", flush=True)
    return races
