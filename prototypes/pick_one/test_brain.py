"""Checks the brain against a made-up audience whose tastes it is never told.

    python prototypes/pick_one/test_brain.py
"""
import datetime as dt
import json
import pathlib
import random
import tempfile

import brain
from brain import LIMITS, RULES

MONDAY = dt.date(2027, 8, 2)               # a stretch with no calendar events


def audience(rng, choices, taste, reach=None):
    """Noisy metrics. `taste` maps (rule, option) to a multiplier on every rate."""
    lift = rng.lognormvariate(0, .35)
    for key, mult in taste.items():
        if choices.get(key[0]) == key[1]:
            lift *= mult
    reach = reach or int(rng.lognormvariate(6.5, .8)) + 40
    n = lambda rate: sum(rng.random() < min(.9, rate * lift) for _ in range(min(reach, 4000)))   # noqa: E731
    return dict(reach=min(reach, 4000), sends=n(.012), saves=n(.008), likes=n(.05), follows=n(.004),
                avg_watch_s=min(15, 8 * lift ** .4), duration_s=15, age_h=48)


def run(taste, weeks, seed, reach=None):
    rng, state = random.Random(seed), brain.fresh_state()
    for w in range(1, weeks + 1):
        days = brain.plan_week(state, w, MONDAY + dt.timedelta(days=7 * (w - 1)), calendar=[])
        brain.remember(state, w, days)
        brain.record(state, [dict(id=d["id"], **audience(rng, d["choices"], taste(w) if callable(taste) else taste, reach)) for d in days])
        brain.amend(state, w + 1)
    return state


def share(state, rule, option, first):
    picks = [p["choices"][rule] for p in state["posts"].values() if p["week"] >= first and rule in p["choices"] and p["choices"][rule] != "drop"]
    return sum(x == option for x in picks) / len(picks)


def rested(state):
    return [(c["rule"], c["option"]) for c in state["changes"]]


def main():
    seeds = range(12)
    strong = {("hook", "dare"): 1.9, ("hook", "pick"): .8, ("ask", "send"): 1.5}
    learned = [run(strong, 20, s) for s in seeds]
    dare = sum(share(s, "hook", "dare", 13) for s in learned) / len(learned)
    send = sum(share(s, "ask", "send", 13) for s in learned) / len(learned)
    print(f"learns taste: best hook used {dare:.0%} (33% is chance), best ask {send:.0%} (50% is chance)")
    assert dare > .6 and send > .65

    flat = [run({}, 20, 100 + s) for s in seeds]
    false = sum(len(s["changes"]) for s in flat) / len(flat)
    real = sum(len(s["changes"]) for s in learned) / len(learned)
    wrong = sum(("hook", "dare") in rested(s) or ("ask", "send") in rested(s) for s in learned)
    print(f"rule changes in 20 weeks: {real:.1f} with real tastes, {false:.1f} when nothing matters; rested the best option in {wrong}/12 runs")
    assert wrong <= 1 and false < 1

    unseen = run(strong, 6, 1, reach=12)
    assert not any(p.get("metrics") for p in unseen["posts"].values()) and not unseen["changes"]
    print("ignores posts that were barely shown: ok")

    state = learned[0]
    for w in range(30, 60):
        days = brain.plan_week(state, w, MONDAY + dt.timedelta(days=7 * w))
        assert len(days) == 7 and all((d["game"] == "drop") == (dt.date.fromisoformat(d["date"]).weekday() in LIMITS["fixed_days"]["league"]) for d in days)
        assert sum(bool(d["theme"]) for d in days) <= LIMITS["trend_days"]
        assert all(d["choices"][r] in RULES[r] for d in days for r in d["choices"] if d["choices"][r] != "drop")
    print("fixed limits held for 30 planned weeks: ok")

    # Rest a good option by hand, let results fall, and the change must be undone.
    rng, state = random.Random(5), brain.fresh_state()
    for w in range(1, 9):
        if w == 5:
            state["resting"].append({"rule": "hook", "option": "dare", "until": 9})
            state["changes"].append({"week": 5, "rule": "hook", "option": "dare", "status": "watching"})
        days = brain.plan_week(state, w, MONDAY, calendar=[])
        brain.remember(state, w, days)
        brain.record(state, [dict(id=d["id"], **audience(rng, d["choices"], {("ask", x): (1.6 if w < 5 else .6) for x in RULES["ask"]})) for d in days])
        if w >= 5:
            brain.amend(state, w + 1)
    assert state["changes"][0]["status"] == "undone" and "dare" in brain.active(state, "hook", 8)
    print("undoes a change that hurt: ok")

    news = [dict(title="brazil vs argentina", context="Preview and team news"), dict(title="France vs Germany", context="Troops and sanctions"),
            dict(title="Crystal Palace vs Bournemouth", context=""), dict(title="2026 United States attack on Cuba", context=""),
            dict(title="usa vs japan", context="friendly"), dict(title="Nigeria national football team vs Ghana", context="")]
    duels, avoid = brain.read_trends(news)
    assert ("BRA", "ARG") in duels and ("NGA", "GHA") in duels and len(duels) == 2 and {"USA", "FRA", "GER"} <= avoid
    days = brain.plan_week(brain.fresh_state(), 3, dt.date(2027, 6, 21), duels, avoid)
    codes = {c for d in days for c in d.get("codes", ())}
    assert not codes & avoid and any(d["theme"] == "Brazil v Argentina" for d in days)
    print("uses sport, refuses conflict news: ok")

    names = lambda day: [t["name"] for t in brain.themes_for(day, (), set())]                        # noqa: E731
    assert names(dt.date(2027, 6, 18)) == [] and "Africa's football summer" in names(dt.date(2027, 6, 19))
    assert "Africa's football summer" not in names(dt.date(2027, 7, 18)) and names(dt.date(2028, 7, 1)) == []
    assert names(dt.date(2028, 12, 24)) == ["Christmas"]
    print("themes start and stop on time: ok")

    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "brain.json"
        path.write_text(json.dumps({"resting": [{"rule": "posts_per_day", "option": "9", "until": 99}]}), encoding="utf-8")
        assert brain.load(path)["resting"] == []
    print("refuses unapproved rules from an edited file: ok")


if __name__ == "__main__":
    main()
