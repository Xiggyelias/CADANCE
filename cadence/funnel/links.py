"""Trackable links and the hosted link-in-bio page.

Instagram gives you exactly one clickable URL on a profile. That single link is
the whole funnel, and almost nobody measures it. Cadence hosts its own:

    /b/<handle>        the bio page — one page you paste into Instagram once
    /l/<slug>          a trackable redirect, 302 to the real destination
    /c/<token>         the conversion webhook your storefront calls on a sale

Because every outbound click passes through /l/, each one is attributable to
the post, Story or DM that produced it. That is what closes the loop: the
learner in strategy.py reads `conversions` and starts favouring the content
that actually sells, instead of the content that merely gets likes.

Privacy: a click stores a salted daily hash of IP+UA for de-duplication only.
It is not reversible to a person, it rotates every 24 h, and no raw IP, no
cookie and no third-party pixel is written anywhere.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import string
from typing import Any
from urllib.parse import urlencode, urlparse, urlunparse

from ..config import settings
from ..db import ex, log_event, now, q, q1

ALPHABET = string.ascii_lowercase + string.digits
SLUG_LEN = 7


def make_slug(n: int = SLUG_LEN) -> str:
    while True:
        slug = "".join(secrets.choice(ALPHABET) for _ in range(n))
        if not q1("SELECT 1 FROM links WHERE slug=?", (slug,)):
            return slug


def slugify(text: str, max_len: int = 24) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:max_len]
    return base or make_slug()


def create_link(
    account_id: int,
    target_url: str,
    *,
    label: str = "",
    product: str = "",
    price: float = 0.0,
    post_id: int | None = None,
    in_bio: bool = False,
    bio_order: int = 0,
    slug: str | None = None,
) -> dict[str, Any]:
    if not target_url.startswith(("http://", "https://")):
        target_url = "https://" + target_url

    chosen = slug or make_slug()
    if q1("SELECT 1 FROM links WHERE slug=?", (chosen,)):
        chosen = make_slug()

    link_id = ex(
        """INSERT INTO links(account_id,slug,target_url,label,product,price,
               post_id,in_bio,bio_order,created_at)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (account_id, chosen, target_url, label, product, price,
         post_id, 1 if in_bio else 0, bio_order, now()),
    )
    return {"id": link_id, "slug": chosen, "url": short_url(chosen),
            "target_url": target_url, "label": label}


def short_url(slug: str) -> str:
    return f"{settings().public_url.rstrip('/')}/l/{slug}"


def bio_url(handle: str) -> str:
    return f"{settings().public_url.rstrip('/')}/b/{handle.lstrip('@')}"


def with_utm(url: str, *, source: str = "instagram", medium: str = "social",
             campaign: str = "", content: str = "") -> str:
    """Tag the destination so the blog's own analytics agree with ours."""
    parsed = urlparse(url)
    params = {
        "utm_source": source,
        "utm_medium": medium,
    }
    if campaign:
        params["utm_campaign"] = campaign
    if content:
        params["utm_content"] = content
    query = "&".join(filter(None, [parsed.query, urlencode(params)]))
    return urlunparse(parsed._replace(query=query))


# ── click recording ─────────────────────────────────────────────────────────
def _visitor_hash(ip: str, ua: str) -> str:
    """Salted, day-rotating, truncated. For de-duplication, not identity."""
    day = now() // 86400
    salt = settings().secret_key or "cadence-local"
    msg = f"{day}|{ip}|{ua[:120]}".encode()
    return hmac.new(salt.encode(), msg, hashlib.sha256).hexdigest()[:16]


def record_click(slug: str, *, ip: str = "", ua: str = "", referrer: str = "",
                 source: str = "", ad_id: int | None = None,
                 fbclid: str = "", fbp: str = "") -> dict[str, Any] | None:
    row = q1("SELECT * FROM links WHERE slug=?", (slug,))
    if not row:
        return None
    link = dict(row)

    visitor = _visitor_hash(ip, ua)
    recent = q1(
        "SELECT 1 FROM clicks WHERE link_id=? AND visitor=? AND ts > ?",
        (link["id"], visitor, now() - 1800),
    )
    if not recent:
        ex(
            """INSERT INTO clicks(link_id,ts,visitor,referrer,source,ad_id,fbclid,fbp)
               VALUES(?,?,?,?,?,?,?,?)""",
            (link["id"], now(), visitor, referrer[:200], source[:40],
             ad_id, (fbclid or "")[:120], (fbp or "")[:120]),
        )
        ex("UPDATE links SET clicks = clicks + 1 WHERE id=?", (link["id"],))

    dest = with_utm(
        link["target_url"],
        campaign=link.get("product") or "cadence",
        content=f"post{link['post_id']}" if link.get("post_id") else slug,
    )
    return {**link, "destination": dest}


# ── conversions ─────────────────────────────────────────────────────────────
def conversion_token(account_id: int) -> str:
    """A per-account token your storefront posts sales to. Derived, not stored,
    so it survives a database restore and can be rotated with the secret."""
    salt = settings().secret_key or "cadence-local"
    return hmac.new(salt.encode(), f"conv:{account_id}".encode(),
                    hashlib.sha256).hexdigest()[:24]


def account_for_token(token: str) -> int | None:
    for row in q("SELECT id FROM accounts"):
        if hmac.compare_digest(conversion_token(int(row["id"])), token):
            return int(row["id"])
    return None


def record_conversion(
    account_id: int,
    *,
    value: float,
    currency: str = "USD",
    product: str = "",
    external_ref: str = "",
    slug: str = "",
    post_id: int | None = None,
    ad_id: int | None = None,
    event_id: str = "",
    fbclid: str = "",
    fbp: str = "",
    email: str = "",
) -> dict[str, Any]:
    """Attribute a sale to link/post/ad and mirror Purchase to Meta CAPI."""
    link_id = None
    if slug:
        row = q1("SELECT id, post_id FROM links WHERE slug=?", (slug,))
        if row:
            link_id = int(row["id"])
            post_id = post_id or row["post_id"]

    if link_id is None and product:
        row = q1(
            """SELECT l.id, l.post_id, c.ad_id, c.fbclid, c.fbp FROM clicks c
                 JOIN links l ON l.id = c.link_id
                WHERE l.account_id=? AND l.product=? AND c.ts > ?
                ORDER BY c.ts DESC LIMIT 1""",
            (account_id, product, now() - 7 * 86400),
        )
        if row:
            link_id = int(row["id"])
            post_id = post_id or row["post_id"]
            if ad_id is None and row["ad_id"] is not None:
                ad_id = int(row["ad_id"])
            fbclid = fbclid or (row["fbclid"] or "")
            fbp = fbp or (row["fbp"] or "")
    elif link_id is not None and ad_id is None:
        crow = q1(
            "SELECT ad_id, fbclid, fbp FROM clicks WHERE link_id=? AND ts > ? ORDER BY ts DESC LIMIT 1",
            (link_id, now() - 7 * 86400),
        )
        if crow:
            if crow["ad_id"] is not None:
                ad_id = int(crow["ad_id"])
            fbclid = fbclid or (crow["fbclid"] or "")
            fbp = fbp or (crow["fbp"] or "")

    ref = external_ref or f"auto-{now()}-{secrets.token_hex(4)}"
    eid = event_id or f"cad_purchase_{ref}"
    try:
        conv_id = ex(
            """INSERT INTO conversions(account_id,link_id,post_id,value,currency,
                   product,external_ref,ts,ad_id,event_id)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (account_id, link_id, post_id, value, currency, product, ref, now(), ad_id, eid),
        )
    except Exception:
        existing = q1("SELECT id FROM conversions WHERE external_ref=?", (ref,))
        return {"id": existing["id"] if existing else 0, "duplicate": True}

    # Mirror Purchase to Meta Conversions API if ad tracking is configured
    try:
        has_ad = q1("SELECT id FROM ad_accounts WHERE account_id=?", (account_id,))
        if has_ad or settings().meta_pixel_id:
            from ..ads.optimizer import dispatch_capi_event

            ud: dict[str, Any] = {}
            if email:
                ud["email"] = email
            if fbclid:
                ud["fbc"] = f"fb.1.{now()}.{fbclid}"
            if fbp:
                ud["fbp"] = fbp
            dispatch_capi_event(
                account_id,
                event_name="Purchase",
                event_id=eid,
                value=value,
                currency=currency,
                ad_id=ad_id,
                user_data=ud,
                custom_data={"content_name": product, "content_type": "product"},
            )
    except Exception:
        pass

    log_event(
        f"conversion: {currency} {value:.2f} on {product or 'unknown product'}",
        scope="funnel", account_id=account_id, post_id=post_id, link_id=link_id,
    )
    return {"id": conv_id, "link_id": link_id, "post_id": post_id,
            "ad_id": ad_id, "event_id": eid, "duplicate": False}


# ── reporting ───────────────────────────────────────────────────────────────
def link_stats(account_id: int) -> list[dict[str, Any]]:
    rows = q(
        """SELECT l.*,
                  (SELECT COUNT(*) FROM clicks c WHERE c.link_id=l.id
                     AND c.ts > ?) AS clicks_7d,
                  (SELECT COALESCE(SUM(v.value),0) FROM conversions v
                     WHERE v.link_id=l.id) AS revenue,
                  (SELECT COUNT(*) FROM conversions v WHERE v.link_id=l.id) AS sales
             FROM links l WHERE l.account_id=?
            ORDER BY l.in_bio DESC, l.bio_order ASC, l.clicks DESC""",
        (now() - 7 * 86400, account_id),
    )
    out = []
    for r in rows:
        d = dict(r)
        d["short_url"] = short_url(d["slug"])
        d["cvr"] = round(d["sales"] / d["clicks"] * 100, 1) if d["clicks"] else 0.0
        out.append(d)
    return out


def bio_links(account_id: int) -> list[dict[str, Any]]:
    rows = q(
        """SELECT * FROM links WHERE account_id=? AND in_bio=1
            ORDER BY bio_order ASC, id ASC""",
        (account_id,),
    )
    return [{**dict(r), "short_url": short_url(r["slug"])} for r in rows]


def revenue_summary(account_id: int, days: int = 30) -> dict[str, Any]:
    since = now() - days * 86400
    rev = q1(
        """SELECT COALESCE(SUM(value),0) total, COUNT(*) n
             FROM conversions WHERE account_id=? AND ts > ?""",
        (account_id, since),
    )
    clicks = q1(
        """SELECT COUNT(*) n FROM clicks c JOIN links l ON l.id=c.link_id
            WHERE l.account_id=? AND c.ts > ?""",
        (account_id, since),
    )
    n_clicks = int(clicks["n"]) if clicks else 0
    n_sales = int(rev["n"]) if rev else 0
    return {
        "revenue": round(float(rev["total"]) if rev else 0.0, 2),
        "sales": n_sales,
        "clicks": n_clicks,
        "cvr": round(n_sales / n_clicks * 100, 2) if n_clicks else 0.0,
        "days": days,
    }


def top_earning_posts(account_id: int, limit: int = 5) -> list[dict[str, Any]]:
    rows = q(
        """SELECT p.id, p.title, p.format, p.topic, p.permalink,
                  COALESCE(SUM(v.value),0) AS revenue, COUNT(v.id) AS sales
             FROM posts p JOIN conversions v ON v.post_id = p.id
            WHERE p.account_id=?
            GROUP BY p.id ORDER BY revenue DESC LIMIT ?""",
        (account_id, limit),
    )
    return [dict(r) for r in rows]


def ensure_default_links(account_id: int, brand) -> int:
    """Seed bio links from the products detected on the blog & storefront.

    Also repairs stale scraped labels/prices on existing links matching the
    same target_url so product-to-DM-rule matching always stays aligned.
    """
    created = 0
    for i, product in enumerate(getattr(brand, "products", []) or []):
        url = product.get("url")
        if not url:
            continue
        label = product.get("label") or f"Guide {i+1}"
        price = float(product.get("price") or 0)
        existing = q1(
            "SELECT id, label, product, price FROM links WHERE account_id=? AND target_url=?",
            (account_id, url),
        )
        if existing:
            if (label and existing["product"] != label) or (price and float(existing["price"] or 0) != price):
                ex(
                    "UPDATE links SET label=?, product=?, price=? WHERE id=?",
                    (label, label, price, existing["id"]),
                )
            continue
        create_link(
            account_id, url,
            label=label,
            product=label,
            price=price,
            in_bio=True, bio_order=i,
        )
        created += 1
    return created


# ── the always-newest blog link ─────────────────────────────────────────────
#
# Instagram gives a Story one link sticker and a profile one bio URL, and both
# are pasted in by hand. Nobody re-pastes them every time the blog publishes,
# so in practice they rot: the sticker keeps pointing at whatever was new in
# March. The fix is a *stable slug with a moving target* — paste
# `/l/<slug>` into the sticker once, and the ingest job repoints it at the
# newest article each time the feed brings one in. The owner never touches it
# again, and because it is an ordinary tracked link every tap is still
# attributable to the Story that produced it.

LATEST_META_KEY = "latest_link:{account_id}"
LATEST_BIO_ORDER = -1       # sorts above the guides on the bio page


def _latest_meta_key(account_id: int) -> str:
    return LATEST_META_KEY.format(account_id=account_id)


def latest_article(account_id: int) -> dict[str, Any] | None:
    """The newest article from any of this account's sources."""
    row = q1(
        """SELECT a.id, a.url, a.title, a.excerpt, a.hero_image_url,
                  a.published_at, a.fetched_at
             FROM articles a JOIN sources s ON s.id = a.source_id
            WHERE s.account_id = ?
            ORDER BY COALESCE(NULLIF(a.published_at, 0), a.fetched_at) DESC,
                     a.id DESC
            LIMIT 1""",
        (account_id,),
    )
    return dict(row) if row else None


def latest_link(account_id: int) -> dict[str, Any] | None:
    """The stable link whose target follows the newest post, if one exists."""
    row = q1("SELECT value FROM meta WHERE key=?", (_latest_meta_key(account_id),))
    if not row or not row["value"]:
        return None
    link = q1(
        "SELECT * FROM links WHERE slug=? AND account_id=?",
        (str(row["value"]), account_id),
    )
    if not link:
        # The link was deleted from the dashboard. Forget the pointer rather
        # than resurrecting something the owner removed on purpose.
        ex("DELETE FROM meta WHERE key=?", (_latest_meta_key(account_id),))
        return None
    return {**dict(link), "short_url": short_url(link["slug"])}


def _preferred_latest_slug(account_id: int) -> str:
    """A slug worth typing. `latest` if free, else `latest-<id>`."""
    for candidate in ("latest", f"latest-{account_id}"):
        if not q1("SELECT 1 FROM links WHERE slug=?", (candidate,)):
            return candidate
    return make_slug()


def point_latest_link(
    account_id: int, *, url: str, title: str = ""
) -> dict[str, Any]:
    """Create or repoint the always-newest link. Returns the link.

    The slug never changes once created — that is the whole point, since it is
    pasted into a Story sticker and a bio by hand. Only the destination moves.
    """
    label = (title or "Latest from the blog").strip()[:120]
    existing = latest_link(account_id)
    if existing:
        if existing["target_url"] != url or existing["label"] != label:
            ex(
                "UPDATE links SET target_url=?, label=?, in_bio=1, bio_order=? WHERE id=?",
                (url, label, LATEST_BIO_ORDER, existing["id"]),
            )
            log_event(
                f"latest-post link /l/{existing['slug']} now points at {label!r}",
                scope="funnel", account_id=account_id, url=url,
            )
        return {**existing, "target_url": url, "label": label}

    created = create_link(
        account_id, url,
        label=label,
        slug=_preferred_latest_slug(account_id),
        in_bio=True, bio_order=LATEST_BIO_ORDER,
    )
    ex(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        (_latest_meta_key(account_id), created["slug"]),
    )
    log_event(
        f"created the always-newest link /l/{created['slug']} — paste it into "
        "the Story sticker and the bio once; it follows the blog from now on",
        scope="funnel", account_id=account_id, url=url,
    )
    return created


def _book_meta(label: str) -> tuple[str, list[str]]:
    """Return a clean category badge and two concrete reader outcomes per guide."""
    low = (label or "").lower()
    if any(w in low for w in ("lifetime", "access", "bundle", "vault", "all")):
        return "COMPLETE COLLECTION", [
            "Unlock the core frameworks in one instant digital package",
            "Built for busy schedules — practical PDF checklists you keep forever",
        ]
    if any(w in low for w in ("skin", "acne", "reset")):
        return "SKINCARE", [
            "Calm barrier-first AM & PM routines without harsh 10-step clutter",
            "Ingredient pairing & trigger checklists for sensitive, acne-prone skin",
        ]
    if any(w in low for w in ("fat loss", "workout", "blueprint")):
        return "FAT LOSS & FITNESS", [
            "Structured 30-day home workout & step plan with zero guesswork",
            "Sustainable calorie-smart meal framework without crash dieting",
        ]
    if any(w in low for w in ("sleep", "energy architecture", "habit mastery")):
        return "SLEEP & ENERGY", [
            "Morning light, caffeine timing & nervous-system reset habits",
            "Eliminate the 3 PM focus slump with simple daily recovery rules",
        ]
    if any(w in low for w in ("metabolism", "balance")):
        return "METABOLISM", [
            "Practical metabolic habits for steadier energy and body composition",
            "Simple movement, protein & recovery targets that actually stick",
        ]
    if any(w in low for w in ("clean eating", "meal prep", "playbook")):
        return "NUTRITION & PREP", [
            "15-minute weekday meal prep templates for busy professionals",
            "Label-reading & hidden sugar swaps made simple at the grocery store",
        ]
    return "DIGITAL GUIDE", [
        "Clear, step-by-step daily checklists grounded in practical routines",
        "Instant digital PDF access — keep forever on phone, tablet, or desktop",
    ]


def build_landing_page_html(
    account_id: int,
    brand,
    handle: str,
    *,
    standalone: bool = False,
) -> str:
    """Build a conversion-first digital bookstore landing page.

    Works both live at `/b/<handle>` / `/books` and as self-contained embeddable
    HTML for Google Sites (Insert -> Embed -> Embed code) or Google Blogger pages.
    """
    from html import escape as _esc

    items = bio_links(account_id)
    # The always-newest link lives in the bio set so it sorts first, but it is
    # a blog post, not a guide — it gets its own band rather than a price card.
    newest = latest_link(account_id)
    newest_id = int(newest["id"]) if newest else 0
    if newest_id:
        items = [i for i in items if int(i.get("id") or 0) != newest_id]
    base_url = settings().public_url.rstrip("/")
    source_tag = "google_landing" if standalone else "bio"

    rules_rows = q(
        "SELECT link_id, keyword FROM dm_rules WHERE account_id=? AND active=1 AND link_id IS NOT NULL",
        (account_id,),
    )
    kw_by_link = {int(r["link_id"]): str(r["keyword"] or "").upper() for r in rules_rows}

    def _href(item: dict[str, Any]) -> str:
        slug = str(item.get("slug") or "")
        return f"{base_url}/l/{slug}?s={source_tag}" if standalone else f"/l/{slug}?s={source_tag}"

    cards_html: list[str] = []
    # Float "Lifetime Access" or flagship guides near the top visually while keeping all guides clear
    ordered = sorted(
        items,
        key=lambda x: (
            0 if any(w in str(x.get("product") or x.get("label") or "").lower()
                     for w in ("lifetime", "blueprint", "playbook")) else 1,
            int(x.get("bio_order") or 0),
            int(x.get("id") or 0),
        ),
    )

    for idx, item in enumerate(ordered):
        title = str(item.get("label") or item.get("product") or "Digital Guide").strip()
        price = float(item.get("price") or 0.0)
        price_str = f"${price:.2f}".rstrip("0").rstrip(".") if price > 0 else "View Guide"
        cat, bullets = _book_meta(title)
        kw = kw_by_link.get(int(item.get("id") or 0), "")
        featured = idx == 0
        kw_pill = f'<span class="dm-pill">or DM "{_esc(kw)}"</span>' if kw else ""
        b_html = "".join(f"<li>{_esc(b)}</li>" for b in bullets)
        cards_html.append(f"""
        <article class="book-card{' featured' if featured else ''}">
          <div class="book-top">
            <span class="cat">{_esc(cat)}</span>
            <span class="price-pill">{_esc(price_str)}</span>
          </div>
          <h2>{_esc(title)}</h2>
          <ul class="benefits">{b_html}</ul>
          <div class="book-foot">
            <a class="buy-btn" href="{_esc(_href(item))}" target="_blank" rel="noopener">
              Get Instant Access &rarr;
            </a>
            {kw_pill}
          </div>
        </article>""")

    latest_band = ""
    if newest:
        art = latest_article(account_id) or {}
        blurb = str(art.get("excerpt") or "").strip()
        if len(blurb) > 150:
            blurb = blurb[:149].rsplit(" ", 1)[0] + "…"
        href = (f"{base_url}/l/{newest['slug']}?s={source_tag}"
                if standalone else f"/l/{newest['slug']}?s={source_tag}")
        latest_band = (
            f'<a class="latest-band" href="{_esc(href)}" target="_blank" rel="noopener">'
            f'<span class="latest-kicker">New on the blog</span>'
            f'<span class="latest-title">{_esc(str(newest.get("label") or "Latest post"))}</span>'
            + (f'<span class="latest-blurb">{_esc(blurb)}</span>' if blurb else "")
            + f'<span class="latest-cta">Read it &rarr;</span>'
            f'</a>'
        )

    blog_section = ""
    blog_url = str(getattr(brand, "blog_url", "") or "").strip()
    if blog_url:
        if not blog_url.startswith(("http://", "https://")):
            blog_url = "https://" + blog_url
        tagged_blog = with_utm(blog_url, campaign="landing", content="articles")
        blog_section = (
            f'<div class="blog-strip">'
            f'<span>Prefer free weekly wellness articles first?</span>'
            f'<a href="{_esc(tagged_blog)}" target="_blank" rel="noopener">Read the Balance Body Blog &rarr;</a>'
            f'</div>'
        )

    clean_handle = handle.lstrip("@")
    brand_title = str(getattr(brand, "name", "") or "Balance Body Blueprint").strip()
    niche_desc = str(
        getattr(brand, "niche", "")
        or "Evidence-led practical guides for fat loss, energy, clean eating, and calm skin."
    ).strip()
    disclaimer = str(
        getattr(brand, "disclaimer", "")
        or "Educational digital guides only — not personalized medical advice."
    ).strip()

    books_grid = "\n".join(cards_html) or '<p class="empty">Guides coming soon.</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(brand_title)} — Official Digital Guides</title>
<meta name="description" content="{_esc(niche_desc)}">
<style>
  :root {{
    --bg: #080A0E; --surface: #11151B; --surface-2: #171D26;
    --line: rgba(255,255,255,0.09); --text: #F2F4F8; --muted: #9BA3B0;
    --sage: #58DF9D; --sage-dark: #072617; --gold: #F5C96B;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background:
      radial-gradient(ellipse 65% 42% at 15% 0%, rgba(88,223,157,0.12), transparent 68%),
      radial-gradient(ellipse 55% 38% at 90% 4%, rgba(245,201,107,0.09), transparent 70%),
      var(--bg);
    color: var(--text);
    font: 15px/1.55 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    padding: 40px 18px 64px; min-height: 100vh; -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ max-width: 720px; margin: 0 auto; }}
  .hero {{ text-align: center; margin-bottom: 34px; }}
  .handle-pill {{
    display: inline-flex; align-items: center; gap: 8px;
    padding: 6px 14px; border-radius: 999px; margin-bottom: 14px;
    background: rgba(88,223,157,0.12); border: 1px solid rgba(88,223,157,0.34);
    color: var(--sage); font-size: 12px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  }}
  h1 {{
    font-size: clamp(28px, 5vw, 40px); line-height: 1.12; letter-spacing: -0.025em;
    font-weight: 800; margin-bottom: 12px;
  }}
  .sub {{ color: var(--muted); font-size: 16px; max-width: 560px; margin: 0 auto 20px; }}
  .trust {{
    display: flex; flex-wrap: wrap; justify-content: center; gap: 10px 18px;
    font-size: 12.5px; color: #CDD4DF;
  }}
  .trust span::before {{ content: "✓ "; color: var(--sage); font-weight: 800; }}
  .shelf {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; }}
  .book-card {{
    background: linear-gradient(180deg, rgba(255,255,255,0.03), rgba(255,255,255,0)), var(--surface);
    border: 1px solid var(--line); border-radius: 18px; padding: 22px;
    display: flex; flex-direction: column; gap: 12px;
    box-shadow: 0 14px 32px rgba(0,0,0,0.34);
    transition: transform 160ms ease, border-color 160ms ease;
  }}
  .book-card:hover {{ transform: translateY(-3px); border-color: rgba(88,223,157,0.45); }}
  .book-card.featured {{
    grid-column: 1 / -1;
    border-color: rgba(245,201,107,0.42);
    background: linear-gradient(135deg, rgba(245,201,107,0.10), rgba(88,223,157,0.06) 55%, var(--surface));
  }}
  .book-top {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; }}
  .cat {{
    font-size: 11px; font-weight: 800; letter-spacing: 0.12em; color: var(--gold);
    background: rgba(245,201,107,0.12); padding: 4px 10px; border-radius: 999px;
  }}
  .price-pill {{
    font-size: 15px; font-weight: 800; color: var(--text);
    font-variant-numeric: tabular-nums;
  }}
  .book-card h2 {{ font-size: 19px; line-height: 1.25; font-weight: 750; letter-spacing: -0.015em; }}
  .benefits {{ list-style: none; display: flex; flex-direction: column; gap: 6px; margin-bottom: 4px; }}
  .benefits li {{ color: var(--muted); font-size: 13.5px; padding-left: 16px; position: relative; }}
  .benefits li::before {{ content: "•"; color: var(--sage); position: absolute; left: 0; font-weight: 800; }}
  .book-foot {{ margin-top: auto; padding-top: 8px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }}
  .buy-btn {{
    flex: 1 1 180px; text-align: center; text-decoration: none;
    background: var(--sage); color: var(--sage-dark); font-weight: 800; font-size: 14px;
    padding: 12px 18px; border-radius: 11px; transition: filter 140ms ease;
  }}
  .buy-btn:hover {{ filter: brightness(1.08); }}
  .dm-pill {{
    font-size: 11.5px; font-weight: 700; color: var(--muted);
    border: 1px solid var(--line); border-radius: 999px; padding: 6px 11px; white-space: nowrap;
  }}
  .blog-strip {{
    margin-top: 26px; padding: 16px 20px; border-radius: 14px;
    background: var(--surface-2); border: 1px solid var(--line);
    display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
    font-size: 13.5px; color: var(--muted);
  }}
  .blog-strip a {{ color: var(--sage); font-weight: 700; text-decoration: none; }}
  .blog-strip a:hover {{ text-decoration: underline; }}
  /* The newest post, above the guides. Whatever the blog published last is
     the only thing on this page that changes by itself, so it reads as news
     rather than as another product card. */
  .latest-band {{
    display: block; margin: 0 0 26px; padding: 18px 20px; border-radius: 14px;
    background: var(--surface-2); border: 1px solid var(--line);
    border-left: 3px solid var(--sage); text-decoration: none; color: inherit;
    transition: border-color .15s ease, transform .15s ease;
  }}
  .latest-band:hover {{ border-color: var(--sage); transform: translateY(-1px); }}
  .latest-kicker {{
    display: block; color: var(--sage); font-size: 11px; font-weight: 800;
    letter-spacing: .1em; text-transform: uppercase; margin-bottom: 7px;
  }}
  .latest-title {{
    display: block; font-size: 18px; line-height: 1.3; font-weight: 750;
    letter-spacing: -.012em; color: var(--text);
  }}
  .latest-blurb {{
    display: block; margin-top: 6px; font-size: 13.5px; color: var(--muted);
  }}
  .latest-cta {{
    display: inline-block; margin-top: 10px; font-size: 13px;
    font-weight: 700; color: var(--sage);
  }}
  footer {{ margin-top: 32px; text-align: center; font-size: 12px; color: var(--muted); opacity: 0.78; }}
</style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div class="handle-pill">@{_esc(clean_handle)} &middot; Official Guide Library</div>
      <h1>{_esc(brand_title)}</h1>
      <p class="sub">{_esc(niche_desc)}</p>
      <div class="trust">
        <span>Instant Digital Download</span>
        <span>One-Time Purchase</span>
        <span>Mobile &amp; Printable Guides</span>
      </div>
    </header>
    {latest_band}
    <main class="shelf">
      {books_grid}
    </main>
    {blog_section}
    <footer>{_esc(disclaimer)}</footer>
  </div>
</body>
</html>"""
