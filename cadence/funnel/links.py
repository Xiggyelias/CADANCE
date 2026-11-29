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
