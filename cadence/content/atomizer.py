"""Atomiser: one long blog post → many postable ideas.

This is where the leverage is. A 1,400-word post on nighttime skincare contains
a hook, four or five standalone tips, two mistakes worth calling out, an FAQ
pair and a myth to bust. That's a week of content from one article, and the
blog in question has 126 of them.

It works by sentence classification with hand-tuned heuristics — no model
needed, no network, no cost, runs in milliseconds and a few hundred KB. If an
LLM is configured, `enrich_with_llm` rewrites the extracted atoms into sharper
copy, but the extraction itself never depends on it. That ordering matters: the
pipeline keeps working when a key expires or a rate limit hits.
"""
from __future__ import annotations

import re
from typing import Any

from ..db import ex, jload, log_event, now, q, q1
from . import ingest

# ── sentence splitting that survives "e.g." and "Dr." ───────────────────────
_ABBR = r"(?<!\bDr)(?<!\bMr)(?<!\bMrs)(?<!\bMs)(?<!\be\.g)(?<!\bi\.e)(?<!\bvs)(?<!\bapprox)"
_SENT_RE = re.compile(rf"{_ABBR}(?<=[.!?])\s+(?=[A-Z0-9\"'])")

IMPERATIVE_STARTS = (
    "apply", "use", "try", "start", "stop", "avoid", "keep", "add", "swap",
    "skip", "choose", "pick", "aim", "focus", "build", "pair", "layer",
    "drink", "eat", "walk", "stretch", "warm", "cool", "set", "give", "look",
    "check", "limit", "reduce", "increase", "wash", "moisturise", "moisturize",
    "hydrate", "prioritise", "prioritize", "plan", "prep", "do", "don't",
)

MYTH_MARKERS = (
    "myth", "actually", "contrary", "isn't true", "is not true", "misconception",
    "people think", "most people believe", "common belief", "truth is",
    "that's wrong", "not the case", "despite what",
)

MISTAKE_MARKERS = (
    "mistake", "avoid", "don't ", "do not ", "stop ", "too much", "too often",
    "overdo", "over-exfoliat", "harsh", "the problem with", "worst thing",
    "can backfire", "makes it worse",
)

STAT_RE = re.compile(
    r"\b(\d{1,3}(?:[.,]\d+)?\s?(?:%|percent)|\d+\s?(?:minutes?|mins?|hours?|hrs?|"
    r"days?|weeks?|months?|grams?|g\b|mg\b|litres?|liters?|cups?|times?|reps?|sets?|steps?))",
    re.I,
)

QUESTION_RE = re.compile(r"^(how|what|why|when|which|should|is|are|can|does|do|if)\b", re.I)

# Sentences that are site furniture, not content.
JUNK_MARKERS = (
    "not medical advice", "educational content", "amazon associate",
    "affiliate", "qualifying purchases", "photo by", "unsplash", "cookie",
    "subscribe", "all rights reserved", "privacy policy", "read more",
    "keep reading", "coming next", "see all guides", "compare current options",
    "link in bio", "click here", "shop now", "pairs well with",
)

# Affiliate buying-guide copy. It reads like advice but it is product-spec
# filler, and on a slide it is instantly recognisable as scraped.
SPEC_WORDS = (
    "durable", "material", "adjustable", "resistance level", "tension marking",
    "machine washable", "non-slip", "pack of", "set of", "dishwasher safe",
    "bpa-free", "stainless", "price point", "budget pick", "best value",
    "comes in", "sizing", "warranty", "airtight", "lids", "leak-proof",
    "silicone", "insulated", "carrying case", "storage container",
)

# Connectors that only make sense mid-paragraph. A slide opening with
# "However," is referring to something the viewer never saw.
LEADING_CONNECTORS = re.compile(
    r"^(however|but|also|and|so|then|that said|in addition|additionally|"
    r"furthermore|moreover|instead|otherwise|still|yet|meanwhile|likewise|"
    r"on the other hand|in other words|for example|for instance|again|"
    r"similarly|conversely|therefore|thus|hence)\b[,:]?\s+",
    re.I,
)

# Words that point at something said earlier. Lifted out of a paragraph and
# put on a slide of its own, the thing they point at is gone:
#   "Skip them entirely until your skin is fully resilient."
#   "Apply it to slightly damp skin right after cleansing."
#   "Avoiding these pitfalls can save you weeks of redness."
# Each reads fine in the article and means nothing on its own. This is the
# characteristic failure of chopping prose into sentences, and the main thing
# that makes atomised content feel machine-made.
DANGLING_REFS = {
    "them", "they", "their", "theirs", "these", "those", "this", "that",
    "such", "it", "its", "he", "she", "him", "her", "his", "both", "either",
    "neither", "others", "another",
}

# "It takes…", "It is…" — expletive subjects that point at nothing, so they
# are safe. Only these rescue a leading "it".
EXPLETIVE_AFTER_IT = {
    "is", "was", "takes", "can", "will", "helps", "matters", "works",
    "comes", "depends", "happens", "means", "comes", "comes", "becomes",
    "only", "also", "often", "usually", "might", "may", "should",
}

MIN_LEN, MAX_LEN = 42, 230


def split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for block in text.split("\n"):
        block = block.strip()
        if not block:
            continue
        out.extend(s.strip() for s in _SENT_RE.split(block) if s.strip())
    return out


def has_dangling_reference(s: str) -> bool:
    """Does this sentence lean on something outside itself?

    Only the opening of the sentence is checked. A pronoun later on usually
    has an antecedent earlier in the same sentence ("Keep a bottle nearby and
    refill it"), which is self-contained and fine.
    """
    words = [w.strip(".,;:!?()\"'").lower() for w in s.split()]
    if not words:
        return True

    for i, word in enumerate(words[:3]):
        if word not in DANGLING_REFS:
            continue
        if word == "it" and i + 1 < len(words) and words[i + 1] in EXPLETIVE_AFTER_IT:
            continue                      # "It takes two weeks…" — fine
        if word in ("this", "that") and i + 1 < len(words):
            # "This routine works best…" — the noun carries the meaning, and a
            # reader takes "this routine" to be the one being described.
            nxt = words[i + 1]
            if nxt not in ("is", "was", "can", "will", "helps", "means", "makes",
                           "allows", "gives", "and", "or", "also"):
                continue
        # "these"/"those" get no such exemption: a plural demonstrative points
        # at an enumerated set — "avoiding these pitfalls", "these foods" —
        # and the set is exactly what a single slide leaves behind.
        return True
    return False


def _is_junk(s: str) -> bool:
    low = s.lower()
    if has_dangling_reference(s):
        return True
    if any(m in low for m in JUNK_MARKERS):
        return True
    if len(s) < MIN_LEN or len(s) > MAX_LEN * 2:
        return True
    # Affiliate buying-guide filler: "Look for: durable latex material,
    # varying resistance levels, and clear tension markings."
    if low.startswith(("look for", "we like", "our pick", "top pick")):
        return True
    spec_hits = sum(1 for w in SPEC_WORDS if w in low)
    # A short line needs only one product word to give itself away: a real tip
    # that brief ("Drink water with every meal") contains none.
    if spec_hits >= 2 or (spec_hits and len(s) < 75):
        return True
    # Mostly punctuation / nav crumbs
    letters = sum(c.isalpha() for c in s)
    return letters < len(s) * 0.55


def _trim(s: str) -> str:
    s = ingest.clean_text(s)
    s = re.sub(r"\s*\([^)]{0,40}\)\s*$", "", s)      # trailing parentheticals
    s = s.strip(" -–—•*·\t")
    # Drop a leading connector and re-capitalise, so the line can stand alone.
    stripped = LEADING_CONNECTORS.sub("", s)
    if stripped is not s and stripped:
        s = stripped[0].upper() + stripped[1:]
    if len(s) > MAX_LEN:
        cut = s[:MAX_LEN].rsplit(" ", 1)[0]
        s = cut.rstrip(",;:") + "…"
    return s


def is_heading(s: str) -> bool:
    """Is this a section heading rather than a sentence?

    Blogger posts are full of them — "Common Mistakes That Damage Your Skin
    Barrier", "Morning Cleansing: Is Water Enough?" — and they were being
    classified as tips and mistakes because they contain those words. On a
    numbered body slide a heading promises content and delivers none, which is
    the single most bot-looking thing the renderer can produce.

    Headings still make excellent *covers*, so they are kept and re-labelled
    rather than discarded.
    """
    s = s.strip()
    if not s or len(s) > 90:
        return False
    # A heading does not end in a full stop; a question mark is fine.
    if s.endswith((".", "!", ";", ":", ",")):
        return False

    words = [w for w in re.findall(r"[A-Za-z''-]+", s)]
    if not (2 <= len(words) <= 12):
        return False

    # Title Case: most of the substantial words are capitalised.
    substantial = [w for w in words if len(w) > 3]
    if not substantial:
        return False
    capped = sum(1 for w in substantial if w[0].isupper())
    return capped / len(substantial) >= 0.6


def classify_sentence(s: str) -> tuple[str, float] | None:
    """Return (atom_kind, quality 0-1) or None to discard."""
    low = s.lower()
    words = s.split()
    if len(words) < 6:
        return None

    score = 0.5
    # Concrete beats abstract: numbers, units and specifics travel further.
    if STAT_RE.search(s):
        score += 0.18
    if len(words) <= 26:
        score += 0.10
    if any(w in low for w in ("you", "your")):
        score += 0.08
    if low.count(",") > 3:
        score -= 0.10          # rambling
    if any(w in low for w in ("may", "might", "could", "generally", "typically")):
        score -= 0.06          # hedged copy reads weak on a slide

    score = max(0.05, min(0.98, score))

    # Headings are hooks, never body copy — whatever keywords they contain.
    if is_heading(s):
        return "hook", min(0.95, score + 0.15)

    first = words[0].lower().strip(",")
    # Keep FAQ lines in the question pool even when they contain "actually"
    # or another word that appears in a myth marker. Otherwise a question is
    # mislabeled as a myth and its promised correction never exists.
    if s.rstrip().endswith("?") or QUESTION_RE.match(s):
        return "hook", score + 0.04
    if any(m in low for m in MYTH_MARKERS):
        return "myth", score + 0.08
    if any(m in low for m in MISTAKE_MARKERS):
        return "mistake", score + 0.06
    if first in IMPERATIVE_STARTS or first.rstrip("s") in IMPERATIVE_STARTS:
        return "tip", score + 0.12
    if STAT_RE.search(s):
        return "stat", score
    if re.match(r"^(step\s*\d|\d[\.\)]|first|second|third|next|then|finally)\b", low):
        return "step", score
    if 8 <= len(words) <= 22:
        return "quote", score - 0.05
    return None


def extract_faqs(text: str) -> list[tuple[str, str]]:
    """Pull question/answer pairs. Blogger FAQ blocks render as a question
    line followed by an answer paragraph."""
    pairs: list[tuple[str, str]] = []
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    for i, line in enumerate(lines[:-1]):
        if not line.endswith("?") or len(line) < 14 or len(line) > 160:
            continue
        answer = lines[i + 1]
        if answer.endswith("?") or len(answer) < 30:
            continue
        pairs.append((_trim(line), _trim(answer)))
    return pairs[:6]


def atomise_article(article: dict[str, Any], account_id: int) -> int:
    """Carve an article into atoms. Returns how many were stored."""
    text = article.get("text") or ""
    title = article.get("title") or ""
    topic = article.get("topic") or "general"
    if len(text) < 200:
        return 0

    # Belt and braces: iter_unatomised already filters these out, but
    # atomise_article is also called directly from the API and the CLI.
    if topic == "sensitive" or ingest.is_sensitive(text[:3000], title=title):
        log_event(
            f"held back from the content library (sensitive subject): “{title[:60]}”",
            level="warn", scope="atomizer", article_id=article.get("id"),
        )
        return 0

    candidates: list[tuple[str, str, str, float]] = []   # kind, text, support, quality

    # The title is almost always the best hook the writer already wrote.
    if title:
        candidates.append(("hook", _trim(title), article.get("excerpt", "")[:180], 0.9))

    seen_fp: set[str] = set()
    for sent in split_sentences(text):
        if _is_junk(sent):
            continue
        verdict = classify_sentence(sent)
        if not verdict:
            continue
        kind, quality = verdict
        clean = _trim(sent)
        fp = ingest.fingerprint(clean)
        if fp in seen_fp:
            continue
        seen_fp.add(fp)
        candidates.append((kind, clean, "", min(0.98, quality)))

    for question, answer in extract_faqs(text):
        candidates.append(("faq", question, answer, 0.78))

    # Keep the best of each kind rather than 60 tips from one article — variety
    # across the library beats depth in one post.
    per_kind_cap = {"hook": 2, "tip": 6, "myth": 3, "mistake": 4,
                    "stat": 3, "faq": 4, "step": 5, "quote": 3}
    kept: list[tuple[str, str, str, float]] = []
    counts: dict[str, int] = {}
    for kind, txt, support, quality in sorted(candidates, key=lambda c: -c[3]):
        if counts.get(kind, 0) >= per_kind_cap.get(kind, 3):
            continue
        counts[kind] = counts.get(kind, 0) + 1
        kept.append((kind, txt, support, quality))

    stored = 0
    for kind, txt, support, quality in kept:
        fp = ingest.fingerprint(txt)
        if q1("SELECT id FROM atoms WHERE account_id=? AND fingerprint=?", (account_id, fp)):
            continue
        try:
            ex(
                """INSERT INTO atoms(article_id,account_id,kind,text,support,topic,
                        quality,fingerprint,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (article["id"], account_id, kind, txt, support, topic,
                 round(quality, 3), fp, now()),
            )
            stored += 1
        except Exception:
            continue    # unique-index race; harmless

    log_event(
        f"atomised “{title[:60]}” into {stored} atoms",
        scope="atomizer", article_id=article["id"], kinds=counts,
    )
    return stored


def atomise_pending(account_id: int, limit: int = 8) -> int:
    total = 0
    for article in ingest.iter_unatomised(account_id, limit=limit):
        total += atomise_article(article, account_id)
    return total


# ── optional LLM polish ─────────────────────────────────────────────────────
def enrich_with_llm(account_id: int, batch: int = 12) -> int:
    """Rewrite the weakest-scoring atoms into sharper copy.

    Only touches atoms that have never been used, so nothing already published
    shifts under you. Skips silently when no model is configured.
    """
    from .. import llm

    if not llm.available():
        return 0

    rows = q(
        """SELECT * FROM atoms
            WHERE account_id=? AND used_count=0 AND quality < 0.62
            ORDER BY quality ASC LIMIT ?""",
        (account_id, batch),
    )
    if not rows:
        return 0

    acct = q1("SELECT brand_json FROM accounts WHERE id=?", (account_id,))
    brand = jload(acct["brand_json"] if acct else "", {}) or {}
    voice = brand.get("voice", "calm, plain-language, evidence-minded")

    items = [{"id": r["id"], "kind": r["kind"], "text": r["text"]} for r in rows]
    prompt = (
        f"You are editing short social-media lines for a wellness brand.\n"
        f"Brand voice: {voice}.\n"
        "Rewrite each line so it is concrete, specific and under 140 characters. "
        "Keep the factual claim identical — do not add claims, numbers, or health "
        "promises that are not already there. Never imply a cure or a guaranteed "
        "result. Keep any hedging that makes a claim accurate.\n\n"
        f"Lines:\n{items}\n\n"
        'Return: [{"id": <int>, "text": "<rewritten>"}]'
    )
    result = llm.complete_json(prompt, system="You are a careful health-content copy editor.")
    if not isinstance(result, list):
        return 0

    updated = 0
    for item in result:
        try:
            aid = int(item["id"])
            new_text = _trim(str(item["text"]))
        except (KeyError, ValueError, TypeError):
            continue
        if len(new_text) < 25:
            continue
        ex(
            "UPDATE atoms SET text=?, quality=MIN(0.95, quality+0.2), fingerprint=? WHERE id=?",
            (new_text, ingest.fingerprint(new_text), aid),
        )
        updated += 1

    log_event(f"LLM sharpened {updated} atoms", scope="atomizer")
    return updated


# ── selection ───────────────────────────────────────────────────────────────
def pick_atoms(
    account_id: int,
    kind: str | None = None,
    topic: str | None = None,
    count: int = 1,
    *,
    cooldown_days: int = 45,
    exclude: set[int] | None = None,
    article_id: int | None = None,
    exclude_kinds: set[str] | None = None,
    exclude_articles: set[int] | None = None,
) -> list[dict[str, Any]]:
    """Choose atoms to build a post from.

    Two guards:

    *Coherence* — `article_id` restricts the pick to one source article. This
    matters more than it sounds: a carousel whose cover asks about workout
    timing and whose slides talk about drinking water reads as machine-made,
    because it is. Slides should answer the cover.

    *Freshness* — an atom used inside `cooldown_days` is skipped unless the
    library is too small to avoid it, which stops the account repeating itself.
    """
    cutoff = now() - cooldown_days * 86400
    excl = exclude or set()
    bad_kinds = exclude_kinds or set()
    bad_arts = exclude_articles or set()

    sql = ["SELECT * FROM atoms WHERE account_id=?"]
    params: list[Any] = [account_id]
    if article_id is not None:
        sql.append("AND article_id=?")
        params.append(article_id)
    if kind:
        sql.append("AND kind=?")
        params.append(kind)
    if topic and topic != "general":
        sql.append("AND topic=?")
        params.append(topic)
    if bad_arts and article_id is None:
        marks = ",".join("?" * len(bad_arts))
        sql.append(f"AND article_id NOT IN ({marks})")
        params.extend(sorted(bad_arts))
    sql.append("AND (last_used_at = 0 OR last_used_at < ?)")
    params.append(cutoff)
    sql.append("ORDER BY used_count ASC, quality DESC, RANDOM() LIMIT ?")
    params.append(max(6, count * 4))

    rows = [dict(r) for r in q(" ".join(sql), params)]

    if not rows and (kind or topic or bad_arts):
        # Relax constraints widest-first while keeping article/atom exclusion preference.
        relaxed: list[tuple[str, tuple[Any, ...]]] = []
        if article_id is not None:
            # Same article, any kind — still coherent.
            relaxed.append((
                """SELECT * FROM atoms WHERE account_id=? AND article_id=?
                     AND (last_used_at = 0 OR last_used_at < ?)
                   ORDER BY used_count ASC, quality DESC, RANDOM() LIMIT ?""",
                (account_id, article_id, cutoff, max(6, count * 4)),
            ))
            # Final same-article fallback so small libraries can build a Carousel/mix cleanly;
            # story_fp and near-duplicate guards still block repeat posts.
            relaxed.append((
                """SELECT * FROM atoms WHERE account_id=? AND article_id=?
                   ORDER BY used_count ASC, quality DESC, RANDOM() LIMIT ?""",
                (account_id, article_id, max(6, count * 4)),
            ))
        if topic and topic != "general":
            relaxed.append((
                """SELECT * FROM atoms WHERE account_id=? AND topic=?
                     AND (?='' OR kind=?)
                   ORDER BY used_count ASC, quality DESC, RANDOM() LIMIT ?""",
                (account_id, topic, kind or "", kind or "", max(6, count * 4)),
            ))
        relaxed.append((
            """SELECT * FROM atoms WHERE account_id=? AND (?='' OR kind=?)
               ORDER BY used_count ASC, quality DESC, RANDOM() LIMIT ?""",
            (account_id, kind or "", kind or "", max(6, count * 4)),
        ))
        for sql_text, args in relaxed:
            cands = [dict(r) for r in q(sql_text, args)]
            fresh = [c for c in cands if c["id"] not in excl and c["kind"] not in bad_kinds]
            if fresh:
                rows = fresh
                break

    picked = [r for r in rows
              if r["id"] not in excl and r["kind"] not in bad_kinds][:count]
    return picked


def mark_used(atom_ids: list[int]) -> None:
    for aid in atom_ids:
        ex(
            "UPDATE atoms SET used_count=used_count+1, last_used_at=? WHERE id=?",
            (now(), aid),
        )


def library_stats(account_id: int) -> dict[str, Any]:
    rows = q(
        """SELECT kind, COUNT(*) n, AVG(quality) avg_q,
                  SUM(CASE WHEN used_count=0 THEN 1 ELSE 0 END) unused
             FROM atoms WHERE account_id=? GROUP BY kind ORDER BY n DESC""",
        (account_id,),
    )
    by_kind = [dict(r) for r in rows]
    total = sum(r["n"] for r in by_kind)
    unused = sum(r["unused"] for r in by_kind)
    arts = q1(
        """SELECT COUNT(*) n FROM articles a JOIN sources s ON s.id=a.source_id
            WHERE s.account_id=?""",
        (account_id,),
    )
    return {
        "atoms_total": total,
        "atoms_unused": unused,
        "articles": int(arts["n"]) if arts else 0,
        "by_kind": by_kind,
        # At the six-post daily ceiling using roughly three atoms each.
        "runway_days": round(unused / 4.5, 1) if unused else 0,
    }
