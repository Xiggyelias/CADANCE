"""Blog ingestion.

Polls an RSS/Atom feed, pulls the full post body (Blogger puts the whole post
in the feed's description, so one request gets everything — no crawling), and
stores a cleaned plain-text version plus any offers it spots.

Memory notes: feeds get big. balancebodyblueprint's is ~330 KB for 25 items and
126 posts total. We stream to a bounded buffer, parse one page at a time, and
never hold more than one page of items. We also truncate stored article text at
40 KB — nothing downstream needs more than that.
"""
from __future__ import annotations

import hashlib
import html
import pathlib
import re
import time
from typing import Any, Iterator

import httpx

from ..db import ex, jdump, log_event, now, q, q1

MAX_FEED_BYTES = 3 * 1024 * 1024
MAX_TEXT_CHARS = 40_000
PAGE_SIZE = 25

# Subjects an autonomous account must never post about unaided.
#
# This blog carries an "Addiction" section, and the planner cheerfully queued a
# carousel titled "Sex Addiction". Even handled well, these subjects need a
# person deciding tone, framing and whether to post at all — a template engine
# and a bandit optimising for sends are the wrong tools entirely, and getting it
# wrong harms readers who are genuinely struggling.
#
# Articles classified here are still ingested and visible in the dashboard, but
# they are never atomised and never scheduled.
SENSITIVE_MARKERS: tuple[str, ...] = (
    "addiction", "addicted", "substance abuse", "alcoholism", "relapse",
    "eating disorder", "anorexi", "bulimi", "binge eating", "purging",
    "suicide", "self-harm", "self harm", "overdose",
    "drug abuse", "alcohol abuse", "domestic abuse", "child abuse",
    "trauma survivor", "ptsd",
    "sexual dysfunction", "erectile", "libido", "porn",
    "miscarriage", "infertility", "abortion",
    "cancer diagnosis", "chemotherapy", "terminal illness",
    "depression treatment", "antidepressant", "bipolar", "schizophren",
)

# Topic buckets. Order matters — first match wins, so put specific before broad.
TOPIC_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("skincare", ("skincare", "skin care", "moisturiz", "moisturis", "cleanser",
                  "acne", "serum", "retinol", "spf", "sunscreen", "barrier",
                  "face cream", "dry skin", "exfoliat", "dermatolog")),
    ("weight_loss", ("weight loss", "lose weight", "calorie", "fat loss",
                     "metabolism", "appetite", "portion", "slim")),
    ("nutrition", ("breakfast", "dinner", "lunch", "meal prep", "protein",
                   "fiber", "fibre", "blood sugar", "glucose", "recipe",
                   "snack", "hydrat", "nutrient", "diet")),
    ("fitness", ("workout", "warm-up", "warm up", "cool-down", "cool down",
                 "exercise", "training", "strength", "cardio", "stretch",
                 "mobility", "steps", "walk")),
    ("energy", ("fatigue", "energy", "tired", "sleep", "rest", "circadian",
                "burnout", "recovery")),
    ("wellbeing", ("stress", "habit", "routine", "mindful", "wellbeing",
                   "wellness", "mood", "motivation")),
]

OFFER_PATTERNS = [
    # (regex, kind) — picks up the monetisation already on the blog
    (re.compile(r"https?://(?:www\.)?selar\.(?:co|com)/[\w\-/]+", re.I), "digital_product"),
    (re.compile(r"https?://(?:www\.)?amazon\.[a-z.]+/[^\s\"'<>]+", re.I), "affiliate"),
    (re.compile(r"https?://(?:\w+\.)?gumroad\.com/[^\s\"'<>]+", re.I), "digital_product"),
    (re.compile(r"https?://(?:\w+\.)?payhip\.com/[^\s\"'<>]+", re.I), "digital_product"),
]

PRICE_RE = re.compile(r"[$£€]\s?(\d{1,4}(?:[.,]\d{2})?)")


# ── source management ───────────────────────────────────────────────────────
def add_source(account_id: int, url: str, label: str = "", kind: str = "rss") -> int:
    url = normalise_feed_url(url)
    existing = q1("SELECT id FROM sources WHERE account_id=? AND url=?", (account_id, url))
    if existing:
        return int(existing["id"])
    return ex(
        "INSERT INTO sources(account_id,kind,url,label,active,last_polled) VALUES(?,?,?,?,1,0)",
        (account_id, kind, url, label or url),
    )


def normalise_feed_url(url: str) -> str:
    """Turn a human-pasted blog URL into a feed URL where we can guess it."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    low = url.lower()
    if any(k in low for k in ("/feed", "rss", "atom", "?alt=")):
        return url
    if "blogspot.com" in low or "blogger.com" in low:
        return url.rstrip("/") + "/feeds/posts/default?alt=rss"
    if low.rstrip("/").endswith(".com") or low.count("/") <= 3:
        # WordPress and most CMSs answer here; if not, the poll logs a 404 and
        # the dashboard shows it rather than failing silently.
        return url.rstrip("/") + "/feed"
    return url


# ── polling ─────────────────────────────────────────────────────────────────
def poll_source(source: dict[str, Any], *, max_items: int = PAGE_SIZE) -> dict[str, int]:
    """Fetch one page of a feed and store new articles. Returns a small report."""
    import feedparser

    url = source["url"]
    added = skipped = 0
    headers = {
        "user-agent": "Cadence/1.0 (+content scheduler)",
        "accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
    }
    if source.get("etag"):
        headers["if-none-match"] = source["etag"]

    try:
        with httpx.Client(timeout=40.0, follow_redirects=True) as c:
            with c.stream("GET", url, headers=headers) as r:
                if r.status_code == 304:
                    ex("UPDATE sources SET last_polled=?, last_status='304 not modified' WHERE id=?",
                       (now(), source["id"]))
                    return {"added": 0, "skipped": 0, "status": 304}
                r.raise_for_status()
                etag = r.headers.get("etag", "")
                chunks: list[bytes] = []
                total = 0
                for chunk in r.iter_bytes(64 * 1024):
                    total += len(chunk)
                    if total > MAX_FEED_BYTES:
                        break
                    chunks.append(chunk)
                body = b"".join(chunks)
    except Exception as exc:
        ex("UPDATE sources SET last_polled=?, last_status=? WHERE id=?",
           (now(), f"error: {exc}"[:200], source["id"]))
        log_event(f"feed poll failed for {url}: {exc}", level="warn", scope="ingest")
        return {"added": 0, "skipped": 0, "status": 0}

    parsed = feedparser.parse(body)
    del body

    for entry in parsed.entries[:max_items]:
        if _store_entry(source, entry):
            added += 1
        else:
            skipped += 1

    total_reported = 0
    try:
        total_reported = int(parsed.feed.get("opensearch_totalresults", 0) or 0)
    except (ValueError, TypeError):
        pass

    ex(
        "UPDATE sources SET last_polled=?, last_status=?, etag=? WHERE id=?",
        (now(), f"ok: +{added} new, {skipped} known, {total_reported} total", etag, source["id"]),
    )
    log_event(f"polled {url}: +{added} new", scope="ingest", added=added, skipped=skipped)
    return {"added": added, "skipped": skipped, "status": 200, "feed_total": total_reported}


def backfill_source(source: dict[str, Any], max_pages: int = 6) -> int:
    """Walk an archive once, a page at a time, so the planner starts with a
    real library instead of last week's three posts.

    Blogger supports start-index/max-results; WordPress supports ?paged=. We
    try Blogger's form and stop as soon as a page yields nothing new.
    """
    import feedparser

    base = source["url"]
    total_added = 0
    empty_streak = 0
    for page in range(max_pages):
        start = page * PAGE_SIZE + 1
        sep = "&" if "?" in base else "?"
        url = f"{base}{sep}start-index={start}&max-results={PAGE_SIZE}"
        try:
            with httpx.Client(timeout=40.0, follow_redirects=True) as c:
                r = c.get(url, headers={"user-agent": "Cadence/1.0"})
                r.raise_for_status()
                parsed = feedparser.parse(r.content)
        except Exception as exc:
            log_event(f"backfill page {page} failed: {exc}", level="warn", scope="ingest")
            break

        if not parsed.entries:
            break
        page_added = sum(1 for e in parsed.entries if _store_entry(source, e))
        total_added += page_added
        del parsed

        # Page 0 overlaps whatever the regular poll already stored, so it is
        # normally all duplicates. Only stop once two pages in a row are.
        empty_streak = empty_streak + 1 if page_added == 0 else 0
        if empty_streak >= 2:
            break
        time.sleep(1.0)   # be a polite client

    log_event(f"backfill added {total_added} articles", scope="ingest")
    return total_added


def _store_entry(source: dict[str, Any], entry: Any) -> bool:
    guid = (getattr(entry, "id", "") or getattr(entry, "link", "") or "").strip()
    link = (getattr(entry, "link", "") or "").strip()
    title = clean_text(getattr(entry, "title", "") or "").strip()
    if not guid or not title:
        return False

    if q1("SELECT id FROM articles WHERE source_id=? AND guid=?", (source["id"], guid)):
        return False

    raw_html = ""
    if getattr(entry, "content", None):
        raw_html = entry.content[0].get("value", "")
    if not raw_html:
        raw_html = getattr(entry, "summary", "") or getattr(entry, "description", "") or ""

    text = clean_text(
        strip_photo_credits(strip_affiliate_sections(strip_html(raw_html)))
    )[:MAX_TEXT_CHARS]
    hero = extract_hero_image(raw_html)
    products = extract_offers(raw_html)
    labels = [t.get("term", "") for t in (getattr(entry, "tags", None) or []) if t.get("term")]

    published = 0
    for attr in ("published_parsed", "updated_parsed"):
        tm = getattr(entry, attr, None)
        if tm:
            published = int(time.mktime(tm))
            break

    excerpt = text[:400]
    topic = classify_topic(text[:2000], labels, title=title)

    ex(
        """INSERT INTO articles(source_id,guid,url,title,published_at,text,excerpt,
                hero_image_url,labels_json,products_json,topic,word_count,fetched_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (source["id"], guid, link, title, published, text, excerpt, hero,
         jdump(labels), jdump(products), topic, len(text.split()), now()),
    )
    return True


# ── html / text utilities (no lxml — saves ~25 MB resident) ─────────────────
_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style|noscript)\b.*?</\1>", re.S | re.I)
_BLOCK_RE = re.compile(r"</(p|div|h[1-6]|li|br|tr)\s*>", re.I)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    raw = _SCRIPT_RE.sub(" ", raw)
    raw = _BLOCK_RE.sub("\n", raw)
    raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
    raw = _TAG_RE.sub(" ", raw)
    return html.unescape(raw)


# Affiliate blocks read like advice but are product listings. On this blog
# they sit under headings such as "Practical Tools for This Routine" and
# contain lines like "Set of glass meal prep jars with airtight lids" — a noun
# phrase that becomes a nonsense slide. Cutting the section at ingest is far
# more reliable than trying to classify its sentences one by one.
AFFILIATE_SECTION_STARTS = (
    "practical tools", "tools for this", "shop this", "what i use",
    "recommended products", "product picks", "gear i", "my picks",
    "affiliate disclosure", "as an amazon associate",
)
AFFILIATE_SECTION_ENDS = (
    "faq", "frequently asked", "the bottom line", "key takeaway",
    "final thoughts", "in summary", "to sum up", "your first step",
    "when to see", "references",
)


# Stock-photo credits sit at the very top of each post, so they land in the
# excerpt and then on the cover slide: "Photo by Deon Black on Unsplash If you
# have been wondering…". Junk-filtering atoms never caught this, because the
# excerpt is not an atom.
# Case matters in the name part: with a blanket re.I, [A-Z] also matches
# lowercase, and "A photo by itself will not fix your routine" lost its middle.
# Scoped flags keep the keyword case-insensitive and the name capitalised.
CREDIT_RE = re.compile(
    r"(?i:(?:photo|image|picture|illustration)\s+(?:by|from)\s+)"
    r"(?-i:[A-Z][\w.'\u2019-]*(?:\s+[A-Z][\w.'\u2019-]*)?)"     # Firstname Lastname
    r"(?:(?i:\s+(?:on|via)\s+)(?-i:[A-Z][\w.-]*))?"             # "on Unsplash"
    r"\s*"
)
CREDIT_LABEL_RE = re.compile(
    r"(?:photo|image)\s*credits?\s*[:–-]\s*[^\n.]{0,80}", re.I
)


def strip_photo_credits(text: str) -> str:
    cleaned = CREDIT_LABEL_RE.sub(" ", text)
    cleaned = CREDIT_RE.sub(" ", cleaned)
    # Also drop any line that is nothing but a credit.
    kept = [
        line for line in cleaned.split("\n")
        if not re.match(r"^\s*(photo|image|credit)\b.{0,70}$", line.strip(), re.I)
    ]
    return "\n".join(kept)


def strip_affiliate_sections(text: str) -> str:
    """Drop affiliate product blocks, keeping the editorial around them."""
    lines = text.split("\n")
    out: list[str] = []
    skipping = False
    skipped = 0

    for line in lines:
        probe = line.strip().lower()[:60]
        if not skipping and probe and any(m in probe for m in AFFILIATE_SECTION_STARTS):
            skipping = True
            skipped += 1
            continue
        if skipping:
            # Resume at the next real section heading, or after the block runs
            # long enough that we have clearly left it.
            if probe and any(m in probe for m in AFFILIATE_SECTION_ENDS):
                skipping = False
                out.append(line)
                continue
            skipped += 1
            if skipped > 40:
                skipping = False
            continue
        out.append(line)

    return "\n".join(out)


def clean_text(s: str) -> str:
    s = s.replace(" ", " ").replace("​", "")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def extract_hero_image(raw_html: str) -> str:
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', raw_html or "", re.I)
    return m.group(1) if m else ""


def extract_offers(raw_html: str) -> list[dict[str, Any]]:
    """Find the things the post is already selling, with prices where stated.

    This is what lets Cadence put the *right* offer in a caption instead of a
    generic 'link in bio'.
    """
    found: dict[str, dict[str, Any]] = {}
    text = raw_html or ""
    for pattern, kind in OFFER_PATTERNS:
        for match in pattern.finditer(text):
            url = match.group(0).rstrip('.,);"\'')
            if url in found:
                continue
            storefront = bool(re.search(r"/m/|/store|/shop", url, re.I))
            found[url] = {
                "url": url,
                "kind": "storefront" if storefront else kind,
                "price": 0.0 if storefront else _nearest_price(text, match.start()),
                "label": "All guides" if storefront else _product_label(text, match.start()),
            }
    return list(found.values())[:12]


# Words that mean a phrase is a button, not a product.
_CTA_WORDS = {
    "start", "get", "buy", "see", "shop", "click", "compare", "download",
    "grab", "join", "read", "learn", "check", "order", "the plan", "here",
    "now", "guide", "options", "amazon", "current", "all", "more",
}

# Two to five capitalised words, allowing lowercase joiners — the shape a
# product name takes ("The Clear Skin Reset", "Daily Energy Architecture").
_TITLECASE_RE = re.compile(
    r"\b([A-Z][a-z]{2,}(?:\s+(?:of|the|and|for|to|a|&)\s+|\s+)"
    r"(?:[A-Z][a-z]{2,}(?:\s+(?:of|the|and|for|to|a|&)\s+|\s+)?){1,4})"
)


def _product_label(text: str, pos: int) -> str:
    """Recover the product's actual name from the copy around its link.

    Anchor text is unreliable here — storefront CTAs say things like
    "Start the plan — $12.99" or "See how it puts it to work →", none of which
    name the product. So we look for a title-cased phrase in the surrounding
    window first, and only fall back to anchor text.
    """
    window = clean_text(html.unescape(text[max(0, pos - 700) : pos + 300]))

    best = ""
    for m in _TITLECASE_RE.finditer(window):
        phrase = m.group(1).strip(" -–—:·")
        words = phrase.split()
        if not (2 <= len(words) <= 5):
            continue
        if words[0].lower() in _CTA_WORDS:
            continue
        if sum(w.lower() in _CTA_WORDS for w in words) > 1:
            continue
        if len(phrase) > len(best):
            best = phrase
    if best:
        return best[:80]

    anchor = _nearby_anchor_text(text, pos)
    cleaned = re.sub(r"\s*[—–-]\s*\$?\d+(?:[.,]\d{2})?\s*$", "", anchor)
    cleaned = cleaned.strip(" →›»-–—·").strip()
    if cleaned and cleaned.split()[0].lower() not in _CTA_WORDS:
        return cleaned[:80]
    return cleaned[:80] or anchor[:80]


def _nearest_price(text: str, pos: int) -> float:
    """The price physically closest to this link.

    A post that sells two guides has both prices on the page, so taking the
    first match in a wide window attaches the wrong number to one of them —
    and a wrong price in a caption is worse than no price.
    """
    window_start = max(0, pos - 600)
    window = text[window_start : pos + 400]
    rel = pos - window_start

    best: tuple[int, float] | None = None
    for m in PRICE_RE.finditer(window):
        try:
            value = float(m.group(1).replace(",", "."))
        except ValueError:
            continue
        if not (0.5 <= value <= 2000):
            continue
        distance = abs(m.start() - rel)
        if best is None or distance < best[0]:
            best = (distance, value)
    return best[1] if best else 0.0


def _nearby_anchor_text(text: str, pos: int) -> str:
    """Grab the anchor text wrapping a link."""
    tail = text[pos : pos + 600]
    m = re.search(r">\s*([^<>]{3,80}?)\s*</a>", tail)
    if m:
        return clean_text(html.unescape(m.group(1)))[:80]
    return ""


def is_sensitive(body: str, labels: list[str] | None = None,
                 title: str = "") -> bool:
    """Is this article about something a bot should not post about?

    A marker in the title or a tag is decisive — that is what the piece is
    *about*. In the body alone we require two distinct markers, because a
    single passing mention does not make an article sensitive: a healthy-eating
    post that references binge eating once is still a healthy-eating post, and
    treating it otherwise quietly deletes good content from the library.
    """
    head = f"{title} {' '.join(labels or [])}".lower()
    if any(marker in head for marker in SENSITIVE_MARKERS):
        return True

    low = body.lower()
    return sum(1 for marker in SENSITIVE_MARKERS if marker in low) >= 2


def classify_topic(blob: str, labels: list[str] | None = None,
                   title: str = "") -> str:
    # Checked before anything else: a post about addiction is not a "wellbeing"
    # post with some unusual words in it.
    if is_sensitive(blob, labels, title=title):
        return "sensitive"

    hay = (blob + " " + " ".join(labels or []) + " " + title).lower()
    best, best_hits = "general", 0
    for topic, keys in TOPIC_RULES:
        hits = sum(hay.count(k) for k in keys)
        if hits > best_hits:
            best, best_hits = topic, hits
    return best if best_hits else "general"


def fingerprint(text: str) -> str:
    """Stable hash of the meaningful words, used to stop the same idea being
    posted twice under different wording."""
    words = re.findall(r"[a-z]{4,}", text.lower())
    core = " ".join(sorted(set(words))[:18])
    return hashlib.sha1(core.encode()).hexdigest()[:16]


# ── orchestration ───────────────────────────────────────────────────────────
def poll_all(account_id: int | None = None) -> dict[str, int]:
    sql = "SELECT * FROM sources WHERE active=1"
    params: tuple[Any, ...] = ()
    if account_id is not None:
        sql += " AND account_id=?"
        params = (account_id,)
    report = {"added": 0, "sources": 0}
    for src in q(sql, params):
        res = poll_source(dict(src))
        report["added"] += res.get("added", 0)
        report["sources"] += 1
    return report


def iter_unatomised(account_id: int, limit: int = 8) -> Iterator[dict[str, Any]]:
    """Articles with no atoms yet, oldest content first so the library fills
    evenly rather than over-indexing on this week."""
    rows = q(
        """SELECT a.* FROM articles a
             JOIN sources s ON s.id = a.source_id
            WHERE s.account_id = ?
              AND a.topic != 'sensitive'
              AND NOT EXISTS (SELECT 1 FROM atoms t WHERE t.article_id = a.id)
            ORDER BY a.word_count DESC
            LIMIT ?""",
        (account_id, limit),
    )
    for r in rows:
        yield dict(r)


# ── deep product / book catalog discovery ───────────────────────────────────
_SELAR_ROW_RE = re.compile(
    r'"([a-z0-9]{8,14})","([^"]{4,140})","\$(\d+(?:\.\d{1,2})?)"'
)
_SELAR_CARD_RE = re.compile(
    r'href="/([a-z0-9]{8,14})".*?alt="([^"]{4,140})".*?\$(\d+(?:\.\d{1,2})?)',
    re.S,
)


def parse_selar_storefront(raw_html: str, base_url: str = "https://selar.com") -> list[dict[str, Any]]:
    """Extract all digital products from a Selar storefront page HTML."""
    from .brand import infer_product_topics

    found: dict[str, dict[str, Any]] = {}
    root = base_url.rstrip("/")

    for slug, label, price_s in _SELAR_CARD_RE.findall(raw_html or ""):
        if slug in ("register", "dashboard", "products"):
            continue
        title = clean_text(html.unescape(label))
        url = f"{root}/{slug}"
        found[url] = {
            "url": url,
            "kind": "digital_product",
            "price": float(price_s),
            "label": title[:90],
            "topics": infer_product_topics(title, "", url) or ["general"],
            "source": "selar_storefront",
        }

    for slug, label, price_s in _SELAR_ROW_RE.findall(raw_html or ""):
        url = f"{root}/{slug}"
        title = clean_text(html.unescape(label))
        if url not in found:
            found[url] = {
                "url": url,
                "kind": "digital_product",
                "price": float(price_s),
                "label": title[:90],
                "topics": infer_product_topics(title, "", url) or ["general"],
                "source": "selar_storefront",
            }

    return list(found.values())


def fetch_selar_product_meta(url: str) -> dict[str, Any] | None:
    """Resolve real title, price, and description from a Selar product page."""
    from .brand import infer_product_topics

    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as c:
            r = c.get(url, headers={"user-agent": "Mozilla/5.0"})
            r.raise_for_status()
            raw = r.text
    except Exception:
        return None

    title_m = re.search(
        r'<meta[^>]+property=["\']og:title["\'][^>]+(?:content="([^"]+)"|content=\'([^\']+)\')',
        raw, re.I,
    )
    desc_m = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+(?:content="([^"]+)"|content=\'([^\']+)\')',
        raw, re.I,
    )
    raw_title = (title_m.group(1) or title_m.group(2)) if title_m else ""
    raw_desc = (desc_m.group(1) or desc_m.group(2)) if desc_m else ""
    title = clean_text(html.unescape(raw_title)) if raw_title else ""
    title = re.sub(r"^Buy\s+", "", title)
    title = re.sub(r"\s+by\s+.*$", "", title).strip()
    desc = clean_text(html.unescape(raw_desc)) if raw_desc else ""
    price = 0.0
    pm = re.search(r'"(\$\d+(?:\.\d{1,2})?)"', raw)
    if pm:
        price = float(pm.group(1).lstrip("$"))
    else:
        pm2 = re.search(r"\$(\d+\.\d{2})", raw)
        if pm2:
            price = float(pm2.group(1))
    if not title:
        return None
    return {
        "url": url,
        "kind": "digital_product",
        "price": price,
        "label": title[:90],
        "description": desc[:320],
        "topics": infer_product_topics(title, desc, url) or ["general"],
        "image": extract_product_cover(raw),
        "source": "selar_product",
    }


_COVER_META = (
    "og:image:secure_url", "og:image", "twitter:image", "twitter:image:src",
)


def extract_product_cover(raw_html: str) -> str:
    """The product's own cover artwork URL from a storefront page.

    Reels promote a specific book, so the frame that names it should show that
    book — not a generic graphic. Selar publishes the real cover as og:image.
    """
    for prop in _COVER_META:
        m = re.search(
            r'<meta[^>]+(?:property|name)=["\']' + re.escape(prop) +
            r'["\'][^>]+content=["\']([^"\']+)["\']',
            raw_html, re.I,
        )
        if m:
            url = html.unescape(m.group(1)).strip()
            if url.startswith("http"):
                return url
    return ""


def cache_product_cover(url: str, slug: str = "") -> str:
    """Download a cover once and return its local path ('' on failure).

    Cached under the media dir so the renderer can composite real artwork
    without fetching during a render.
    """
    from ..config import settings

    if not url:
        return ""
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    covers = settings().media_path / "covers"
    try:
        covers.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    safe_slug = re.sub(r"[^A-Za-z0-9_-]+", "", str(slug or ""))[:24]
    dest = covers / f"{safe_slug or 'book'}_{key}.jpg"
    if dest.exists() and dest.stat().st_size > 1024:
        return str(dest)
    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as c:
            r = c.get(url, headers={"user-agent": "Mozilla/5.0"})
            r.raise_for_status()
            blob = r.content
        if len(blob) < 1024:
            return ""
        dest.write_bytes(blob)
    except Exception as exc:
        log_event(f"book cover download failed ({url[:60]}): {exc}",
                  level="warn", scope="catalog")
        return ""
    return str(dest)


def _blog_root_from_source(url: str) -> str:
    m = re.match(r"^(https?://[^/]+)", (url or "").strip())
    return m.group(1) if m else ""


def discover_catalog(account_id: int) -> list[dict[str, Any]]:
    """Discover all books/digital guides across articles, static blog pages,
    and linked storefronts (Selar / Gumroad / Payhip).

    Unlike the earlier v1 logic, product topics are ALWAYS inferred from the
    product's own title & description rather than whichever blog article
    happened to embed the link.
    """
    from .brand import infer_product_topics
    from ..db import jload

    products_by_url: dict[str, dict[str, Any]] = {}
    storefronts: set[str] = set()

    def _merge(p: dict[str, Any]) -> None:
        url = (p.get("url") or "").strip()
        if not url:
            return
        kind = p.get("kind", "")
        if kind == "storefront" and "selar." in url.lower():
            storefronts.add(url)
            return
        if kind != "digital_product":
            return
        label = clean_text(p.get("label") or "")
        desc = clean_text(p.get("description") or "")
        price = float(p.get("price") or 0.0)
        existing = products_by_url.get(url)
        if existing:
            if price > 0 and not existing.get("price"):
                existing["price"] = price
            if len(label) > len(existing.get("label", "")) and "mistake" not in label.lower():
                existing["label"] = label[:90]
            if desc and not existing.get("description"):
                existing["description"] = desc[:320]
            if p.get("image") and not existing.get("image"):
                existing["image"] = str(p["image"])
            existing["topics"] = infer_product_topics(
                existing["label"], existing.get("description", ""), url
            ) or existing.get("topics") or ["general"]
        else:
            products_by_url[url] = {
                "url": url,
                "kind": "digital_product",
                "price": price,
                "label": label[:90] or "Digital Guide",
                "description": desc[:320],
                "image": str(p.get("image") or ""),
                "topics": infer_product_topics(label, desc, url) or ["general"],
            }

    # 1. Offers already detected inside blog articles.
    for row in q(
        """SELECT products_json FROM articles a JOIN sources s ON s.id=a.source_id
            WHERE s.account_id=?""",
        (account_id,),
    ):
        for p in jload(row["products_json"], []):
            _merge(p)

    # 2. Check Blogger static pages (e.g. Digital Guides & Blueprints).
    for src in q("SELECT url FROM sources WHERE account_id=?", (account_id,)):
        root = _blog_root_from_source(src["url"])
        if not root or ("blogspot.com" not in root and "blogger.com" not in root):
            continue
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True) as c:
                r = c.get(f"{root}/feeds/pages/default?alt=json&max-results=50",
                          headers={"user-agent": "Cadence/1.0"})
                if r.status_code == 200:
                    data = r.json()
                    for entry in data.get("feed", {}).get("entry", []):
                        raw = (entry.get("content") or entry.get("summary") or {}).get("$t", "")
                        for p in extract_offers(raw):
                            _merge(p)
        except Exception:
            continue

    # 3. Crawl detected Selar storefronts so ALL books on the storefront are found.
    for sf_url in sorted(storefronts):
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as c:
                r = c.get(sf_url, headers={"user-agent": "Mozilla/5.0"})
                if r.status_code == 200:
                    for p in parse_selar_storefront(r.text):
                        _merge(p)
        except Exception:
            continue

    # 4. Enrich any Selar product missing a clean title, price, or description.
    for url, p in list(products_by_url.items()):
        if "selar." in url.lower() and (not p.get("price") or not p.get("description") or len(p.get("label", "")) < 26):
            meta = fetch_selar_product_meta(url)
            if meta:
                products_by_url[url] = {**p, **meta}

    # Prefer Selar storefront versions when Gumroad & Selar carry the same book,
    # keeping both if they have distinct titles.
    out = list(products_by_url.values())
    out.sort(key=lambda x: (-float(x.get("price") or 0), x.get("label", "")))
    return out[:12]


def sync_account_catalog(account_id: int, blog_url: str = "") -> dict[str, Any]:
    """Discover blog & storefront products, save onto brand, and wire links/DM rules."""
    from ..db import jdump, jload, q1
    from ..funnel import links as flinks
    from ..growth import dm
    from .brand import Brand

    acct_row = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acct_row:
        return {"products": [], "links_made": 0, "rules_made": 0, "posts_updated": 0}
    acct = dict(acct_row)
    products = discover_catalog(account_id)
    brand = Brand.from_json(jload(acct.get("brand_json"), {}))
    brand.handle = acct["handle"]
    if blog_url:
        root = _blog_root_from_source(blog_url)
        brand.blog_url = (root + "/") if root else blog_url
    elif not brand.blog_url or "/feeds/" in brand.blog_url:
        src = q1("SELECT url FROM sources WHERE account_id=? ORDER BY id LIMIT 1", (account_id,))
        raw_src = (src["url"] if src and src["url"] else brand.blog_url)
        if raw_src:
            root = _blog_root_from_source(raw_src)
            brand.blog_url = (root + "/") if root else str(raw_src)
    if products:
        brand.products = products[:8]
    # Resolve each book's real cover artwork once and cache it locally, so the
    # frame that names a book can actually show that book.
    covers = 0
    for prod in brand.products:
        if prod.get("cover_path") and pathlib.Path(str(prod["cover_path"])).exists():
            continue
        img = str(prod.get("image") or "")
        if not img:
            meta = fetch_selar_product_meta(str(prod.get("url") or ""))
            img = str((meta or {}).get("image") or "")
            if img:
                prod["image"] = img
        if not img:
            continue
        local = cache_product_cover(img, slug=str(prod.get("label") or "")[:24])
        if local:
            prod["cover_path"] = local
            covers += 1
    if covers:
        log_event(f"cached {covers} real book cover(s) from the storefront",
                  scope="catalog", account_id=account_id)
    ex("UPDATE accounts SET brand_json=? WHERE id=?", (jdump(brand.to_json()), account_id))

    links_made = 0
    rules_made = 0
    if products:
        links_made = flinks.ensure_default_links(account_id, brand)
        rules_made = dm.ensure_rules_for_brand(account_id, brand)

    posts_updated = 0
    for prow in q(
        "SELECT id, topic, cta_keyword FROM posts WHERE account_id=? AND status IN ('planned','ready','awaiting_approval')",
        (account_id,),
    ):
        prod = brand.product_for_topic(prow["topic"])
        new_kw = (dm.keyword_from_label(prod["label"]) if prod else "") or dm.TOPIC_KEYWORD.get(prow["topic"], "GUIDE")
        if new_kw and new_kw != prow["cta_keyword"]:
            ex("UPDATE posts SET cta_keyword=? WHERE id=?", (new_kw, prow["id"]))
            posts_updated += 1

    return {
        "products": brand.products,
        "links_made": links_made,
        "rules_made": rules_made,
        "posts_updated": posts_updated,
    }
