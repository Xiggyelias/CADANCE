#!/usr/bin/env python3
"""Repoint a funnel link whose destination has died, everywhere it is written.

The Gumroad bundle behind the ACCESS keyword started returning 404. Anyone who
commented the word got a DM promising "Lifetime Access ($14.99)" and a link to
a page that does not exist -- and because `in_bio` was set, it was in the bio
rotation too.

Fixing `links.target_url` alone is not enough. A dead destination leaves three
separate traces, each written once at setup and never revisited:

  links.target_url      the redirect the tracker actually serves
  accounts.brand_json   the product list the caption writer reads to name an offer
  dm_rules.reply_text   the frozen message body, with the old price baked into it

The reply text is the one that matters most. It is prose written at the time the
rule was created, so repointing the URL under it silently turns the DM into a
promise the storefront cannot keep, which is worse than the 404 it replaced: the
reader gets as far as their wallet before finding out.

Dry run by default. Nothing is written without --apply.

    python scripts/fix_access_link.py                  # show what would change
    python scripts/fix_access_link.py --apply          # make the change

Idempotent: running it twice is a no-op, and it reports that rather than
pretending to have done something.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import shutil
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from cadence.config import settings            # noqa: E402
from cadence.db import ex, jdump, jload, q, q1, rows_to_dicts  # noqa: E402

DEAD = "bobbyverse156.gumroad.com"
NEW_URL = "https://selar.com/m/balancebodyblueprint"
NEW_LABEL = "The complete Balance Body Blueprint library"

NEW_REPLY_BODY = (
    "Here's the full Balance Body Blueprint library \U0001f447\n"
    "{url}\n\n"
    "Five guides, each one complete on its own:\n"
    "• Metabolism & Energy Balance Masterclass — 40 pages, 27 cited sources\n"
    "• 30-Day Natural Fat Loss & Home Workout Blueprint\n"
    "• Busy Professional's Clean Eating & Meal Prep Playbook\n"
    "• Daily Energy Architecture: Sleep & Habit Mastery\n"
    "• The Clear Skin Reset — sensitive & acne routine\n\n"
    "One-time purchase, instant download — no subscriptions. "
    "Tell me what you're working on and I'll point you to the right one."
)


def _tracker_url(reply_text: str) -> str:
    """The tracker link already inside a reply, so click history is not reset."""
    for line in reply_text.splitlines():
        line = line.strip()
        if line.startswith("http"):
            return line
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true",
                    help="write the changes (default is a dry run)")
    args = ap.parse_args()

    db = settings().db_file
    print(f"database: {db}")
    if not pathlib.Path(db).exists():
        print("  no database at that path", file=sys.stderr)
        return 2

    dead_links = rows_to_dicts(
        q("SELECT id, slug, label, target_url FROM links WHERE target_url LIKE ?",
          (f"%{DEAD}%",))
    )
    dead_rules = rows_to_dicts(
        q("SELECT id, keyword, link_id, reply_text FROM dm_rules WHERE reply_text LIKE ?",
          (f"%{DEAD}%",))
    )
    acct_rows = rows_to_dicts(
        q("SELECT id, brand_json FROM accounts WHERE brand_json LIKE ?", (f"%{DEAD}%",))
    )
    stale_rules: list[dict] = []
    for link in dead_links:
        stale_rules += rows_to_dicts(
            q("SELECT id, keyword, link_id, reply_text FROM dm_rules WHERE link_id=?",
              (int(link["id"]),))
        )
    seen: set[int] = set()
    rules = [r for r in dead_rules + stale_rules
             if not (int(r["id"]) in seen or seen.add(int(r["id"])))]

    if not dead_links and not rules and not acct_rows:
        print("\nnothing to do: no reference to the dead destination remains.")
        return 0

    print(f"\nfound {len(dead_links)} link(s), {len(rules)} DM rule(s), "
          f"{len(acct_rows)} account product list(s)\n")
    for link in dead_links:
        print(f"  link {link['id']} ({link['slug']})")
        print(f"    label  {link['label']!r} -> {NEW_LABEL!r}")
        print(f"    url    {link['target_url']} -> {NEW_URL}")
    for rule in rules:
        url = _tracker_url(str(rule["reply_text"] or "")) or f"{settings().public_url}/l/"
        first = str(rule["reply_text"] or "").splitlines()[:1]
        print(f"  DM rule {rule['id']} ({rule['keyword']})")
        print(f"    was    {(first[0] if first else '')!r}")
        print(f"    now    {NEW_REPLY_BODY.format(url=url).splitlines()[0]!r}")

    if not args.apply:
        print("\ndry run. re-run with --apply to write it.")
        return 0

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = pathlib.Path(str(db) + f".before-access-fix-{stamp}")
    shutil.copy2(db, backup)
    print(f"\nbackup: {backup}")

    for link in dead_links:
        ex("UPDATE links SET target_url=?, label=? WHERE id=?",
           (NEW_URL, NEW_LABEL, int(link["id"])))
    for rule in rules:
        url = _tracker_url(str(rule["reply_text"] or ""))
        if not url:
            slug = q1("SELECT slug FROM links WHERE id=?", (int(rule["link_id"]),))
            if not slug:
                continue
            url = f"{settings().public_url.rstrip('/')}/l/{slug['slug']}"
        ex("UPDATE dm_rules SET reply_text=? WHERE id=?",
           (NEW_REPLY_BODY.format(url=url), int(rule["id"])))
    for row in acct_rows:
        brand = jload(row["brand_json"], {})
        for product in brand.get("products", []) or []:
            if DEAD in str(product.get("url") or ""):
                product["url"] = NEW_URL
                product["label"] = NEW_LABEL
        ex("UPDATE accounts SET brand_json=? WHERE id=?",
           (jdump(brand), int(row["id"])))

    remaining = sum(
        int(q1(f"SELECT COUNT(*) n FROM {t} WHERE {c} LIKE ?", (f"%{DEAD}%",))["n"])
        for t, c in (("links", "target_url"), ("dm_rules", "reply_text"),
                     ("accounts", "brand_json"))
    )
    print(f"\ndone. remaining references to the dead destination: {remaining}")

    try:
        from cadence import mongo_sync
        mongo_sync.push_async("fix_access_link")
        print("queued a Mongo sync so the mirror matches.")
    except Exception as exc:                      # pragma: no cover - optional mirror
        print(f"(no Mongo sync: {exc})")
    return 0 if remaining == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
