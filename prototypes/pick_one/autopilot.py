"""Keep every account stocked with finished Reels, all year, without being asked.

    python prototypes/pick_one/autopilot.py                 this week and next, for every enabled account
    python prototypes/pick_one/autopilot.py --account flag_fight

Safe to run as often as you like: finished weeks are skipped, and a week that was
interrupted is redone from its saved plan. For each account it learns from any new
results, amends its rules, reads the trends, plans, then renders. If one account
fails, the other still runs. It does not publish: it leaves a queue.json per week.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import pathlib
import sys
import time
import traceback

import brain
from make_week import hand_planned, make_week


class TimeUp(Exception):
    """The time allowed has run out. Finished Reels are kept, and the next run carries on from there."""


def keep_alive(lock, minutes):
    """Called before every Reel: shows the run is alive, and ends it cleanly once its time is up."""
    ends = time.time() + minutes * 60 if minutes is not None else math.inf

    def alive():
        lock.touch()
        if time.time() >= ends:
            raise TimeUp
    return alive


def weeks_due(account, today, ahead):
    """(number, Monday) for the current week and the next `ahead`, never before the account starts."""
    start = dt.date.fromisoformat(account["start"])
    if start.weekday():
        raise ValueError(f"{account['id']}: start must be a Monday")
    now = max(0, (today - start).days // 7)
    return [(k + 1, start + dt.timedelta(days=7 * k)) for k in range(now, now + 1 + ahead)]


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def run_account(account, today, ahead, news, tries=96, workers=None, make=make_week, alive=lambda: None):
    home, path = brain.OUT / account["id"], brain.state_path(account)
    state = brain.load(path)
    added = brain.record(state, read_json(home / "results.json", []))
    if added:
        print(f"  learned from {added} new results")
    made = []
    for week, monday in weeks_due(account, today, ahead):
        out = home / f"week_{week:03d}"
        if (out / "queue.json").exists():
            continue
        plan_file = home / f"plan_{week:03d}.json"
        slots = read_json(plan_file, None)
        if slots is None:
            for note in brain.amend(state, week):
                print("  rule change:", note)
            if week == 1 and account.get("first_week") == "hand":
                slots = hand_planned(monday)
            else:
                slots = brain.plan_week(state, week, monday, *news, account=account)
            brain.remember(state, week, slots)
            home.mkdir(parents=True, exist_ok=True)
            plan_file.write_text(json.dumps(slots, indent=1), encoding="utf-8")
            brain.save(state, path)
        print(f"  week {week}, from {monday}")
        make(slots, account["seed"] * 1_000_000_000 + week * 1_000_000, out, tries=tries, workers=workers, tags=account["tags"], alive=alive)
        made.append(week)
    brain.save(state, path)
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", help="run just this account")
    ap.add_argument("--ahead", type=int, default=1, help="extra weeks to prepare; more means older trends and less learning")
    ap.add_argument("--today", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--workers", type=int, help="default: as many as free memory allows, up to 4")
    ap.add_argument("--minutes", type=float, help="stop between Reels after this long; the next run carries on")
    a = ap.parse_args()
    brain.OUT.mkdir(parents=True, exist_ok=True)
    lock = brain.OUT / "autopilot.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < 20 * 60:   # refreshed before every Reel
        raise SystemExit("Autopilot is already running")
    lock.write_text(str(os.getpid()), encoding="utf-8")
    try:
        chosen = [x for x in brain.accounts() if x["enabled"] and a.account in (None, x["id"])]
        if not chosen:
            raise SystemExit("No matching enabled account")
        headlines, failed = brain.fetch_headlines()
        news = brain.read_trends(headlines)
        print(f"{len(headlines)} headlines; matches {news[0] or 'none'}; resting {sorted(news[1]) or 'none'}" + (f"; missing {failed}" if failed else ""))
        status, alive = {}, keep_alive(lock, a.minutes)
        for account in chosen:
            print(account["name"], flush=True)
            try:
                made = run_account(account, a.today, a.ahead, news, workers=a.workers, alive=alive)
                status[account["id"]] = {"ok": True, "made_weeks": made}
                print("  stocked" if made else "  already stocked")
            except TimeUp:
                status[account["id"]] = {"ok": True, "unfinished": True}
                print("  time is up; the next run carries on")
            except Exception:                            # noqa: BLE001 - the other account must still run
                status[account["id"]] = {"ok": False, "error": traceback.format_exc(limit=3)}
                print("  FAILED\n" + status[account["id"]]["error"])
        (brain.OUT / "status.json").write_text(json.dumps({"ran_at": dt.datetime.now().isoformat(timespec="seconds"), **status}, indent=1),
                                               encoding="utf-8")
    finally:
        pathlib.Path(lock).unlink(missing_ok=True)
    sys.exit(0 if all(s["ok"] for s in status.values()) else 1)


if __name__ == "__main__":
    main()
