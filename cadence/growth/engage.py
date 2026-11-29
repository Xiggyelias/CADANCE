"""Comment triage and replies.

Replying to comments quickly is one of the cheapest reach levers there is: it
lifts the comment count, keeps the thread alive during the window when the
ranker is deciding whether to push the post, and it is the only part of an
automated account that feels like a person.

It is also where an automated wellness account can do real harm, so the rules
here are strict:

  * **Never answer a medical question.** Anything that looks like a personal
    health question is flagged for the human and left alone. No template, no
    model, no "I'm not a doctor but". Just a hand-off.
  * Praise gets a short, varied thank-you.
  * Content questions get a reply only when the answer is already in the
    source article — otherwise it is flagged.
  * Spam and abuse are flagged, never engaged.
"""
from __future__ import annotations

import random
import re
from typing import Any

from .. import flags
from ..db import ex, jload, log_event, now, q, q1
from ..instagram import for_account
from ..instagram.ratelimit import check, human_delay, record

# ── intent classification ───────────────────────────────────────────────────
MEDICAL_FLAGS = (
    "diagnos", "my doctor", "prescri", "medication", "pregnan", "breastfeed",
    "symptom", "pain", "bleeding", "rash", "infection", "disorder", "disease",
    "cancer", "thyroid", "pcos", "diabet", "blood pressure", "anxiety",
    "depress", "eating disorder", "anorexi", "bulimi", "is it safe for me",
    "should i stop taking", "mg of", "side effect",
)

SPAM_FLAGS = (
    "check my profile", "dm me for", "follow back", "f4f", "promo code",
    "cheap followers", "grow your account", "click my link", "earn $",
    "crypto", "investment opportunity", "telegram",
)

PRAISE_FLAGS = (
    "love this", "great post", "thank you", "thanks", "so helpful", "needed this",
    "amazing", "this is good", "well said", "saved", "underrated", "finally someone",
)

QUESTION_RE = re.compile(r"\?|^(how|what|why|when|which|can|does|do|is|are|should)\b", re.I)

PRAISE_REPLIES = [
    "Thank you — glad it landed.",
    "Appreciate that, genuinely.",
    "Thanks for reading it properly.",
    "Glad it was useful.",
    "Thank you. More of this coming.",
]


def classify(text: str) -> str:
    """Return one of: medical | spam | keyword | question | praise | other."""
    low = (text or "").strip().lower()
    if not low:
        return "other"
    if any(f in low for f in SPAM_FLAGS):
        return "spam"
    if any(f in low for f in MEDICAL_FLAGS):
        return "medical"
    if any(f in low for f in PRAISE_FLAGS) and not QUESTION_RE.search(low):
        return "praise"
    if QUESTION_RE.search(low):
        return "question"
    if len(low) <= 24:
        return "praise" if not QUESTION_RE.search(low) else "question"
    return "other"


# ── reply generation ────────────────────────────────────────────────────────
def answer_from_article(question: str, post_id: int) -> str | None:
    """Answer only if the source article already contains the answer.

    This is the guard that keeps replies honest: the bot can restate what the
    blog said, and nothing else.
    """
    post = q1("SELECT article_id, topic FROM posts WHERE id=?", (post_id,))
    if not post or not post["article_id"]:
        return None
    art = q1("SELECT text, url FROM articles WHERE id=?", (post["article_id"],))
    if not art:
        return None

    keywords = {w for w in re.findall(r"[a-z]{4,}", question.lower())}
    if len(keywords) < 2:
        return None

    best, best_hits = None, 0
    for sentence in re.split(r"(?<=[.!?])\s+", art["text"][:12000]):
        if not (40 <= len(sentence) <= 220):
            continue
        hits = sum(1 for k in keywords if k in sentence.lower())
        if hits > best_hits:
            best, best_hits = sentence.strip(), hits

    if best and best_hits >= 2:
        return best if len(best) <= 200 else best[:197] + "…"
    return None


def draft_reply(comment: dict[str, Any], brand) -> tuple[str, str]:
    """Return (reply_text, action) where action is send | flag | ignore."""
    intent = comment.get("intent") or classify(comment.get("text", ""))

    if intent in ("medical", "spam"):
        return "", "flag"

    if intent == "praise":
        return random.choice(PRAISE_REPLIES), "send"

    if intent == "question":
        answer = answer_from_article(comment.get("text", ""), int(comment.get("post_id") or 0))
        if answer:
            return f"{answer} (Full write-up is linked in my bio.)", "send"
        return "", "flag"

    return "", "ignore"


def triage(account: dict[str, Any], limit: int = 40) -> dict[str, int]:
    """Classify unhandled comments and reply where it is safe to."""
    from ..content.brand import Brand

    account_id = int(account["id"])
    brand = Brand.from_json(jload(account.get("brand_json"), {}))
    adapter = for_account(account)

    rows = q(
        """SELECT * FROM comments WHERE account_id=? AND handled=0
            ORDER BY ts DESC LIMIT ?""",
        (account_id, limit),
    )

    stats = {"classified": 0, "replied": 0, "flagged": 0, "ignored": 0}
    for row in rows:
        comment = dict(row)
        intent = classify(comment["text"])
        ex("UPDATE comments SET intent=? WHERE id=?", (intent, comment["id"]))
        comment["intent"] = intent
        stats["classified"] += 1

        if intent == "keyword":
            continue   # dm.py owns these

        text, action = draft_reply(comment, brand)

        if action == "flag":
            ex("UPDATE comments SET handled=0 WHERE id=?", (comment["id"],))
            stats["flagged"] += 1
            if intent == "medical":
                log_event(
                    f"medical question flagged for review from @{comment['from_user']}",
                    level="warn", scope="engage", comment_id=comment["id"],
                )
            continue

        if action == "ignore" or not text:
            ex("UPDATE comments SET handled=1 WHERE id=?", (comment["id"],))
            stats["ignored"] += 1
            continue

        if flags.dry_run():
            log_event(f"DRY RUN: would reply “{text[:60]}”", scope="engage")
            ex("UPDATE comments SET handled=1 WHERE id=?", (comment["id"],))
            stats["replied"] += 1
            continue

        ok, _ = check(account_id, "comment_reply")
        if not ok:
            break

        sent = adapter.reply_to_comment(comment["ig_comment"], text)
        record(account_id, "comment_reply", ok=sent)
        if sent:
            ex("UPDATE comments SET handled=1 WHERE id=?", (comment["id"],))
            stats["replied"] += 1
            human_delay(4.0)

    return stats


def needs_attention(account_id: int, limit: int = 25) -> list[dict[str, Any]]:
    """Comments a human should look at: medical questions, spam, and anything
    the bot declined to answer."""
    rows = q(
        """SELECT c.*, p.title FROM comments c
             LEFT JOIN posts p ON p.id = c.post_id
            WHERE c.account_id=? AND c.handled=0 AND c.intent != ''
            ORDER BY
              CASE c.intent WHEN 'medical' THEN 0 WHEN 'question' THEN 1
                            WHEN 'spam' THEN 3 ELSE 2 END,
              c.ts DESC
            LIMIT ?""",
        (account_id, limit),
    )
    return [dict(r) for r in rows]


def mark_handled(comment_id: int) -> None:
    ex("UPDATE comments SET handled=1 WHERE id=?", (comment_id,))


def engagement_stats(account_id: int, days: int = 7) -> dict[str, Any]:
    since = now() - days * 86400
    rows = q(
        """SELECT intent, COUNT(*) n FROM comments
            WHERE account_id=? AND ts > ? GROUP BY intent""",
        (account_id, since),
    )
    by_intent = {r["intent"] or "unclassified": int(r["n"]) for r in rows}
    pending = q1(
        "SELECT COUNT(*) n FROM comments WHERE account_id=? AND handled=0", (account_id,)
    )
    return {
        "by_intent": by_intent,
        "total": sum(by_intent.values()),
        "pending": int(pending["n"]) if pending else 0,
        "days": days,
    }
