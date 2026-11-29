"""Blog-first + book-sales campaign, audience, creative, and Blogger-embed planner.

Architecture aligned with Meta Andromeda / Advantage+ and Balance Body Blueprint:
  - ~70% of daily budget fuels Blog Traffic & Reel-to-Blog Ads -> builds high-intent
    Website Custom Audiences on balancebodyblueprint.blogspot.com + feeds CAPI.
  - ~30% of daily budget targets Book Sales & Retargeting -> converts blog readers
    and warm IG engagers on Selar/Gumroad books using matched CTAs & GIF/Reel ads.
"""
from __future__ import annotations

import html as _html
import pathlib
from typing import Any

from .. import flags
from ..config import encrypt, settings
from ..content import brand as bmod, render_hyperframes, render_video
from ..db import ex, jdump, jload, log_event, now, q, q1, rows_to_dicts
from ..funnel import links as flinks
from .compliance import check_ad_copy, sanitize_ad_copy
from .meta_ads import AdsError, for_ad_account
from .targeting import (
    TOPIC_PERSONAS,
    build_targeting_spec,
    ig_engagement_audience_spec,
    lookalike_audience_spec,
    website_custom_audience_spec,
)

TOPIC_BOOK_KEYWORDS = {
    "skincare": "RESET",
    "weight_loss": "BLUEPRINT",
    "nutrition": "PLAYBOOK",
    "fitness": "BLUEPRINT",
    "energy": "ENERGY",
    "wellbeing": "ENERGY",
    "general": "METABOLISM",
}


def get_ad_account(account_id: int) -> dict[str, Any] | None:
    row = q1("SELECT * FROM ad_accounts WHERE account_id=?", (account_id,))
    return dict(row) if row else None


def ensure_ad_account(
    account_id: int,
    *,
    ad_account_id: str | None = None,
    pixel_id: str | None = None,
    page_id: str | None = None,
    ig_user_id: str | None = None,
    access_token: str | None = None,
    capi_token: str | None = None,
    daily_budget_cap_cents: int | None = None,
    blog_share: float | None = None,
    target_cpa_cents: int | None = None,
    target_roas: float | None = None,
    autopilot: bool | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Create or update the paid-ads config row for an Instagram account."""
    cfg = settings()
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acc:
        raise ValueError(f"account {account_id} not found")

    existing = get_ad_account(account_id) or {}
    t = now()

    act_val = ad_account_id if ad_account_id is not None else (
        existing.get("ad_account_id") or cfg.meta_ad_account_id or "act_mock_bbb"
    )
    px_val = pixel_id if pixel_id is not None else (
        existing.get("pixel_id") or cfg.meta_pixel_id or "px_mock_bbb"
    )
    pg_val = page_id if page_id is not None else (existing.get("page_id") or "pg_mock_bbb")
    acc_d = dict(acc)
    ig_val = ig_user_id if ig_user_id is not None else (
        existing.get("ig_user_id") or acc_d.get("ig_user_id") or "17841400000000000"
    )
    cap_val = int(daily_budget_cap_cents if daily_budget_cap_cents is not None else (
        existing.get("daily_budget_cap_cents") or cfg.ad_daily_budget_cap_cents
    ))
    share_val = float(blog_share if blog_share is not None else (
        existing.get("blog_share") if existing.get("blog_share") is not None else cfg.ad_blog_share
    ))
    share_val = round(max(0.20, min(0.95, share_val)), 2)
    cpa_val = int(target_cpa_cents if target_cpa_cents is not None else (
        existing.get("target_cpa_cents") or 1200
    ))
    roas_val = float(target_roas if target_roas is not None else (
        existing.get("target_roas") or 2.0
    ))
    auto_val = int(autopilot) if autopilot is not None else int(
        existing.get("autopilot", 1 if flags.ad_autopilot() else 0)
    )
    mode_val = mode or existing.get("mode") or ("mock" if flags.ad_dry_run() else "live")

    tok_enc = encrypt(access_token) if access_token else existing.get("access_token_enc", "")
    capi_enc = encrypt(capi_token) if capi_token else existing.get("capi_token_enc", "")

    if existing:
        ex(
            """UPDATE ad_accounts SET ad_account_id=?, pixel_id=?, page_id=?, ig_user_id=?,
                   daily_budget_cap_cents=?, blog_share=?, target_cpa_cents=?, target_roas=?,
                   autopilot=?, mode=?, access_token_enc=?, capi_token_enc=?, updated_at=?
               WHERE account_id=?""",
            (act_val, px_val, pg_val, ig_val, cap_val, share_val, cpa_val, roas_val,
             auto_val, mode_val, tok_enc, capi_enc, t, account_id),
        )
    else:
        ex(
            """INSERT INTO ad_accounts(
                   account_id, ad_account_id, pixel_id, page_id, ig_user_id,
                   daily_budget_cap_cents, blog_share, target_cpa_cents, target_roas,
                   autopilot, mode, access_token_enc, capi_token_enc, created_at, updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (account_id, act_val, px_val, pg_val, ig_val, cap_val, share_val,
             cpa_val, roas_val, auto_val, mode_val, tok_enc, capi_enc, t, t),
        )
    return get_ad_account(account_id) or {}


def _blog_domain(blog_url: str) -> str:
    url = (blog_url or "https://balancebodyblueprint.blogspot.com/").strip()
    dom = url.split("://", 1)[-1].split("/", 1)[0]
    return dom or "balancebodyblueprint.blogspot.com"


def _account_blog_url(account_id: int, brand: bmod.Brand | None = None) -> str:
    if brand and brand.blog_url:
        return brand.blog_url
    acc = q1("SELECT brand_json FROM accounts WHERE id=?", (account_id,))
    if acc:
        bj = jload(acc["brand_json"], {})
        if bj.get("blog_url"):
            return str(bj["blog_url"])
    src = q1("SELECT url FROM sources WHERE account_id=? ORDER BY id LIMIT 1", (account_id,))
    if src and src["url"]:
        import re
        m = re.match(r"^(https?://[^/]+)", str(src["url"]).strip())
        if m:
            return m.group(1) + "/"
    return "https://balancebodyblueprint.blogspot.com/"


def sync_audiences(account_id: int, topics: list[str] | None = None) -> list[dict[str, Any]]:
    """Build or refresh interest, blog website-visitor, IG engager & lookalike audiences."""
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acc:
        return []
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    domain = _blog_domain(_account_blog_url(account_id))
    t = now()

    # Discover topics present in ingested articles if not explicitly listed
    if not topics:
        rows = q(
            """SELECT DISTINCT a.topic FROM articles a
               JOIN sources s ON s.id = a.source_id
               WHERE s.account_id=? AND a.topic != ''""",
            (account_id,),
        )
        topics = [r["topic"] for r in rows] or ["skincare", "weight_loss", "nutrition", "fitness", "energy"]

    existing = {
        r["name"]: dict(r)
        for r in q("SELECT * FROM ad_audiences WHERE account_id=?", (account_id,))
    }

    # 1. Website Custom Audience for Blog Visitors + IG Engagement Audience
    acc_d = dict(acc)
    px_id = ad_acc.get("pixel_id") or "px_mock_bbb"
    ig_uid = ad_acc.get("ig_user_id") or acc_d.get("ig_user_id") or "17841400000000000"

    wca_name = f"BBB Blog Visitors 30d ({domain})"
    wca_spec = website_custom_audience_spec(px_id, name=wca_name, blog_domain=domain, retention_days=30)
    if wca_name not in existing:
        res = client.create_custom_audience(wca_spec)
        wca_id = str(res.get("id") or "")
        ex(
            """INSERT INTO ad_audiences(account_id, meta_audience_id, name, kind, topic,
                   spec_json, estimated_size, status, created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (account_id, wca_id, wca_name, "website_custom", "general",
             jdump(wca_spec), 24000, "ready", t),
        )
        existing[wca_name] = {"meta_audience_id": wca_id}

    iga_name = f"IG Engagers 90d (@{acc['handle']})"
    iga_spec = ig_engagement_audience_spec(ig_uid, name=iga_name, retention_days=90)
    if iga_name not in existing:
        res = client.create_custom_audience(iga_spec)
        ex(
            """INSERT INTO ad_audiences(account_id, meta_audience_id, name, kind, topic,
                   spec_json, estimated_size, status, created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (account_id, str(res.get("id") or ""), iga_name, "ig_engagement", "general",
             jdump(iga_spec), 38000, "ready", t),
        )

    origin_id = existing[wca_name].get("meta_audience_id") or "mock_aud_origin"
    lal_name = "LAL 1% Blog Readers (US)"
    if lal_name not in existing:
        lal_spec = lookalike_audience_spec(origin_id, name=lal_name, country="US", ratio=0.01)
        res = client.create_custom_audience(lal_spec)
        ex(
            """INSERT INTO ad_audiences(account_id, meta_audience_id, name, kind, topic,
                   spec_json, estimated_size, status, created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (account_id, str(res.get("id") or ""), lal_name, "lookalike", "general",
             jdump(lal_spec), 2100000, "ready", t),
        )

    # 2. Per-topic cold interest + Advantage+ targeting specs
    for topic in topics:
        persona = TOPIC_PERSONAS.get(topic, TOPIC_PERSONAS["general"])
        aud_name = f"Interest · {topic.replace('_', ' ').title()}"
        if aud_name in existing:
            continue
        resolved: list[dict[str, Any]] = []
        for qword in persona["interest_queries"][:3]:
            try:
                hits = client.search_interests(qword, limit=2)
                if hits:
                    resolved.append({"id": str(hits[0]["id"]), "name": str(hits[0]["name"])})
            except AdsError:
                pass
        spec = build_targeting_spec(topic, resolved_interests=resolved or None)
        try:
            est = client.reach_estimate(spec)
            est_size = (est.get("users_lower_bound", 0) + est.get("users_upper_bound", 0)) // 2
        except AdsError:
            est_size = 3_200_000
        ex(
            """INSERT INTO ad_audiences(account_id, meta_audience_id, name, kind, topic,
                   spec_json, estimated_size, status, created_at)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (account_id, "", aud_name, "interest", topic, jdump(spec), est_size, "ready", t),
        )

    return rows_to_dicts(q(
        "SELECT * FROM ad_audiences WHERE account_id=? ORDER BY id ASC",
        (account_id,),
    ))


def _ensure_tracked_destination(
    account_id: int, *, target_url: str, label: str, product: str = "",
    price: float = 0.0, slug_hint: str = "", post_id: int | None = None,
) -> dict[str, Any]:
    """Ensure a /l/<slug> tracked funnel link exists for an ad destination."""
    existing = q1(
        "SELECT slug FROM links WHERE account_id=? AND target_url=? ORDER BY id LIMIT 1",
        (account_id, target_url),
    )
    if existing:
        slug = str(existing["slug"])
    else:
        created = flinks.create_link(
            account_id, target_url=target_url, label=label,
            product=product, price=price, slug=slug_hint or None, post_id=post_id,
        )
        slug = created["slug"] if isinstance(created, dict) else str(created)
    base = settings().public_url.rstrip("/")
    return {
        "slug": slug,
        "redirect_url": f"{base}/l/{slug}?s=ad",
        "target_url": target_url,
    }


def _ad_copy_for(
    *, funnel_stage: str, topic: str, article: dict[str, Any] | None,
    product: dict[str, Any] | None, brand: bmod.Brand,
) -> tuple[str, str, str]:
    """Compose compliant primary_text, headline, and CTA for blog or book ad."""
    kw = TOPIC_BOOK_KEYWORDS.get(topic, "GUIDE")
    topic_label = topic.replace("_", " ").title()

    if funnel_stage == "blog":
        title = (article or {}).get("title") or f"Practical {topic_label} Blueprint"
        raw_primary = (
            f"{title} — full evidence-informed breakdown on {brand.name}.\n\n"
            f"Read the complete blog guide for step-by-step daily routines, "
            f"practical habit checklists, and comment {kw} if you want the companion playbook.\n\n"
            f"Educational wellness guide."
        )
        headline = f"Read on the Blog: {title[:55]}"
        cta = "LEARN_MORE"
    else:
        book_name = (product or {}).get("label") or f"{brand.name} Blueprint Guide"
        price = float((product or {}).get("price") or 0)
        price_str = f" (${price:.2f})" if price else ""
        raw_primary = (
            f"Ready for the complete structured roadmap? {book_name}{price_str} brings together "
            f"daily protocols, printable trackers, and repeatable routines from {brand.name}.\n\n"
            f"Instant digital download — built for readers who want clarity instead of guesswork."
        )
        headline = f"Get {book_name[:48]}{price_str}"
        cta = "SHOP_NOW"

    chk = check_ad_copy(raw_primary, headline)
    if not chk["ok"]:
        raw_primary, _ = sanitize_ad_copy(raw_primary, topic=topic)
        headline, _ = sanitize_ad_copy(headline, topic=topic)
    return raw_primary[:900], headline[:90], cta


def generate_ad_creative(
    account_id: int,
    *,
    funnel_stage: str = "blog",
    topic: str = "general",
    article: dict[str, Any] | None = None,
    product: dict[str, Any] | None = None,
    post: dict[str, Any] | None = None,
    archetype: str = "",
    prefer_gif: bool = True,
    render_media: bool = False,
) -> dict[str, Any]:
    """Create and persist an ad creative (Reel MP4 + GIF + compliant copy)."""
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acc:
        raise ValueError(f"account {account_id} not found")
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    brand = bmod.Brand.from_json(jload(acc["brand_json"], {}))
    if not brand.handle:
        brand.handle = acc["handle"]
    blog_root = _account_blog_url(account_id, brand)
    if not brand.blog_url:
        brand.blog_url = blog_root

    if product is None:
        product = brand.product_for_topic(topic)

    # Destination selection: blog traffic/engagement ads land on the actual blog post
    # (which warms Pixel/CAPI + shows book CTAs); book/retargeting ads go to Selar book.
    if funnel_stage == "blog":
        dest_raw = (article or {}).get("url") or blog_root
        slug_hint = f"ad-blog-{topic[:8]}-{(article or {}).get('id', 'home')}"
        link_info = _ensure_tracked_destination(
            account_id,
            target_url=dest_raw,
            label=(article or {}).get("title") or f"{topic} blog guide",
            product=(product or {}).get("label", ""),
            price=float((product or {}).get("price") or 0),
            slug_hint=slug_hint,
            post_id=(post or {}).get("id"),
        )
    else:
        dest_raw = (product or {}).get("url") or blog_root or "https://selar.com/m/balancebodyblueprint"
        slug_hint = f"ad-book-{topic[:8]}"
        link_info = _ensure_tracked_destination(
            account_id,
            target_url=dest_raw,
            label=(product or {}).get("label") or "Blueprint Guide",
            product=(product or {}).get("label", ""),
            price=float((product or {}).get("price") or 0),
            slug_hint=slug_hint,
            post_id=(post or {}).get("id"),
        )

    slides = jload((post or {}).get("slides_json"), []) if post else []
    if not slides:
        book_label = (product or {}).get("label") or "Complete Guide"
        kw = TOPIC_BOOK_KEYWORDS.get(topic, "GUIDE")
        title_txt = (article or {}).get("title") or f"{topic.replace('_', ' ').title()} Blueprint"
        slides = [
            {"type": "cover", "kicker": f"{topic.replace('_', ' ').upper()} · BLOG",
             "text": title_txt[:75], "support": "Read the full guide on Balance Body Blueprint"},
            {"type": "body", "index": 1, "label": "KEY TAKEAWAY",
             "text": "Consistent daily signals outperform extreme short-term resets",
             "support": f"Step-by-step checklist inside {brand.name}"},
            {"type": "cta", "text": f"Read the blog & unlock {book_label}",
             "keyword": kw, "product": product or {}},
        ]

    chosen_arch = archetype or (post or {}).get("archetype") or render_hyperframes.choose_archetype(
        slides, hook_style=(post or {}).get("hook_style", "plain"), topic=topic, prefer_gif_loop=prefer_gif,
    )

    video_path = ""
    gif_path = ""
    if post:
        existing_media = jload(post.get("media_json"), [])
        if existing_media and pathlib.Path(str(existing_media[0])).suffix.lower() in (".mp4", ".mov"):
            video_path = str(existing_media[0])
        if post.get("gif_path") and pathlib.Path(str(post["gif_path"])).exists():
            gif_path = str(post["gif_path"])

    if render_media:
        slug_tag = f"ad_{account_id}_{funnel_stage}_{topic[:8]}_{int(now())}"
        if not video_path:
            if render_hyperframes.enabled():
                try:
                    video_path = render_hyperframes.render(
                        slides, brand, topic, name=slug_tag, archetype=chosen_arch,
                    )
                except render_hyperframes.HyperFramesUnavailable:
                    video_path = ""
            if not video_path:
                frames = render_image_fallback(slides, brand, topic)
                video_path = render_video.render_reel(
                    frames, [s.get("text", "") for s in slides], loop=True,
                )
        if not gif_path and settings().generate_gif and video_path:
            try:
                gif_path = render_video.mp4_to_gif(
                    video_path,
                    out_path=str(settings().media_path / f"{slug_tag}.gif"),
                    width=540,
                    fps=15,
                )
            except Exception:
                gif_path = ""

    primary_text, headline, cta = _ad_copy_for(
        funnel_stage=funnel_stage, topic=topic, article=article, product=product, brand=brand,
    )
    chk = check_ad_copy(primary_text, headline)

    meta_vid = ""
    meta_hash = ""
    fmt = "gif_feed" if (prefer_gif and gif_path and not video_path) else "reel_mp4"
    if video_path and pathlib.Path(video_path).exists():
        meta_vid = client.upload_video(video_path, title=headline[:60]).get("id", "")
    if gif_path and pathlib.Path(gif_path).exists():
        meta_hash = client.upload_image(gif_path).get("hash", "")

    cr_name = f"CR · {funnel_stage.upper()} · {topic} · {chosen_arch}"
    res = client.create_ad_creative(
        name=cr_name,
        page_id=ad_acc.get("page_id") or "pg_mock_bbb",
        ig_user_id=ad_acc.get("ig_user_id") or "17841400000000000",
        primary_text=primary_text,
        headline=headline,
        link_url=link_info["redirect_url"],
        cta_type=cta,
        video_id=meta_vid or f"mock_vid_{topic}",
        image_hash=meta_hash,
    )
    meta_creative_id = str(res.get("id") or "")

    ex(
        """INSERT INTO ad_creatives(
               account_id, post_id, meta_creative_id, meta_video_id, meta_image_hash,
               name, archetype, format, video_path, gif_path, primary_text, headline,
               cta_type, destination_url, compliance_ok, compliance_notes, created_at
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (account_id, (post or {}).get("id"), meta_creative_id, meta_vid, meta_hash,
         cr_name, chosen_arch, fmt, video_path, gif_path, primary_text, headline,
         cta, link_info["redirect_url"], 1 if chk["ok"] else 0,
         "; ".join(chk["issues"]), now()),
    )
    row = q1("SELECT * FROM ad_creatives ORDER BY id DESC LIMIT 1")
    return dict(row) if row else {}


def render_image_fallback(slides: list[dict[str, Any]], brand: bmod.Brand, topic: str):
    from ..content import render_image

    return render_image.render_reel_frames(slides, brand, topic)


def promote_organic_winners(
    account_id: int, *, limit: int = 3, render_media: bool = False,
) -> list[dict[str, Any]]:
    """Find top organic Reels ready for paid promotion into blog or book ad creatives."""
    winners = rows_to_dicts(q(
        """SELECT p.*, COALESCE(m.engagement_score, 0.0) AS score
           FROM posts p
           LEFT JOIN metrics m ON m.post_id = p.id
           WHERE p.account_id=? AND p.format='reel' AND p.status IN ('published','approved','awaiting_approval')
           ORDER BY score DESC, p.id DESC LIMIT ?""",
        (account_id, limit),
    ))
    created: list[dict[str, Any]] = []
    for p in winners:
        article = q1("SELECT * FROM articles WHERE id=?", (p["article_id"],)) if p.get("article_id") else None
        cr = generate_ad_creative(
            account_id,
            funnel_stage="blog",
            topic=p["topic"],
            article=dict(article) if article else None,
            post=p,
            render_media=render_media,
        )
        created.append(cr)
    return created


def plan_funnel_campaigns(
    account_id: int,
    *,
    blog_share: float | None = None,
    render_media: bool = False,
    activate: bool | None = None,
) -> dict[str, Any]:
    """Create a complete two-stage blog-first + book-sales Meta Ads funnel.

    70% (default `ad_blog_share`) runs Reels/GIF Traffic ads into Balance Body
    Blueprint blog articles (building warm Website Custom Audiences + CAPI signals
    + organic email/book discovery).
    30% runs Book Sales & Retargeting ads to warm blog visitors & IG engagers.
    """
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acc:
        raise ValueError(f"account {account_id} not found")
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    brand = bmod.Brand.from_json(jload(acc["brand_json"], {}))
    t = now()

    share = float(blog_share if blog_share is not None else ad_acc["blog_share"])
    share = max(0.30, min(0.90, share))
    total_cap = max(500, int(ad_acc["daily_budget_cap_cents"]))
    blog_budget = max(300, int(round(total_cap * share)))
    book_budget = max(200, total_cap - blog_budget)

    audiences = sync_audiences(account_id)
    wca = next((a for a in audiences if a["kind"] == "website_custom"), None)
    iga = next((a for a in audiences if a["kind"] == "ig_engagement"), None)
    interest_auds = [a for a in audiences if a["kind"] == "interest"]

    # Determine initial campaign/ad status: PAUSED unless explicitly requested & autopilot allowed
    autopilot_on = bool(ad_acc["autopilot"]) or flags.ad_autopilot()
    want_active = bool(activate) if activate is not None else (autopilot_on and flags.ad_dry_run())
    init_status = "ACTIVE" if want_active else "PAUSED"

    # Pick representative blog articles across core topics + matching Selar books
    articles = rows_to_dicts(q(
        """SELECT a.* FROM articles a
           JOIN sources s ON s.id = a.source_id
           WHERE s.account_id=?
           ORDER BY a.published_at DESC, a.id DESC LIMIT 12""",
        (account_id,),
    ))
    by_topic: dict[str, dict[str, Any]] = {}
    for a in articles:
        by_topic.setdefault(a["topic"], a)
    core_topics = list(by_topic.keys())[:3] or ["weight_loss", "skincare", "energy"]

    created_campaigns: list[dict[str, Any]] = []
    created_ads: list[dict[str, Any]] = []

    def _ensure_campaign(name: str, objective: str, stage: str, budget: int) -> int:
        existing = q1(
            "SELECT * FROM ad_campaigns WHERE account_id=? AND funnel_stage=? ORDER BY id DESC LIMIT 1",
            (account_id, stage),
        )
        if existing:
            ex(
                "UPDATE ad_campaigns SET daily_budget_cents=?, updated_at=? WHERE id=?",
                (budget, t, existing["id"]),
            )
            return int(existing["id"])
        mc = client.create_campaign(
            name=name, objective=objective, daily_budget_cents=budget, status=init_status,
        )
        ex(
            """INSERT INTO ad_campaigns(account_id, meta_campaign_id, name, objective,
                   funnel_stage, topic, status, daily_budget_cents, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (account_id, str(mc.get("id") or ""), name, objective, stage,
             "multi", init_status, budget, t, t),
        )
        row = q1("SELECT id FROM ad_campaigns ORDER BY id DESC LIMIT 1")
        return int(row["id"])

    # Stage 1 (~70%): Blog Traffic & Reader Building
    blog_cmp_id = _ensure_campaign(
        f"{brand.name} — Blog Reader Growth ({int(share * 100)}%)",
        "OUTCOME_TRAFFIC",
        "blog",
        blog_budget,
    )
    per_set_blog = max(200, blog_budget // max(1, len(core_topics)))

    for topic in core_topics:
        aud = next((a for a in interest_auds if a["topic"] == topic), None)
        tspec = jload(aud["spec_json"], {}) if aud else build_targeting_spec(topic)
        as_name = f"Blog Readers · {topic.replace('_', ' ').title()}"
        existing_set = q1(
            "SELECT * FROM ad_sets WHERE campaign_id=? AND name=?",
            (blog_cmp_id, as_name),
        )
        if existing_set:
            adset_id = int(existing_set["id"])
            meta_as_id = existing_set["meta_adset_id"]
        else:
            cmp_row = q1("SELECT meta_campaign_id FROM ad_campaigns WHERE id=?", (blog_cmp_id,))
            mas = client.create_adset(
                campaign_id=str(cmp_row["meta_campaign_id"]),
                name=as_name,
                optimization_goal="LANDING_PAGE_VIEWS",
                daily_budget_cents=per_set_blog,
                targeting_spec=tspec,
                status=init_status,
            )
            meta_as_id = str(mas.get("id") or "")
            ex(
                """INSERT INTO ad_sets(account_id, campaign_id, audience_id, meta_adset_id, name,
                       optimization_goal, daily_budget_cents, targeting_json, status,
                       learning_stage, last_budget_change_at, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (account_id, blog_cmp_id, aud["id"] if aud else None, meta_as_id, as_name,
                 "LANDING_PAGE_VIEWS", per_set_blog, jdump(tspec), init_status, "LEARNING", t, t),
            )
            adset_id = int(q1("SELECT id FROM ad_sets ORDER BY id DESC LIMIT 1")["id"])

        existing_ad = q1("SELECT * FROM ads WHERE ad_set_id=?", (adset_id,))
        if not existing_ad:
            art = by_topic.get(topic)
            prod = brand.product_for_topic(topic)
            post_row = q1(
                "SELECT * FROM posts WHERE account_id=? AND topic=? AND format='reel' ORDER BY id DESC LIMIT 1",
                (account_id, topic),
            )
            cr = generate_ad_creative(
                account_id,
                funnel_stage="blog",
                topic=topic,
                article=art,
                product=prod,
                post=dict(post_row) if post_row else None,
                render_media=render_media,
            )
            ad_name = f"AD · Blog {topic.replace('_', ' ').title()}"
            mad = client.create_ad(
                name=ad_name,
                adset_id=meta_as_id,
                creative_id=cr["meta_creative_id"],
                pixel_id=ad_acc.get("pixel_id") or "",
                status=init_status,
            )
            ex(
                """INSERT INTO ads(account_id, ad_set_id, creative_id, meta_ad_id, name,
                       funnel_stage, topic, product_label, status, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (account_id, adset_id, cr["id"], str(mad.get("id") or ""), ad_name,
                 "blog", topic, (prod or {}).get("label", ""), init_status, t),
            )
            created_ads.append(dict(q1("SELECT * FROM ads ORDER BY id DESC LIMIT 1")))

    # Stage 2 (~30%): Warm Retargeting -> Book Sales
    book_cmp_id = _ensure_campaign(
        f"{brand.name} — Book Sales & Retargeting ({100 - int(share * 100)}%)",
        "OUTCOME_SALES",
        "book",
        book_budget,
    )
    retarget_ids = [str(x["meta_audience_id"]) for x in (wca, iga) if x and x.get("meta_audience_id")]
    book_topics = core_topics[:2]
    per_set_book = max(200, book_budget // max(1, len(book_topics)))
    px_id = ad_acc.get("pixel_id") or ""
    promoted_obj = {"pixel_id": str(px_id), "custom_event_type": "PURCHASE"} if px_id else {}

    for topic in book_topics:
        prod = brand.product_for_topic(topic)
        tspec = build_targeting_spec(
            topic,
            custom_audience_ids=retarget_ids or None,
        )
        as_name = f"Retarget Book · {(prod or {}).get('label', topic)[:32]}"
        existing_set = q1(
            "SELECT * FROM ad_sets WHERE campaign_id=? AND name=?",
            (book_cmp_id, as_name),
        )
        if existing_set:
            adset_id = int(existing_set["id"])
            meta_as_id = existing_set["meta_adset_id"]
        else:
            cmp_row = q1("SELECT meta_campaign_id FROM ad_campaigns WHERE id=?", (book_cmp_id,))
            opt_goal = "OFFSITE_CONVERSIONS" if px_id else "LINK_CLICKS"
            mas = client.create_adset(
                campaign_id=str(cmp_row["meta_campaign_id"]),
                name=as_name,
                optimization_goal=opt_goal,
                daily_budget_cents=per_set_book,
                targeting_spec=tspec,
                promoted_object=promoted_obj or None,
                status=init_status,
            )
            meta_as_id = str(mas.get("id") or "")
            ex(
                """INSERT INTO ad_sets(account_id, campaign_id, audience_id, meta_adset_id, name,
                       optimization_goal, daily_budget_cents, targeting_json, promoted_object_json,
                       status, learning_stage, last_budget_change_at, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (account_id, book_cmp_id, wca["id"] if wca else None, meta_as_id, as_name,
                 opt_goal, per_set_book, jdump(tspec), jdump(promoted_obj), init_status, "LEARNING", t, t),
            )
            adset_id = int(q1("SELECT id FROM ad_sets ORDER BY id DESC LIMIT 1")["id"])

        existing_ad = q1("SELECT * FROM ads WHERE ad_set_id=?", (adset_id,))
        if not existing_ad:
            cr = generate_ad_creative(
                account_id,
                funnel_stage="book",
                topic=topic,
                article=by_topic.get(topic),
                product=prod,
                archetype="book_spotlight",
                render_media=render_media,
            )
            ad_name = f"AD · Book {(prod or {}).get('label', topic)[:28]}"
            mad = client.create_ad(
                name=ad_name,
                adset_id=meta_as_id,
                creative_id=cr["meta_creative_id"],
                pixel_id=px_id,
                status=init_status,
            )
            ex(
                """INSERT INTO ads(account_id, ad_set_id, creative_id, meta_ad_id, name,
                       funnel_stage, topic, product_label, status, created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (account_id, adset_id, cr["id"], str(mad.get("id") or ""), ad_name,
                 "book", topic, (prod or {}).get("label", ""), init_status, t),
            )
            created_ads.append(dict(q1("SELECT * FROM ads ORDER BY id DESC LIMIT 1")))

    created_campaigns = rows_to_dicts(q(
        "SELECT * FROM ad_campaigns WHERE account_id=? ORDER BY id ASC", (account_id,),
    ))
    log_event(
        f"planned ad funnel for @{acc['handle']}: {int(share * 100)}% blog ({blog_budget}c/d) / "
        f"{100 - int(share * 100)}% books ({book_budget}c/d), {len(created_ads)} new ad(s)",
        scope="ads",
    )
    return {
        "ad_account": ad_acc,
        "blog_share": share,
        "blog_budget_cents": blog_budget,
        "book_budget_cents": book_budget,
        "audiences": len(audiences),
        "campaigns": created_campaigns,
        "ads_created": len(created_ads),
    }


def blogger_snippet(account_id: int, *, base_url: str = "") -> dict[str, Any]:
    """Generate Meta Pixel + GIF Book Promo embed HTML for balancebodyblueprint.blogspot.com."""
    acc = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acc:
        raise ValueError(f"account {account_id} not found")
    ad_acc = ensure_ad_account(account_id)
    brand = bmod.Brand.from_json(jload(acc["brand_json"], {}))
    base = (base_url or settings().public_url).rstrip("/")
    px_id = _html.escape(ad_acc.get("pixel_id") or "YOUR_META_PIXEL_ID")

    # Find latest rendered GIF from posts or ad_creatives
    gif_row = q1(
        """SELECT gif_path FROM posts WHERE account_id=? AND gif_path != ''
           ORDER BY id DESC LIMIT 1""",
        (account_id,),
    )
    gif_name = pathlib.Path(gif_row["gif_path"]).name if gif_row else "book_preview.gif"
    gif_url = f"{base}/m/{gif_name}"

    cards = []
    for prod in (brand.products or [])[:5]:
        label = prod.get("label") or "Digital Blueprint"
        url = prod.get("url") or "https://selar.com/m/balancebodyblueprint"
        price = float(prod.get("price") or 0)
        dest = _ensure_tracked_destination(
            account_id, target_url=url, label=label, product=label, price=price,
        )
        slug = dest["slug"]
        cards.append(
            f'<li><a href="{base}/l/{slug}?s=blog" target="_blank" rel="noopener">'
            f'{_html.escape(label)} — ${price:.2f}</a></li>'
        )

    pixel_head = f"""<!-- Meta Pixel + CAPI EventID Parity for Balance Body Blueprint -->
<script>
!function(f,b,e,v,n,t,s){{if(f.fbq)return;n=f.fbq=function(){{n.callMethod?
n.callMethod.apply(n,arguments):n.queue.push(arguments)}};if(!f._fbq)f._fbq=n;
n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;
t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}}(window,
document,'script','https://connect.facebook.net/en_US/fbevents.js');
fbq('init', '{px_id}');
var bbbEventId = 'bbb_vc_' + Date.now();
fbq('track', 'PageView');
fbq('track', 'ViewContent', {{content_type: 'article', content_name: document.title}}, {{eventID: bbbEventId}});
</script>"""

    gif_widget = f"""<!-- Balance Body Blueprint GIF Book Banner (paste in Blogger Post/Sidebar Gadget) -->
<div style="border:1px solid #d9ddd6;border-radius:14px;padding:18px;background:#f7f5ef;max-width:460px;margin:20px auto;font-family:Inter,sans-serif;">
  <img src="{_html.escape(gif_url)}" alt="Balance Body Blueprint Preview" style="width:100%;max-height:320px;object-fit:contain;border-radius:10px;display:block;margin-bottom:14px;" />
  <strong style="font-size:16px;color:#1f2623;display:block;margin-bottom:8px;">Turn these habits into a daily system</strong>
  <ul style="margin:0;padding-left:18px;line-height:1.6;font-size:14px;">
    {''.join(cards)}
  </ul>
</div>"""

    return {
        "pixel_id": px_id,
        "gif_url": gif_url,
        "pixel_head_html": pixel_head,
        "blog_widget_html": gif_widget,
    }
