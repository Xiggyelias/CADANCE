"""The Pick One brain: learns from results, amends its own rules, follows trends.

    python prototypes/pick_one/brain.py          what is trending, and what it would do about it

It can change anything in RULES: which games run, the opening line, the pace, the
caption's ask, the posting hour, the obstacle and the kind of trending song. It cannot change anything in LIMITS or add
wording of its own: every line it can publish is written in this folder.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import pathlib
import random
import re
import statistics
import urllib.request
import xml.etree.ElementTree as ET

from flags import NAMES_BY_CODE, SETS

HERE = pathlib.Path(__file__).parent
OUT = pathlib.Path(os.environ.get("CADENCE_STUDIO_DIR") or "output/pick_one")   # on a server: a folder kept between deployments

RULES = {"game": ["ring", "flags", "tiles"], "hook": ["pick", "call", "dare"], "pace": ["short", "medium", "long"],
         "ask": ["comment", "send"], "hour": ["12", "16", "20"],               # hours are UTC
         "twist": ["sweeper", "bombs", "portals"],      # the obstacle that interrupts the round
         "song": ["hits", "rising"]}                    # top of Instagram's trending list, or new to it
HOOKS = {"pick": "PICK ONE", "call": "CALL IT NOW", "dare": "YOU'LL PICK WRONG"}
ASKS = {"comment": "Who did you pick?", "send": "Send this to someone who always picks wrong."}
LINES = {"ring": "Four rings. Five balls. One way out.", "tiles": "Every tile breaks after three touches.",
         "flags": "12 flags go in. One stays in.", "drop": "League day. Your colour is playing for points."}

# Friendly sporting rivalries for the countries account. Pairs with real-world tension are left out.
RIVALS = [("BRA", "ARG"), ("NGA", "GHA"), ("SWE", "DEN"), ("NED", "BEL"), ("ITA", "FRA"), ("RSA", "ZIM"), ("JAM", "TRI"), ("AUT", "SUI"),
          ("ENG", "GER"), ("CIV", "SEN"), ("JPN", "INA"), ("COL", "PER"), ("CAN", "USA"), ("MAR", "CMR"), ("NOR", "SWE"), ("CRC", "PAN")]
CUP = [("africa", "AFRICA ROUND"), ("asia", "ASIA ROUND"), ("europe", "EUROPE ROUND"), ("americas", "AMERICAS ROUND")]
# The look changes every month so a year of posts does not blur together.
LOOKS = [None, ((26, 14, 30), (255, 150, 200)), ((10, 28, 20), (120, 230, 150)), ((30, 20, 10), (255, 184, 90)),
         ((12, 18, 42), (120, 170, 255)), ((32, 12, 16), (255, 128, 110)), ((22, 16, 44), (184, 150, 255))]

LIMITS = dict(
    posts_per_day=1,          # never raised by the brain
    fixed_days={"league": (0, 4, 6), "cup": (0, 1, 2, 3, 6)},   # weekdays followers can rely on
    trend_days=2,             # at most this many themed Reels a week
    min_reach=30,             # fewer people than this is not evidence
    min_age_h=20,             # let a post settle first
    evidence=8,               # posts an option needs before it can be rested
    certainty=.999,           # how sure it must be that an option is worse
    rest_weeks=4,             # rested options come back for another try
    rollback_after=8, rollback_drop=.25)

WEIGHTS = {"sends": .35, "watched": .25, "follows": .20, "saves": .10, "likes": .10}

# Any of these in a headline rules it out, and rests the countries it names.
GRIM = re.compile(r"\b(war|attack\w*|strikes?|airstrikes?|invasion|invade\w*|bomb\w*|missile\w*|killed|kill\w*|dead|deaths?|dies|died|shooting|"
                  r"shot|terror\w*|hostage\w*|massacre|genocide|coup|riots?|protests?|earthquake|flood\w*|hurricane|cyclone|tsunami|"
                  r"wildfires?|crash\w*|disaster|famine|outbreak|epidemic|election\w*|sanction\w*|troops|military|conflict|crisis|"
                  r"murder\w*|assault|abuse|arrest\w*|trial)\b", re.I)
ALIASES = {"united states": "USA", "usa": "USA", "u.s.": "USA", "united kingdom": "GBR", "dr congo": "COD", "côte d'ivoire": "CIV",
           "türkiye": "TUR", **{name.lower(): code for code, name in NAMES_BY_CODE.items() if code != "GBR"}}


# ------------------------------------------------------------------- memory
def fresh_state():
    return {"posts": {}, "resting": [], "log": [], "changes": []}


def state_path(account):
    return OUT / account["id"] / "brain.json"


def accounts():
    return json.loads((HERE / "accounts.json").read_text(encoding="utf-8"))["accounts"]


def load(path):
    path = pathlib.Path(path)
    state = {**fresh_state(), **json.loads(path.read_text(encoding="utf-8"))} if path.exists() else fresh_state()
    # A damaged or edited file must not be able to introduce a rule that was never approved.
    state["resting"] = [r for r in state["resting"] if r["option"] in RULES.get(r["rule"], ())]
    return state


def save(state, path):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(path)


def active(state, rule, week):
    resting = {r["option"] for r in state["resting"] if r["rule"] == rule and r["until"] > week}
    return [o for o in RULES[rule] if o not in resting]


# ----------------------------------------------------------------- learning
def rates(m):
    reach = m["reach"]
    return {"sends": m["sends"] / reach, "watched": m["avg_watch_s"] / m["duration_s"], "follows": m["follows"] / reach,
            "saves": m["saves"] / reach, "likes": m["likes"] / reach}


FLOOR = {"sends": .002, "watched": .05, "follows": .001, "saves": .002, "likes": .01}


def scores(posts):
    """Each post against this account's own typical post: 0 is typical, +1 is twice as good."""
    if not posts:
        return {}
    table = {k: rates(p["metrics"]) for k, p in posts.items()}
    usual = {r: statistics.median(t[r] for t in table.values()) for r in WEIGHTS}
    return {k: sum(w * max(-2, min(2, math.log2((t[r] + FLOOR[r]) / (usual[r] + FLOOR[r])))) for r, w in WEIGHTS.items())
            for k, t in table.items()}


def beliefs(state, rule):
    """Option -> (estimated score, uncertainty, posts). Untested options start at 'typical, very unsure'."""
    done = {k: p for k, p in state["posts"].items() if p.get("metrics")}
    s = scores(done)
    spread = max(.35, statistics.pstdev(s.values())) if len(s) > 2 else .8
    out = {}
    for option in RULES[rule]:
        mine = [s[k] for k, p in done.items() if p["choices"].get(rule) == option]
        out[option] = (sum(mine) / (len(mine) + 1), spread / math.sqrt(len(mine) + 1), len(mine))
    return out


def record(state, results):
    """Add measured results. Returns how many were usable."""
    used = 0
    for r in results:
        post = state["posts"].get(r["id"])
        if post is None or post.get("metrics"):
            continue
        if r["reach"] < LIMITS["min_reach"] or r["age_h"] < LIMITS["min_age_h"]:
            continue                                     # it was barely shown, which says nothing about the video
        post["metrics"] = {k: r[k] for k in ("reach", "sends", "saves", "likes", "follows", "avg_watch_s", "duration_s")}
        used += 1
    return used


def level(posts):
    """Absolute quality of a group of posts, for judging whether a rule change helped."""
    return statistics.mean(sum(w * r[k] / FLOOR[k] for k, w in WEIGHTS.items()) for r in (rates(p["metrics"]) for p in posts))


def amend(state, week):
    """Undo changes that made things worse, then rest options shown to be weak."""
    notes = []
    measured = [p for p in state["posts"].values() if p.get("metrics")]
    for ch in state["changes"]:
        if ch["status"] != "watching":
            continue
        after = [p for p in measured if p["week"] >= ch["week"]]
        before = [p for p in measured if p["week"] < ch["week"]][-12:]
        if len(after) < LIMITS["rollback_after"] or not before:
            continue
        ratio = level(after) / max(level(before), 1e-9)
        if ratio < 1 - LIMITS["rollback_drop"]:
            state["resting"] = [r for r in state["resting"] if (r["rule"], r["option"]) != (ch["rule"], ch["option"])]
            ch["status"] = "undone"
            notes.append(f"Undid resting {ch['rule']} '{ch['option']}': results fell {1 - ratio:.0%} afterwards.")
        else:
            ch["status"] = "kept"
            notes.append(f"Kept resting {ch['rule']} '{ch['option']}': results moved {ratio - 1:+.0%}.")
    if not any(c["status"] == "watching" for c in state["changes"]):     # one change at a time, so its effect can be judged
        weak = []
        for rule in RULES:
            options = active(state, rule, week)
            b = beliefs(state, rule)
            best = max(options, key=lambda o: b[o][0])
            for o in options:
                undone = any(c["status"] == "undone" and (c["rule"], c["option"]) == (rule, o) and week - c["week"] < 8 for c in state["changes"])
                if o == best or len(options) <= 2 and rule == "game" or len(options) < 2 or undone:
                    continue
                if min(b[o][2], b[best][2]) < LIMITS["evidence"]:
                    continue
                z = (b[best][0] - b[o][0]) / math.hypot(b[best][1], b[o][1])
                sure = .5 * (1 + math.erf(z / math.sqrt(2)))
                if sure >= LIMITS["certainty"]:
                    weak.append((sure, rule, o, best, b))
        if weak:
            sure, rule, o, best, b = max(weak, key=lambda w: w[0])
            state["resting"].append({"rule": rule, "option": o, "until": week + LIMITS["rest_weeks"]})
            state["changes"].append({"week": week, "rule": rule, "option": o, "status": "watching"})
            notes.append(f"Resting {rule} '{o}' for {LIMITS['rest_weeks']} weeks: '{best}' does better ({sure:.0%} sure, "
                         f"{b[o][2]} v {b[best][2]} posts).")
    state["log"] += [{"week": week, "note": n} for n in notes]
    return notes


def choose(state, rule, week, rng, skip=None):
    """Mostly pick what works, but keep trying options it is unsure about. `skip` is left out if anything else is available."""
    b = beliefs(state, rule)
    options = active(state, rule, week)
    return max([o for o in options if o != skip] or options, key=lambda o: rng.gauss(b[o][0], b[o][1]))


# ------------------------------------------------------------------- trends
def countries_in(text):
    low = text.lower()
    return {code for name, code in ALIASES.items() if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", low)}


def fetch_headlines():
    """Public, keyless feeds. A feed that fails is skipped; the calendar still works."""
    found, failed = [], []
    for geo in ("US", "GB", "IN", "NG", "ZA", "BR"):
        try:
            req = urllib.request.Request(f"https://trends.google.com/trending/rss?geo={geo}", headers={"User-Agent": "pick-one/0.1"})
            root = ET.fromstring(urllib.request.urlopen(req, timeout=10).read(2_000_000))
            for item in root.iter("item"):
                news = [e.text or "" for e in item.iter() if e.tag.endswith("news_item_title")]
                found.append({"title": item.findtext("title") or "", "context": " ".join(news)})
        except Exception as exc:                         # noqa: BLE001 - any feed fault means "no news from here"
            failed.append(f"trends {geo}: {type(exc).__name__}")
    for back in (1, 2):
        day = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=back)
        try:
            req = urllib.request.Request(f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/all-access/{day:%Y/%m/%d}",
                                         headers={"User-Agent": "pick-one/0.1"})
            data = json.loads(urllib.request.urlopen(req, timeout=10).read(2_000_000))
            found += [{"title": a["article"].replace("_", " "), "context": ""} for a in data["items"][0]["articles"][:150]]
            break
        except Exception as exc:                         # noqa: BLE001
            failed.append(f"wikipedia {day}: {type(exc).__name__}")
    return found, failed


def read_trends(headlines):
    """Turn live headlines into at most a country-v-country theme, plus the countries to leave alone."""
    avoid = set()
    for h in headlines:
        text = f"{h['title']} {h['context']}"
        if GRIM.search(text):
            avoid |= countries_in(text)
    duels = []
    for h in headlines:
        m = re.fullmatch(r"\s*(.+?)\s+(?:vs?\.?|versus)\s+(.+?)\s*", h["title"], re.I)
        if not m or GRIM.search(f"{h['title']} {h['context']}"):
            continue
        a, b = (ALIASES.get(re.sub(r"\s+(national.*|men.*|women.*|football.*|cricket.*|rugby.*)$", "", side.lower()).strip()) for side in m.groups())
        if a and b and a != b and not {a, b} & avoid and (a, b) not in duels and (b, a) not in duels:
            duels.append((a, b))
    return duels, avoid


def themes_for(day, duels, avoid, calendar=None):
    """Themes running on this date, live matches first."""
    out = []
    for a, b in duels:
        names = [NAMES_BY_CODE[c] for c in (a, b)]
        out.append(dict(name=f"{names[0]} v {names[1]}", game="flags", codes=[a, b] * 6, title=f"{a} v {b}", sub="Six flags each. Last one inside wins",
                        line=f"{names[0]} or {names[1]}? Six flags each, last one inside wins."))
    if calendar is None:
        calendar = json.loads((HERE / "trends.json").read_text(encoding="utf-8"))["events"]
    for e in calendar:
        for year in ([None] if "year" not in e["from"] and len(e["from"]) == 10 else [day.year]):
            start, end = (dt.date.fromisoformat(d if year is None else f"{year}-{d}") for d in (e["from"], e["to"]))
            if start <= day <= end:
                out.append({k: v for k, v in e.items() if k not in ("from", "to", "source")})
    return out


def clean_codes(theme, avoid):
    """The flags for a round, without countries that are in grim news."""
    return [c for c in (theme.get("codes") or SETS[theme.get("set", "world")]) if c not in avoid]


# ----------------------------------------------------------------- planning
def look_for(day, account):
    return LOOKS[(day.month - 1 + account.get("look", 0)) % len(LOOKS)]


def cup_day(weekday, avoid):
    """The countries account's fixed days: four continents, then a final between the top three of each."""
    if weekday == 6:
        return dict(title="SUNDAY FINAL", sub="12 qualifiers. One champion", codes="qualified", stem="final",
                    line="The top three from every continent. One champion.")
    region, title = CUP[weekday]
    return dict(title=title, sub="Top 3 reach Sunday's final", codes=clean_codes({"set": region}, avoid), stem=f"{region}_round",
                line=f"{title.title()}. The last three flags inside go to Sunday's final.")


def spare_round(rng, avoid, recent):
    """An unthemed country round: a rivalry, or twelve flags from anywhere."""
    pairs = [p for p in RIVALS if not set(p) & set(avoid) and p not in recent]
    if pairs and rng.random() < .5:
        a, b = rng.choice(pairs)
        return dict(codes=[a, b] * 6, title=f"{a} v {b}", sub="Six flags each. Last one inside wins", stem="rivals", pair=(a, b),
                    line=f"{NAMES_BY_CODE[a]} or {NAMES_BY_CODE[b]}? Six flags each, last one inside wins.")
    return dict(codes=rng.sample([c for c in sorted(NAMES_BY_CODE) if c not in avoid], 12), stem="country_knockout")


def plan_week(state, week, start, duels=(), avoid=(), calendar=None, account=None):
    account = account or {"id": "pick_one", "format": "league"}
    cup = account["format"] == "cup"
    rng = random.Random(f"{account['id']}-{week}-{len([p for p in state['posts'].values() if p.get('metrics')])}")
    days, themed, last, used = [], 0, None, set()
    recent = {tuple(x) for x in state.get("pairs", [])[-10:]}
    before = [p["choices"]["twist"] for p in state["posts"].values() if p["week"] == week - 1 and "twist" in p["choices"]]
    obstacle = before[-1] if before else None
    for n in range(7):
        day = start + dt.timedelta(days=n)
        fixed = day.weekday() in LIMITS["fixed_days"][account["format"]]
        choices = {r: choose(state, r, week, rng, obstacle if r == "twist" else None) for r in RULES}
        if cup:
            choices["game"] = "flags"
        theme = extra = None
        if fixed:
            choices.pop("hook")                          # fixed days have their own opening
            if cup:
                extra = cup_day(day.weekday(), avoid)
            else:
                choices["game"] = "drop"
                choices.pop("pace")
                choices.pop("twist")                     # league courses have their own mix
        else:
            # A live match goes stale within days, so only the first flexible days may use one.
            for t in themes_for(day, duels if n < (5 if cup else 3) else (), avoid, calendar):
                # Accounts take turns with flag themes, so two never post the same themed round on one day.
                if t.get("game") == "flags" and (day.toordinal() + account.get("seed", 0)) % 2:
                    continue
                if themed < LIMITS["trend_days"] and t["name"] not in used:
                    theme, themed = t, themed + 1
                    used.add(t["name"])
                    choices["game"] = "flags" if cup else t.get("game") or choices["game"]
                    if not cup and "game" not in t and choices["game"] == "flags":     # the countries account has this theme's flags
                        choices["game"] = choose(state, "game", week, rng, "flags")
                    break
            if theme is None and not cup and choices["game"] == last:     # do not run the same game twice in a row
                others = [g for g in active(state, "game", week) if g != last]
                choices["game"] = rng.choice(others) if others else last
            if theme is None and choices["game"] == "flags":
                extra = spare_round(rng, avoid, recent)
                if "pair" in extra:
                    recent.add(extra["pair"])
                    state.setdefault("pairs", []).append(extra["pair"])
        game = choices["game"]
        last = last if fixed else game
        obstacle = choices.get("twist", obstacle)        # never the same obstacle twice in a row, however well it does
        special = theme or extra or {}
        entry = dict(id=f"{account['id']}-w{week:03d}d{n + 1}", date=day.isoformat(), day=day.strftime("%A"), hour=choices["hour"], game=game,
                     choices=choices, theme=theme and theme["name"], pace=choices.get("pace", "medium"), twist=choices.get("twist"))
        look = look_for(day, account)
        if look:
            entry["bg"], entry["accent"] = look
        if game != "drop":
            entry["title"] = "PICK A COUNTRY" if game == "flags" and choices.get("hook") == "pick" else HOOKS[choices.get("hook", "pick")]
            entry.update({k: special[k] for k in ("title", "sub", "bg", "accent", "stem") if k in special})
        if game == "flags":
            entry["codes"] = "qualified" if special.get("codes") == "qualified" else clean_codes(special, avoid)
        entry["caption"] = f"{special.get('line') or LINES[game]}\n\n{ASKS[choices['ask']]}"
        days.append(entry)
    return days


def remember(state, week, days):
    for d in days:
        state["posts"].setdefault(d["id"], {"week": week, "choices": d["choices"], "theme": d["theme"]})


def main():
    """Show what is trending and what the brain would do with it. autopilot.py does the planning and learning."""
    headlines, failed = fetch_headlines()
    duels, avoid = read_trends(headlines)
    print(f"{len(headlines)} headlines read" + (f"; unavailable: {', '.join(failed)}" if failed else ""))
    print("Country matches it could use:", [f"{x} v {y}" for x, y in duels] or "none")
    print("Countries left out because of grim news:", sorted(avoid) or "none")
    print("Calendar themes today:", [t["name"] for t in themes_for(dt.date.today(), (), avoid)] or "none")


if __name__ == "__main__":
    main()
