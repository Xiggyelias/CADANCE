"""Plans a whole year for both accounts and checks the autopilot's habits. Renders nothing.

    python prototypes/pick_one/test_year.py            everything
    python prototypes/pick_one/test_year.py plans      only the plans and habits; "races" for only the race search
"""
import collections
import datetime as dt
import json
import pathlib
import random
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor

import autopilot
import brain
import engine
from make_week import attempt
from test_brain import audience

START = dt.date(2027, 1, 4)


def year(account):
    rng, state, days = random.Random(account["seed"]), brain.fresh_state(), []
    for w in range(1, 53):
        brain.amend(state, w)
        week = brain.plan_week(state, w, START + dt.timedelta(days=7 * (w - 1)), account=account)
        brain.remember(state, w, week)
        brain.record(state, [dict(id=d["id"], **audience(rng, d["choices"], {("hook", "dare"): 1.5})) for d in week])
        days += week
    return state, days


def main(part="all"):
    accounts = brain.accounts()
    years = {a["id"]: year(a) for a in accounts}
    if part != "races":
        habits(accounts, years)
    if part != "plans":
        races(accounts, {k: days for k, (_, days) in years.items()})


def races(accounts, plans):
    # Spread across the year: does every kind of round still turn up watchable races?
    jobs = [((a["id"], w, d["game"]), {**d, "codes": brain.SETS["world"]}, a["seed"] * 1_000_000_000 + w * 1_000_000 + n * 100_000 + t)
            for a in accounts for w in (9, 30, 52) for n, d in enumerate(plans[a["id"]][(w - 1) * 7:w * 7]) if n in (0, 1, 3) for t in range(24)]
    with ProcessPoolExecutor(engine.safe_workers(8)) as pool:
        got = collections.Counter(r[0] for r in pool.map(attempt, jobs, chunksize=6) if r)
    want = {j[0] for j in jobs}
    assert set(got) == want
    print(f"races found in every sampled week; fewest was {min(got.values())} from 24 tries: ok")


def habits(accounts, years):
    plans = {k: days for k, (_, days) in years.items()}
    for a in accounts:
        state, days = years[a["id"]]
        assert len(days) == 364 and len({d["id"] for d in days}) == 364 and len({d["date"] for d in days}) == 364
        themes = collections.Counter(d["theme"] for d in days if d["theme"])
        per_week = collections.Counter((dt.date.fromisoformat(d["date"]) - START).days // 7 for d in days if d["theme"])
        assert max(per_week.values()) <= brain.LIMITS["trend_days"]
        flags = [d for d in days if d["game"] == "flags" and d["codes"] != "qualified"]
        assert all(len(d["codes"]) == 12 for d in flags)
        twists = [d["twist"] for d in days if d["twist"]]
        assert set(twists) == set(brain.RULES["twist"]) and all(x != y for x, y in zip(twists, twists[1:])), "the same obstacle twice in a row"
        assert {d["choices"]["song"] for d in days} == set(brain.RULES["song"])
        print(f"{a['id']}: obstacles {dict(collections.Counter(twists))}, songs {dict(collections.Counter(d['choices']['song'] for d in days))}")
        looks = len({str(d.get("bg")) for d in days})
        games = collections.Counter(d["game"] for d in days)
        openings = len({d.get("title") for d in days})
        print(f"{a['id']}: 364 Reels, games {dict(games)}, {openings} openings, {looks} looks, {len(state['changes'])} rule changes\n   themes {dict(themes)}")
        longest = run = 1
        for x, y in zip(days, days[1:]):
            # League days differ by round (round 1, round 2, final), which is decided when they are made.
            run = run + 1 if x["game"] != "drop" and (x["game"], x.get("title"), x.get("codes")) == (y["game"], y.get("title"), y.get("codes")) else 1
            longest = max(longest, run)
        assert longest == 1, "the same Reel twice in a row"
    one, two = plans.values()
    assert not any(x["game"] == y["game"] and x.get("codes") == y.get("codes") and x.get("title") == y.get("title") for x, y in zip(one, two))
    print("the two accounts never plan the same Reel for the same day: ok")

    calls = []

    def fake(slots, base, out, **kw):
        if "flag_fight" in str(out) and not calls.count("mended"):
            raise RuntimeError("disk full")
        out.mkdir(parents=True, exist_ok=True)
        calls.append((base, str(out), json.dumps(slots)))
        (out / "queue.json").write_text("[]", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        brain.OUT = pathlib.Path(tmp)
        news = ([], set())
        assert autopilot.run_account(accounts[0], START, 1, news, make=fake) == [1, 2]
        assert autopilot.run_account(accounts[0], START, 1, news, make=fake) == []
        assert autopilot.run_account(accounts[0], START + dt.timedelta(days=9), 1, news, make=fake) == [3]
        try:
            autopilot.run_account(accounts[1], START, 0, news, make=fake)
            raise AssertionError("the fault was hidden")
        except RuntimeError:
            pass
        plan = (brain.OUT / "flag_fight" / "plan_001.json").read_text(encoding="utf-8")
        calls.append("mended")
        assert autopilot.run_account(accounts[1], START, 0, news, make=fake) == [1]
        assert json.loads(calls[-1][2]) == json.loads(plan)
        bases = [c[0] for c in calls if c != "mended"]
        assert len(set(bases)) == len(bases)
        assert autopilot.weeks_due(accounts[0], dt.date(2026, 12, 31), 1)[0] == (1, START)
        cg = pathlib.Path(tmp) / "cgroup"
        cg.mkdir()
        assert engine.container_mb(cg) is None
        cg.joinpath("memory.stat").write_text("anon 1\ninactive_file 104857600\n")
        cg.joinpath("memory.current").write_text(str(500 * 1048576))
        cg.joinpath("memory.max").write_text(str(768 * 1048576))
        assert engine.container_mb(cg) == 368
        cg.joinpath("memory.max").write_text("max")
        assert engine.container_mb(cg) is None
        lock = pathlib.Path(tmp) / "lock"
        autopilot.keep_alive(lock, None)()
        autopilot.keep_alive(lock, 5)()
        try:
            autopilot.keep_alive(lock, 0)()
            raise AssertionError("ran past its time")
        except autopilot.TimeUp:
            pass
    print("a container's own memory limit is respected: ok")
    print("skips finished weeks, resumes a failed one from its saved plan, keeps accounts apart: ok")


if __name__ == "__main__":
    main(*sys.argv[1:2])
