"""Comment-to-DM funnel.

The mechanic: a post's final slide says *comment "RESET" and I'll send it to
you*. Someone comments. Cadence sees the comment, DMs them the link, and
replies publicly under the comment so everyone else scrolling sees the offer
working.

Why this is the best converting thing in the system:

  * The person **asked**. That is a genuine opt-in, so the DM is welcome
    rather than spam, and it converts at rates cold outreach never approaches.
  * Comments are a heavily weighted engagement signal, so the CTA that drives
    sales also drives reach. Almost nothing else on Instagram does both.
  * It is fully sanctioned. Meta's Private Replies feature exists exactly for
    this: one DM per comment, inside a 7-day window. No ToS risk, no ban risk,
    no private API.

Guards, because this is the part that touches real people:
  * one DM per comment, ever — enforced by a unique index on comment_id
  * a per-rule daily cap
  * keyword matching is word-boundary based, so "resetting my routine" does
    not trigger the RESET rule
  * nothing is sent in DRY_RUN
"""
from __future__ import annotations

import random
import re
from typing import Any

from .. import flags
from ..db import ex, log_event, now, q, q1
from ..funnel import links as flinks
from ..instagram import for_account
from ..instagram.ratelimit import check, human_delay, note_failure, record

PUBLIC_REPLY_VARIANTS = (
    "Just sent it to your DMs ✅",
    "Sent it straight to your inbox!",
    "Dropped it in your DMs — check requests if you don't see it ✅",
    "Just sent the link over to your DMs.",
    "Check your inbox — sent it right over ✅",
    "On its way to your DMs now!",
)
DEFAULT_PUBLIC_REPLY = PUBLIC_REPLY_VARIANTS[0]


def _pick_public_reply(configured: str) -> str:
    """Rotate varied natural comment replies so public threads never look bot-identical."""
    text = (configured or "").strip()
    if not text or text == DEFAULT_PUBLIC_REPLY:
        return random.choice(PUBLIC_REPLY_VARIANTS)
    return text


def create_rule(
    account_id: int,
    keyword: str,
    *,
    reply_text: str,
    link_id: int | None = None,
    public_reply: str = DEFAULT_PUBLIC_REPLY,
    cap_per_day: int = 150,
) -> int:
    keyword = keyword.strip().upper()[:24]
    existing = q1(
        "SELECT id FROM dm_rules WHERE account_id=? AND keyword=?", (account_id, keyword)
    )
    if existing:
        ex(
            """UPDATE dm_rules SET reply_text=?, link_id=?, public_reply=?,
                   cap_per_day=?, active=1 WHERE id=?""",
            (reply_text, link_id, public_reply, cap_per_day, existing["id"]),
        )
        return int(existing["id"])
    return ex(
        """INSERT INTO dm_rules(account_id,keyword,reply_text,public_reply,
               link_id,active,cap_per_day,created_at)
           VALUES(?,?,?,?,?,1,?,?)""",
        (account_id, keyword, reply_text, public_reply, link_id, cap_per_day, now()),
    )


TOPIC_KEYWORD = {
    "skincare": "RESET", "energy": "ENERGY", "weight_loss": "BLUEPRINT",
    "nutrition": "MEALS", "fitness": "WORKOUT", "wellbeing": "ROUTINE",
}

_KEYWORD_STOPWORDS = {
    "the", "a", "an", "and", "for", "your", "with", "guide", "plan", "ebook",
    "pdf", "book", "course", "daily", "simple", "complete", "ultimate",
    "routine", "sensitive", "natural", "clean", "busy", "mastery", "balance",
    "eating", "home",
}


def keyword_from_label(label: str) -> str:
    """Derive a trigger word from a product name.

    Prefers a distinctive word the reader will actually remember and type:
    "The Clear Skin Reset" -> RESET, "Daily Energy Architecture" -> ENERGY,
    "The 30-Day Natural Fat Loss & Home Workout Blueprint" -> BLUEPRINT,
    "The Busy Professional's Clean Eating & Meal Prep Playbook" -> PLAYBOOK,
    "The Metabolism & Energy Balance Masterclass" -> METABOLISM.
    """
    low = (label or "").lower()
    for special in ("reset", "metabolism", "energy", "blueprint", "playbook"):
        if special in low:
            return special.upper()
    words = [w.strip(".,:;-—()'") for w in (label or "").split()]
    candidates = [
        w for w in words
        if 4 <= len(w) <= 10 and w.lower() not in _KEYWORD_STOPWORDS and w.isalpha()
    ]
    if not candidates:
        return ""
    # The last distinctive word is usually the noun that names the thing.
    return candidates[-1].upper()


def _build_pitch_reply(
    label: str, price_s: str, url: str, topics: list[str], *, description: str = ""
) -> str:
    """Draft an honest, value-led guide pitch delivered via Instagram Private Replies."""
    low = (label or "").lower()
    tset = set(topics)
    if description and len(description.strip()) > 30:
        clean_desc = " ".join(description.strip().split())[:220]
        bullets = f"Inside you get:\n• {clean_desc}\n• Educational, step-by-step routines built for real schedules"
    elif "clean eating" in low or "playbook" in low or "nutrition" in tset:
        bullets = (
            "Inside you get:\n"
            "• Hidden pantry sugar aliases & label swaps simplified\n"
            "• Savory everyday meal prep combinations that steady afternoon focus\n"
            "• Flexible weekday kitchen checklists"
        )
    elif "skin" in low or "reset" in low or "skincare" in tset:
        bullets = (
            "Inside you get:\n"
            "• Calm barrier-first skincare checklists\n"
            "• Common ingredient pairings to simplify AM/PM routines\n"
            "• Practical daily skin habit guides"
        )
    elif "sleep" in low or "energy" in low or "energy" in tset:
        bullets = (
            "Inside you get:\n"
            "• Morning light, caffeine & rest timing frameworks\n"
            "• Afternoon slump prevention swaps\n"
            "• Calmer evening wind-down routines"
        )
    elif "metabolism" in low or "fat loss" in low or "workout" in low or tset & {"weight_loss", "fitness"}:
        bullets = (
            "Inside you get:\n"
            "• Repeatable home strength & walking foundations\n"
            "• Hunger-steady everyday meal structures\n"
            "• Practical habit progression guides"
        )
    else:
        bullets = (
            "Inside you get:\n"
            "• Practical, source-led daily swaps without extremes\n"
            "• Clear step-by-step checklists built for busy weekdays"
        )

    return (
        f"Here is your copy of {label}{price_s} as promised 👇\n"
        f"{url}\n\n"
        f"{bullets}\n\n"
        "This is a general educational guide (not personal medical advice). "
        "Check the linked page for full contents, current price, and details."
    )


def ensure_rules_for_brand(account_id: int, brand) -> int:
    """Create a rule per product so every keyword CTA has something behind it.

    Keywords must be unique per account — two products sharing one trigger
    means whichever rule matches first answers both, and half your buyers get
    the wrong link.
    """
    created = 0
    bio = {l["product"]: l for l in flinks.bio_links(account_id)}
    taken = {
        r["keyword"] for r in q("SELECT keyword FROM dm_rules WHERE account_id=?",
                                (account_id,))
    }

    by_link = {
        int(r["link_id"]): str(r["keyword"])
        for r in q("SELECT link_id, keyword FROM dm_rules WHERE account_id=? AND link_id IS NOT NULL", (account_id,))
    }

    for product in (getattr(brand, "products", []) or []):
        label = product.get("label") or "the guide"
        topics = [t.lower() for t in (product.get("topics") or [])]

        link = bio.get(label)
        link_id = int(link["id"]) if link else None
        url = link["short_url"] if link else product.get("url", "")

        if link_id and link_id in by_link:
            keyword = by_link[link_id]
        else:
            # Try, in order: the product's own name, its topic's default, the
            # brand's fallbacks, then a numbered variant.
            options = [
                keyword_from_label(label),
                *(TOPIC_KEYWORD[t] for t in topics if t in TOPIC_KEYWORD),
                *(brand.cta_keywords or ["GUIDE"]),
            ]
            keyword = next((k for k in options if k and k not in taken), "")
            if not keyword:
                base = next((k for k in options if k), "GUIDE")
                n = 2
                while f"{base}{n}" in taken:
                    n += 1
                keyword = f"{base}{n}"
            taken.add(keyword)
            if link_id:
                by_link[link_id] = keyword

        price = product.get("price")
        price_s = f" (${price:.2f})".rstrip("0").rstrip(".") if price else ""
        text = _build_pitch_reply(
            label, price_s, url, topics, description=str(product.get("description") or ""),
        )
        create_rule(account_id, keyword, reply_text=text, link_id=link_id)
        created += 1
    return created


def _matches(keyword: str, text: str) -> bool:
    """Word-boundary match, case- and punctuation-insensitive."""
    return re.search(rf"\b{re.escape(keyword)}\b", text, re.I) is not None


def sent_today(rule_id: int) -> int:
    row = q1(
        """SELECT COUNT(*) n FROM dm_log
            WHERE rule_id=? AND status='sent' AND ts > ?""",
        (rule_id, now() - 86400),
    )
    return int(row["n"]) if row else 0


def process_comment(
    account: dict[str, Any], comment: dict[str, Any], adapter
) -> str:
    """Try to fulfil one comment. Returns a status string."""
    from .. import flags

    account_id = int(account["id"])
    if flags.dry_run() and getattr(adapter, "name", "") != "mock":
        return "dry_run"
    if account.get("status") != "active":
        return "account_inactive"
    text = comment.get("text") or ""
    comment_id = str(comment.get("ig_comment") or comment.get("comment_id") or "")
    if not comment_id:
        return "no_id"

    if q1("SELECT 1 FROM dm_log WHERE comment_id=?", (comment_id,)):
        return "skipped_dupe"

    rules = q(
        "SELECT * FROM dm_rules WHERE account_id=? AND active=1", (account_id,)
    )
    rule = next((dict(r) for r in rules if _matches(r["keyword"], text)), None)
    if not rule:
        return "no_match"

    if sent_today(int(rule["id"])) >= int(rule["cap_per_day"]):
        ex(
            """INSERT OR IGNORE INTO dm_log(account_id,rule_id,comment_id,ig_user,
                   status,detail,ts) VALUES(?,?,?,?,'capped','daily cap',?)""",
            (account_id, rule["id"], comment_id, comment.get("from_user", ""), now()),
        )
        return "capped"

    ok, reason = check(account_id, "dm")
    if not ok:
        return f"ratelimited: {reason}"

    body = rule["reply_text"]
    if rule.get("link_id"):
        link = q1("SELECT slug FROM links WHERE id=?", (rule["link_id"],))
        if link and flinks.short_url(link["slug"]) not in body:
            body += f"\n{flinks.short_url(link['slug'])}"

    sent = adapter.private_reply(comment_id, body)
    if sent:
        record(account_id, "dm", ok=True, detail=rule["keyword"])
    else:
        note_failure(account_id, "dm", detail=f"DM reply failed on {rule['keyword']}")

    ex(
        """INSERT OR IGNORE INTO dm_log(account_id,rule_id,comment_id,ig_user,
               status,detail,ts) VALUES(?,?,?,?,?,?,?)""",
        (account_id, rule["id"], comment_id, comment.get("from_user", ""),
         "sent" if sent else "failed", rule["keyword"], now()),
    )

    if sent:
        ex("UPDATE dm_rules SET sent_count = sent_count + 1 WHERE id=?", (rule["id"],))
        if rule.get("public_reply"):
            okc, _ = check(account_id, "comment_reply")
            if okc:
                human_delay(2.2, 0.8)
                if adapter.reply_to_comment(comment_id, _pick_public_reply(rule["public_reply"])):
                    record(account_id, "comment_reply", detail="funnel ack")
        log_event(
            f"DM funnel fired on “{rule['keyword']}” for @{comment.get('from_user','?')}",
            scope="dm", account_id=account_id,
        )
        return "sent"
    return "failed"


def scan_and_fulfil(account: dict[str, Any], lookback_posts: int = 12) -> dict[str, int]:
    """Pull recent comments and run the funnel over them."""
    account_id = int(account["id"])
    adapter = for_account(account)
    stats = {"seen": 0, "sent": 0, "skipped": 0, "failed": 0}

    posts = q(
        """SELECT id, ig_media_id FROM posts
            WHERE account_id=? AND status='published' AND ig_media_id != ''
              AND format IN ('reel','carousel','image')
            ORDER BY published_at DESC LIMIT ?""",
        (account_id, lookback_posts),
    )

    for post in posts:
        try:
            comments = adapter.fetch_comments(post["ig_media_id"])
        except Exception as exc:
            log_event(f"comment fetch failed: {exc}", level="warn", scope="dm")
            continue

        for c in comments:
            stats["seen"] += 1
            ex(
                """INSERT OR IGNORE INTO comments(account_id,post_id,ig_media_id,
                       ig_comment,from_user,text,ts,handled,intent)
                   VALUES(?,?,?,?,?,?,?,0,'')""",
                (account_id, post["id"], post["ig_media_id"], c.comment_id,
                 c.from_user, c.text, c.ts),
            )

            if flags.dry_run():
                stats["skipped"] += 1
                continue

            result = process_comment(
                account,
                {"ig_comment": c.comment_id, "text": c.text, "from_user": c.from_user},
                adapter,
            )
            if result == "sent":
                stats["sent"] += 1
                ex("UPDATE comments SET handled=1, intent='keyword' WHERE ig_comment=?",
                   (c.comment_id,))
                human_delay(3.0)
            elif result == "failed":
                stats["failed"] += 1
            else:
                stats["skipped"] += 1

    return stats


def funnel_stats(account_id: int, days: int = 30) -> dict[str, Any]:
    since = now() - days * 86400
    sent = q1(
        "SELECT COUNT(*) n FROM dm_log WHERE account_id=? AND status='sent' AND ts > ?",
        (account_id, since),
    )
    rules = q(
        """SELECT r.*, (SELECT COUNT(*) FROM dm_log d
                          WHERE d.rule_id=r.id AND d.status='sent' AND d.ts > ?) AS recent
             FROM dm_rules r WHERE r.account_id=? ORDER BY recent DESC""",
        (since, account_id),
    )
    return {
        "dms_sent": int(sent["n"]) if sent else 0,
        "rules": [dict(r) for r in rules],
        "days": days,
    }
