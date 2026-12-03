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


# --- Story -> Reel -------------------------------------------------------
#
# A Story teaser cannot carry a tappable link. Meta's Graph API publishes a
# Story as an image or a video and nothing else: there is no field for a link
# sticker, a poll or a location, so the only link a published Story can offer
# is one the owner pastes in by hand, which then rots.
#
# What the API *does* give is the reply. A reply to a Story arrives as an
# ordinary inbound DM, and a DM may contain a link that opens in the app. So
# the loop is closed the other way round: the Story asks for a one-word reply,
# and the reply is answered with the Reel.
#
# The keyword is stable so the wording never has to change, and the rule it
# points at is repointed every time a Reel publishes — the same trick as the
# always-newest blog link.
REEL_KEYWORD_CHOICES = ("WATCH", "REELS", "VIDEO")
_REEL_RULE_META = "reel_dm_rule:{account_id}"


def _reel_rule(account_id: int) -> dict[str, Any] | None:
    """The rule that answers a Story reply with the newest Reel, if it exists."""
    row = q1("SELECT value FROM meta WHERE key=?", (_REEL_RULE_META.format(account_id=account_id),))
    if not row or not row["value"]:
        return None
    rule = q1(
        "SELECT * FROM dm_rules WHERE id=? AND account_id=?",
        (int(row["value"]), account_id),
    )
    if not rule:
        # Deleted from the dashboard. Forget the pointer rather than
        # resurrecting something the owner removed on purpose.
        ex("DELETE FROM meta WHERE key=?", (_REEL_RULE_META.format(account_id=account_id),))
        return None
    return dict(rule)


def reel_keyword(account_id: int) -> str:
    """The word a Story should ask for. Stable once chosen."""
    rule = _reel_rule(account_id)
    if rule:
        return str(rule.get("keyword") or "").upper()
    taken = {
        str(r["keyword"] or "").upper()
        for r in q("SELECT keyword FROM dm_rules WHERE account_id=?", (account_id,))
    }
    return next((k for k in REEL_KEYWORD_CHOICES if k not in taken), REEL_KEYWORD_CHOICES[0])


def reel_rule_is_ready(account_id: int) -> bool:
    """True when a Story reply would actually be answered with a Reel link.

    Checked before a Story prints "reply WATCH", because a Story promising a
    link that nothing answers is worse than one that says nothing.
    """
    rule = _reel_rule(account_id)
    if not rule or not int(rule.get("active") or 0):
        return False
    return "http" in str(rule.get("reply_text") or "")


def point_reel_rule(account_id: int, *, permalink: str, title: str = "") -> int:
    """Aim the Story-reply rule at this Reel. Returns the rule id, or 0.

    The permalink goes in raw rather than through a tracked redirect. A
    /l/ hop opens the phone's browser, which then has to hand the Reel back
    to the app and often loses it; the point of this DM is that the tap
    lands on the video. Instagram's own insights already attribute the view.
    """
    permalink = str(permalink or "").strip()
    if not permalink.startswith(("http://", "https://")):
        return 0

    headline = str(title or "").strip().rstrip(".")[:90]
    opener = f"Here it is — {headline}:" if headline else "Here it is:"
    body = f"{opener}\n{permalink}"

    existing = _reel_rule(account_id)
    if existing:
        ex(
            "UPDATE dm_rules SET reply_text=?, active=1 WHERE id=?",
            (body, existing["id"]),
        )
        return int(existing["id"])

    keyword = reel_keyword(account_id)
    rule_id = create_rule(
        account_id, keyword,
        reply_text=body,
        public_reply="Sent it over — check your DMs ✅",
    )
    ex(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        (_REEL_RULE_META.format(account_id=account_id), str(rule_id)),
    )
    log_event(
        f"replying to “{keyword}” with the newest Reel from now on — "
        "Story teasers ask for that word, and a Story reply arrives as a DM",
        scope="dm", account_id=account_id,
    )
    return int(rule_id)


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


_BOOK_INTENT_RE = re.compile(
    r"(?i)\b(book|books|ebook|ebooks|guide|guides|blueprint|playbook|masterclass|"
    r"buy|purchase|price|cost|how much|link|links|send|store|shop|bundle|selar|"
    r"gumroad|interested|want this|need this|send me|get it|checkout)\b"
)


def _build_pitch_reply(
    label: str, price_s: str, url: str, topics: list[str], *, description: str = "",
    store_url: str = "",
) -> str:
    """Draft an honest, value-led guide pitch delivered via Instagram Comment DM or Inbox."""
    low = (label or "").lower()
    tset = set(topics)
    if description and len(description.strip()) > 30:
        clean_desc = " ".join(description.strip().split())
        # Drop trailing incomplete Selar headings like "What's Included Inside..."
        clean_desc = re.split(r"What's Included Inside|\u2022", clean_desc, maxsplit=1)[0].strip()
        sents = re.split(r"(?<=[.!?])\s+", clean_desc)
        picked: list[str] = []
        for s in sents:
            if s and len(" ".join(picked + [s])) <= 185:
                picked.append(s)
            elif not picked and s:
                picked.append(" ".join(s.split()[:22]).rstrip(" ,;:-") + ".")
                break
        desc_line = " ".join(picked).strip()
        bullets = f"Inside you get:\n• {desc_line}\n• Step-by-step routines built for busy schedules" if desc_line else (
            "Inside you get:\n• Step-by-step routines built for busy schedules"
        )
    elif "lifetime" in low or "access" in low or "bundle" in low:
        bullets = (
            "Inside you get:\n"
            "• Full instant digital access — no recurring subscription\n"
            "• Step-by-step wellness, nutrition, energy & habit checklists"
        )
    elif "skin" in low or "reset" in low or "skincare" in tset:
        bullets = (
            "Inside you get:\n"
            "• Calm barrier-first skincare checklists\n"
            "• Common ingredient pairings to simplify AM/PM routines\n"
            "• Practical daily skin habit guides"
        )
    elif "sleep" in low or "energy architecture" in low or ("energy" in tset and "metabolism" not in low):
        bullets = (
            "Inside you get:\n"
            "• Morning light, caffeine & rest timing frameworks\n"
            "• Afternoon slump prevention swaps\n"
            "• Calmer evening wind-down routines"
        )
    elif "fat loss" in low or "workout" in low or "blueprint" in low or tset & {"weight_loss", "fitness"}:
        bullets = (
            "Inside you get:\n"
            "• Repeatable 30-day home strength & walking foundations\n"
            "• Hunger-steady everyday meal structures without crash diets\n"
            "• Practical habit progression guides"
        )
    elif "metabolism" in low:
        bullets = (
            "Inside you get:\n"
            "• Daily movement, recovery & metabolic habit frameworks\n"
            "• Steady afternoon energy strategies without stimulants"
        )
    elif "clean eating" in low or "meal prep" in low or "playbook" in low or "nutrition" in tset:
        bullets = (
            "Inside you get:\n"
            "• Hidden pantry sugar aliases & label swaps simplified\n"
            "• 15-minute weekday meal prep & savory bowl frameworks\n"
            "• Steady energy checklists for busy schedules"
        )
    else:
        bullets = (
            "Inside you get:\n"
            "• Practical, source-led daily swaps without extremes\n"
            "• Clear step-by-step checklists built for busy weekdays"
        )

    store_line = f"\n\nBrowse all guides here:\n{store_url}" if store_url else ""
    return (
        f"Here is your copy of {label}{price_s} 👇\n"
        f"{url}\n\n"
        f"{bullets}"
        f"{store_line}\n\n"
        "One-time purchase with instant digital access (general educational guide, not medical advice)."
    )


def build_book_catalog_dm(account: dict[str, Any], incoming_text: str = "", *, post_topic: str = "") -> tuple[str, dict[str, Any] | None]:
    """Select either the matched guide pitch or the complete digital bookstore shelf DM."""
    account_id = int(account["id"])
    handle = str(account.get("handle") or "").strip().lstrip("@")
    store_url = flinks.bio_url(handle) if handle else ""
    rules = [dict(r) for r in q("SELECT * FROM dm_rules WHERE account_id=? AND active=1 ORDER BY id ASC", (account_id,))]
    text = str(incoming_text or "").strip()

    # 1. Exact keyword rule match
    for r in rules:
        if _matches(str(r.get("keyword") or ""), text):
            body = str(r.get("reply_text") or "")
            if store_url and store_url not in body:
                body = f"{body}\n\nAll guides: {store_url}"
            return body, r

    # 2. Match by topic clues in message or post_topic
    low = text.lower()
    hint_topic = post_topic.lower()
    for t, words in (
        ("skincare", ("skin", "acne", "glow", "cleanser", "serum", "barrier")),
        ("weight_loss", ("fat", "weight", "workout", "gym", "steps", "lose")),
        ("energy", ("sleep", "nap", "fatigue", "tired", "energy", "focus")),
        ("nutrition", ("eat", "food", "meal", "sugar", "label", "prep", "diet")),
    ):
        if any(w in low for w in words):
            hint_topic = t
            break

    topic_kw = TOPIC_KEYWORD.get(hint_topic, "")
    if topic_kw:
        matched_rule = next((r for r in rules if str(r.get("keyword") or "").upper() == topic_kw), None)
        if matched_rule:
            body = str(matched_rule.get("reply_text") or "")
            if store_url and store_url not in body:
                body = f"{body}\n\nBrowse all guides: {store_url}"
            return body, matched_rule

    # 3. Full Digital Library DM (shows every book + direct checkout links + storefront page)
    bio = flinks.bio_links(account_id)
    if bio:
        lines = ["Here is our complete official digital guide library 👇\n"]
        for b in bio[:6]:
            title = str(b.get("label") or b.get("product") or "Guide").strip()
            p = float(b.get("price") or 0)
            ps = f" (${p:.2f})".rstrip("0").rstrip(".") if p > 0 else ""
            lines.append(f"• {title}{ps}\n  {b['short_url']}")
        if store_url:
            lines.append(f"\nOr view all guides in one place:\n{store_url}")
        return "\n".join(lines)[:1900], (rules[0] if rules else None)

    return "", None


def reconcile_book_rules(account_id: int, brand) -> int:
    """Refresh auto-generated book pitches & links cleanly without breaking custom keywords."""
    flinks.ensure_default_links(account_id, brand)
    ensure_rules_for_brand(account_id, brand, update_existing=True)
    return 1


def ensure_rules_for_brand(account_id: int, brand, *, update_existing: bool = False) -> int:
    """Create (and optionally refresh) a DM rule per book so every trigger links accurately."""
    created = 0
    bio = {l["product"]: l for l in flinks.bio_links(account_id)}
    acct_row = q1("SELECT handle FROM accounts WHERE id=?", (account_id,))
    store_url = flinks.bio_url(acct_row["handle"]) if acct_row and acct_row["handle"] else ""
    taken = {
        r["keyword"] for r in q("SELECT keyword FROM dm_rules WHERE account_id=?",
                                (account_id,))
    }

    by_link = {
        int(r["link_id"]): dict(r)
        for r in q("SELECT id, link_id, keyword, reply_text FROM dm_rules WHERE account_id=? AND link_id IS NOT NULL", (account_id,))
    }

    for product in (getattr(brand, "products", []) or []):
        label = product.get("label") or "the guide"
        topics = [t.lower() for t in (product.get("topics") or [])]

        link = bio.get(label)
        link_id = int(link["id"]) if link else None
        url = link["short_url"] if link else product.get("url", "")

        if link_id and link_id in by_link:
            existing_rule = by_link[link_id]
            keyword = str(existing_rule["keyword"])
            if not update_existing:
                continue
        else:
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

        price = product.get("price")
        price_s = f" (${price:.2f})".rstrip("0").rstrip(".") if price else ""
        text = _build_pitch_reply(
            label, price_s, url, topics,
            description=str(product.get("description") or ""),
            store_url=store_url,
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
    body = ""
    public_reply = ""
    kw_label = ""
    if rule:
        body = str(rule["reply_text"])
        if rule.get("link_id"):
            link = q1("SELECT slug FROM links WHERE id=?", (rule["link_id"],))
            if link and flinks.short_url(link["slug"]) not in body:
                body += f"\n{flinks.short_url(link['slug'])}"
        public_reply = str(rule.get("public_reply") or "")
        kw_label = str(rule.get("keyword") or "")
    elif _BOOK_INTENT_RE.search(text):
        # Never auto-answer potential medical questions via the general intent matcher
        try:
            from . import engage as _eng
            if _eng.classify_comment(text) == "medical":
                return "no_match"
        except Exception:
            pass
        body, matched_rule = build_book_catalog_dm(
            account, text, post_topic=str(comment.get("post_topic") or ""),
        )
        if not body:
            return "no_match"
        rule = matched_rule or {"id": None, "keyword": "CATALOG", "cap_per_day": 150, "public_reply": DEFAULT_PUBLIC_REPLY}
        public_reply = DEFAULT_PUBLIC_REPLY
        kw_label = str(rule.get("keyword") or "CATALOG")
    else:
        return "no_match"

    if rule.get("id") and sent_today(int(rule["id"])) >= int(rule["cap_per_day"]):
        ex(
            """INSERT OR IGNORE INTO dm_log(account_id,rule_id,comment_id,ig_user,
                   status,detail,ts) VALUES(?,?,?,?,'capped','daily cap',?)""",
            (account_id, rule["id"], comment_id, comment.get("from_user", ""), now()),
        )
        return "capped"

    ok, reason = check(account_id, "dm")
    if not ok:
        return f"ratelimited: {reason}"

    sent = adapter.private_reply(comment_id, body)
    if sent:
        record(account_id, "dm", ok=True, detail=kw_label)
    else:
        note_failure(account_id, "dm", detail=f"DM reply failed on {kw_label}")

    ex(
        """INSERT OR IGNORE INTO dm_log(account_id,rule_id,comment_id,ig_user,
               status,detail,ts) VALUES(?,?,?,?,?,?,?)""",
        (account_id, rule.get("id"), comment_id, comment.get("from_user", ""),
         "sent" if sent else "failed", kw_label, now()),
    )

    if sent:
        if rule.get("id"):
            ex("UPDATE dm_rules SET sent_count = sent_count + 1 WHERE id=?", (rule["id"],))
        if public_reply:
            okc, _ = check(account_id, "comment_reply")
            if okc:
                human_delay(2.2, 0.8)
                if adapter.reply_to_comment(comment_id, _pick_public_reply(public_reply)):
                    record(account_id, "comment_reply", detail="funnel ack")
        log_event(
            f"DM funnel fired on “{kw_label}” for @{comment.get('from_user','?')}",
            scope="dm", account_id=account_id,
        )
        return "sent"
    return "failed"


def process_direct_dm(account: dict[str, Any], msg: dict[str, Any], adapter) -> str:
    """Respond to someone who directly messaged the Instagram inbox with book links."""
    from .. import flags

    account_id = int(account["id"])
    if flags.dry_run() and getattr(adapter, "name", "") != "mock":
        return "dry_run"
    if account.get("status") != "active":
        return "account_inactive"
    sender_id = str(msg.get("sender_id") or "").strip()
    message_id = str(msg.get("message_id") or "").strip()
    text = str(msg.get("text") or "").strip()
    if not sender_id or not message_id or not text:
        return "no_id"

    dedupe_key = f"dm:{message_id}"
    if q1("SELECT 1 FROM dm_log WHERE comment_id=?", (dedupe_key,)):
        return "skipped_dupe"

    body, rule = build_book_catalog_dm(account, text)
    if not body:
        return "no_catalog"

    ok, reason = check(account_id, "dm")
    if not ok:
        return f"ratelimited: {reason}"

    sent = adapter.send_dm(sender_id, body)
    kw = str((rule or {}).get("keyword") or "INBOX")
    if sent:
        record(account_id, "dm", ok=True, detail=f"dm:{kw}")
        log_event(
            f"answered direct DM from @{msg.get('from_user') or sender_id} with book guide ({kw})",
            scope="dm", account_id=account_id,
        )
    else:
        note_failure(account_id, "dm", detail=f"Direct DM reply failed ({kw})")

    ex(
        """INSERT OR IGNORE INTO dm_log(account_id,rule_id,comment_id,ig_user,
               status,detail,ts) VALUES(?,?,?,?,?,?,?)""",
        (account_id, (rule or {}).get("id"), dedupe_key,
         str(msg.get("from_user") or sender_id),
         "sent" if sent else "failed", kw, now()),
    )
    if sent and (rule or {}).get("id"):
        ex("UPDATE dm_rules SET sent_count = sent_count + 1 WHERE id=?", (rule["id"],))
    return "sent" if sent else "failed"


def scan_and_fulfil(account: dict[str, Any], lookback_posts: int = 12) -> dict[str, int]:
    """Pull recent comments & direct DMs and deliver tailored book guides."""
    account_id = int(account["id"])
    adapter = for_account(account)
    stats = {"seen": 0, "sent": 0, "skipped": 0, "failed": 0, "inbox_sent": 0}

    posts = q(
        """SELECT id, ig_media_id, topic FROM posts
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
                {"ig_comment": c.comment_id, "text": c.text, "from_user": c.from_user,
                 "post_topic": str(post["topic"] or "")},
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

    fetch_inbox = getattr(adapter, "fetch_dm_messages", None)
    if callable(fetch_inbox) and not flags.dry_run():
        try:
            for dm_msg in (fetch_inbox(limit=15) or []):
                stats["seen"] += 1
                res = process_direct_dm(account, dm_msg, adapter)
                if res == "sent":
                    stats["sent"] += 1
                    stats["inbox_sent"] += 1
                    human_delay(2.0)
                elif res == "failed":
                    stats["failed"] += 1
        except Exception as exc:
            log_event(f"inbox DM scan skipped: {exc}", level="debug", scope="dm")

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
