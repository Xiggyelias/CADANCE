"""Hashtag selection.

Two things most tools get wrong, both corrected here:

1. **Volume.** The 30-hashtag block is dead. Instagram's own creator guidance
   now points at 3-5 relevant tags, and stuffing reads as spam to both the
   ranker and the reader. Default is 5.

2. **Size mix.** A post tagged only #skincare competes with ten million others
   and ranks nowhere. The useful shape is a ladder: one or two broad tags for
   topical classification, two or three mid-size where you can actually place,
   and one niche tag where you can hold a top slot. That's what `select`
   builds.

Tags are grouped by estimated size so the ladder is deliberate rather than
alphabetical. Counts are rough buckets, not live figures — the Graph API's
hashtag search is capped at 30 unique tags per 7 days per account, far too
little to maintain live numbers, so `refresh_sizes` is opt-in and cached.
"""
from __future__ import annotations

import random
from typing import Any

from ..db import jload, q1

# size buckets: "broad" (>2M posts), "mid" (100k-2M), "niche" (<100k)
BANK: dict[str, dict[str, list[str]]] = {
    "skincare": {
        "broad": ["skincare", "skincaretips", "skinhealth"],
        "mid": ["skinbarrier", "skincareroutine", "gentleskincare",
                "moisturizer", "acneprone", "sensitiveskin", "skincarescience"],
        "niche": ["skinbarrierrepair", "fragrancefreeskincare", "simpleskincare",
                  "nighttimeskincare", "dryskinrelief", "skincareforbeginners",
                  "lessismoreskincare"],
    },
    "weight_loss": {
        "broad": ["weightloss", "healthyliving", "fatloss"],
        "mid": ["weightlosstips", "sustainableweightloss", "caloriedeficit",
                "weightlossjourney", "healthyhabits", "portioncontrol"],
        "niche": ["weightlosswithoutdieting", "slowweightloss", "nonrestrictive",
                  "habitbasedweightloss", "realisticweightloss", "weightlossover40"],
    },
    "nutrition": {
        "broad": ["nutrition", "healthyfood", "healthyeating"],
        "mid": ["highprotein", "mealprep", "balancedmeals", "fiberrich",
                "bloodsugarbalance", "healthybreakfast", "easyrecipes"],
        "niche": ["proteinperserving", "bloodsugarfriendly", "lazymealprep",
                  "nutritionbasics", "fiberfirst", "satietyfoods"],
    },
    "fitness": {
        "broad": ["fitness", "workout", "fitnesstips"],
        "mid": ["strengthtraining", "mobilitywork", "warmup", "homeworkout",
                "beginnerfitness", "recoveryday"],
        "niche": ["dynamicwarmup", "warmuproutine", "fitnessforbeginners",
                  "trainsmarter", "injuryprevention", "movebetterdaily"],
    },
    "energy": {
        "broad": ["energy", "sleep", "wellness"],
        "mid": ["sleephygiene", "fatiguerelief", "circadianrhythm",
                "morningroutine", "burnoutrecovery", "restday"],
        "niche": ["lowenergyfix", "afternoonslump", "energyhabits",
                  "unexplainedfatigue", "sleeproutinetips"],
    },
    "wellbeing": {
        "broad": ["wellbeing", "wellness", "selfcare"],
        "mid": ["healthyhabits", "habitstacking", "stressrelief",
                "mindfulliving", "smallhabits"],
        "niche": ["onepercentbetter", "sustainablehabits", "gentlewellness",
                  "habitsthatstick"],
    },
    "general": {
        "broad": ["health", "wellness", "healthylifestyle"],
        "mid": ["healthtips", "healthyhabits", "evidencebased", "wellnesstips"],
        "niche": ["evidenceinformed", "healthliteracy", "smallchangesbigresults"],
    },
}

# Tags that attract bot engagement and drag your audience quality down.
# Engagement from these accounts never converts and pollutes your reach pool.
BLOCKLIST = {
    "followforfollow", "f4f", "l4l", "like4like", "followback", "instagood",
    "photooftheday", "explorepage", "viral", "fyp", "followme", "spam",
    "likeforlike", "tagsforlikes", "follow4follow",
}

DEFAULT_COUNT = 5


def _bank_for(topic: str) -> dict[str, list[str]]:
    return BANK.get(topic, BANK["general"])


def select(
    topic: str,
    *,
    count: int = DEFAULT_COUNT,
    brand_tags: list[str] | None = None,
    avoid: set[str] | None = None,
    seed: int | None = None,
) -> list[str]:
    """Build a size-laddered hashtag set.

    `avoid` lets the planner stop two consecutive posts carrying an identical
    tag block, which is a pattern Instagram's spam heuristics do notice.
    """
    rng = random.Random(seed)
    bank = _bank_for(topic)
    avoid = {a.lower().lstrip("#") for a in (avoid or set())}

    def pick(bucket: str, n: int) -> list[str]:
        pool = [t for t in bank.get(bucket, []) if t not in avoid and t not in BLOCKLIST]
        rng.shuffle(pool)
        return pool[:n]

    # Ladder shape scales with the requested count.
    if count <= 3:
        plan = [("niche", 1), ("mid", 1), ("broad", 1)]
    elif count <= 5:
        plan = [("niche", 2), ("mid", 2), ("broad", 1)]
    else:
        plan = [("niche", 3), ("mid", count - 5), ("broad", 2)]

    out: list[str] = []
    for bucket, n in plan:
        out.extend(pick(bucket, n))

    # Backfill from the wider bank if a bucket came up short.
    if len(out) < count:
        rest = [t for b in bank.values() for t in b
                if t not in out and t not in avoid and t not in BLOCKLIST]
        rng.shuffle(rest)
        out.extend(rest[: count - len(out)])

    for bt in (brand_tags or []):
        clean = bt.lower().lstrip("#")
        if clean and clean not in out and clean not in BLOCKLIST:
            out.append(clean)

    return [f"#{t}" for t in out[: count + len(brand_tags or [])]]


def recent_tags(account_id: int, limit: int = 3) -> set[str]:
    """Tags used on the last few posts, so we can rotate away from them."""
    from ..db import q

    rows = q(
        """SELECT hashtags_json FROM posts
            WHERE account_id=? AND status IN ('published','approved','ready')
            ORDER BY id DESC LIMIT ?""",
        (account_id, limit),
    )
    out: set[str] = set()
    for r in rows:
        for tag in jload(r["hashtags_json"], []):
            out.add(str(tag).lower().lstrip("#"))
    return out


def sanitize(tags: list[str]) -> list[str]:
    """Strip anything in the blocklist and de-duplicate, preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for t in tags:
        clean = str(t).strip().lower().lstrip("#")
        if not clean or clean in BLOCKLIST or clean in seen:
            continue
        if not clean.replace("_", "").isalnum():
            continue
        seen.add(clean)
        out.append(f"#{clean}")
    return out


def topics_available() -> list[str]:
    return list(BANK.keys())
