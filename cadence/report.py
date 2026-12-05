"""Executive Pitch & Shareable Results Engine.

Assembles verified account performance, produced Reels & Carousels, Viral Sound
Zone stats, Comment-to-DM conversion funnels, and Paid Ads ROI into:
  - JSON summary (`build_pitch_report`)
  - Shareable dark/light editorial standalone HTML report (`/r/<token>`)
  - Copyable Markdown pitch deck (`render_report_markdown` / `python run.py report`)
"""
from __future__ import annotations

import hashlib
import hmac
import html as _html
import pathlib
from typing import Any

from .config import settings
from .content import atomizer, audio, strategy
from .db import jload, now, q, q1, rows_to_dicts
from .funnel import links as flinks
from .growth import dm


def report_token(account_id: int) -> str:
    """Stable signed token for read-only public share URLs (/r/<token>)."""
    key = (settings().secret_key or "cadence-local").encode()
    return hmac.new(key, f"report:{account_id}".encode(), hashlib.sha256).hexdigest()[:20]


def resolve_report_account(token: str) -> dict[str, Any] | None:
    for acct in rows_to_dicts(q("SELECT * FROM accounts ORDER BY id ASC")):
        if hmac.compare_digest(report_token(int(acct["id"])), token):
            return acct
    return None


def _media_url(path_str: str) -> str:
    if not path_str:
        return ""
    return f"/m/{pathlib.Path(path_str).name}"


def build_pitch_report(account_id: int, days: int = 30) -> dict[str, Any]:
    """Compile production output, engagement metrics, DM funnel, and pitch copy."""
    acct = q1("SELECT * FROM accounts WHERE id=?", (account_id,))
    if not acct:
        raise ValueError(f"account {account_id} not found")
    acct_d = dict(acct)
    brand = jload(acct_d.get("brand_json"), {}) or {}
    since = now() - days * 86400

    lib = atomizer.library_stats(account_id)
    au = audio.library_status(account_id)
    viral_tracks = audio.viral_now(account_id, limit=6)
    funnel = dm.funnel_stats(account_id, days=days)
    rev = flinks.revenue_summary(account_id, days=days)
    mix = strategy.current_format_mix(account_id)

    fmt_counts = {
        r["format"]: int(r["n"])
        for r in q(
            "SELECT format, COUNT(*) n FROM posts WHERE account_id=? GROUP BY format",
            (account_id,),
        )
    }
    status_counts = {
        r["status"]: int(r["n"])
        for r in q(
            "SELECT status, COUNT(*) n FROM posts WHERE account_id=? GROUP BY status",
            (account_id,),
        )
    }
    uniq_row = q1(
        """SELECT COUNT(DISTINCT story_fp) u FROM posts
            WHERE account_id=? AND format='reel' AND story_fp != ''""",
        (account_id,),
    )
    unique_reels = int(uniq_row["u"] or 0) if uniq_row else 0

    perf = q1(
        """SELECT COUNT(DISTINCT p.id) posts_measured,
                  COALESCE(SUM(m.reach), 0) reach,
                  COALESCE(SUM(m.impressions), 0) impressions,
                  COALESCE(SUM(m.likes), 0) likes,
                  COALESCE(SUM(m.comments), 0) comments,
                  COALESCE(SUM(m.saves), 0) saves,
                  COALESCE(SUM(m.shares), 0) shares,
                  COALESCE(SUM(CASE WHEN m.views_available=1 THEN m.plays ELSE 0 END), 0) plays,
                  COUNT(CASE WHEN p.format='reel' AND m.views_available=1 THEN 1 END) measured_reels,
                  COALESCE(SUM(m.replays), 0) replays,
                  COALESCE(AVG(NULLIF(m.watch_s, 0)), 0) avg_watch_s
             FROM posts p
             JOIN metrics m ON m.id = (
                   SELECT id FROM metrics WHERE post_id = p.id
                    ORDER BY captured_at DESC LIMIT 1)
            WHERE p.account_id=?""",
        (account_id,),
    )
    perf_d = dict(perf) if perf else {}

    ads_row = q1(
        """SELECT COUNT(DISTINCT a.id) ads_count,
                  COALESCE(SUM(m.spend_cents), 0) spend_cents,
                  COALESCE(SUM(m.impressions), 0) impressions,
                  COALESCE(SUM(m.clicks), 0) clicks,
                  COALESCE(SUM(m.purchases), 0) purchases,
                  COALESCE(SUM(m.purchase_value_cents), 0) rev_cents
             FROM ads a
             LEFT JOIN ad_metrics m ON m.id = (
                   SELECT id FROM ad_metrics WHERE ad_id = a.id
                    ORDER BY ts DESC LIMIT 1)
            WHERE a.account_id=?""",
        (account_id,),
    )
    ads_d = dict(ads_row) if ads_row else {}
    ad_spend = float(ads_d.get("spend_cents") or 0) / 100.0
    ad_rev = float(ads_d.get("rev_cents") or 0) / 100.0
    ad_roas = round(ad_rev / ad_spend, 2) if ad_spend > 0 else 0.0

    showcases: list[dict[str, Any]] = []
    for r in rows_to_dicts(q(
        """SELECT id, format, topic, title, status, media_json, gif_path, audio_json, cta_keyword
             FROM posts
            WHERE account_id=? AND status IN ('awaiting_approval','approved','ready','published')
              AND (media_json != '[]' OR gif_path != '')
            ORDER BY (CASE WHEN gif_path != '' THEN 0 ELSE 1 END), id DESC
            LIMIT 8""",
        (account_id,),
    )):
        media = jload(r.get("media_json"), []) or []
        audio_info = jload(r.get("audio_json"), {}) or {}
        thumb_src = r.get("gif_path") or (media[0] if media and not str(media[0]).endswith(".mp4") else "")
        showcases.append({
            "id": r["id"],
            "format": r["format"],
            "topic": r["topic"],
            "title": r["title"],
            "status": r["status"],
            "cta_keyword": r["cta_keyword"],
            "media_urls": [_media_url(m) for m in media],
            "gif_url": _media_url(r.get("gif_path", "")),
            "thumb_url": _media_url(thumb_src),
            "audio_label": audio_info.get("preview_title") or audio_info.get("title") or "",
        })

    pub_url = settings().public_url.rstrip("/")
    tok = report_token(account_id)
    share_url = f"{pub_url}/r/{tok}"
    products = brand.get("products") or []

    pitch_lines = [
        f"Cadence Autonomous Instagram & Funnel Results — @{acct_d['handle']}",
        f"Engineered for {acct_d.get('display_name') or acct_d['handle']} ({acct_d.get('posts_per_day', 15.0):.1f} posts/day · blog-to-Reels + Carousel + Comment-to-DM funnel).",
        "",
        f"• Content Library: {lib.get('articles', 0)} blog articles atomised into {lib.get('atoms_total', 0)} reusable hooks, tips & myth breakdowns ({lib.get('atoms_unused', 0)} untouched).",
        f"• Production Output: {fmt_counts.get('reel', 0)} Reels ({unique_reels} unique story fingerprints tracked), {fmt_counts.get('carousel', 0)} Carousels, {status_counts.get('planned', 0) + status_counts.get('awaiting_approval', 0) + status_counts.get('approved', 0)} queued/ready.",
        f"• Audio & Retention: {au.get('trending_now', 0)} trending Instagram tracks indexed · {au.get('local_tracks', 0)} commercial-safe beats · synced AI narration + smooth loop closure.",
        f"• Measured Engagement: {int(perf_d.get('reach') or 0):,} total reach · {int(perf_d.get('saves') or 0):,} saves · {int(perf_d.get('shares') or 0):,} sends · {int(perf_d.get('replays') or 0):,} loop replays.",
        f"• Conversion Funnel: {len(products)} digital guides wired via Comment-to-DM ({len(funnel.get('rules') or [])} active keyword triggers, {funnel.get('dms_sent', 0)} DMs sent) → {rev.get('clicks', 0)} tracked clicks · {rev.get('sales', 0)} attributed sales (${rev.get('revenue', 0.0):.2f}).",
        f"• Live Showcase Link: {share_url}",
    ]

    return {
        "account": {
            "id": acct_d["id"],
            "handle": acct_d["handle"],
            "display_name": acct_d.get("display_name") or acct_d["handle"],
        "posts_per_day": acct_d.get("posts_per_day", 15.0),
            "products_count": len(products),
        },
        "share_url": share_url,
        "report_token": tok,
        "production": {
            "articles": lib.get("articles", 0),
            "atoms_total": lib.get("atoms_total", 0),
            "atoms_unused": lib.get("atoms_unused", 0),
            "by_format": fmt_counts,
            "by_status": status_counts,
            "unique_reels": unique_reels,
            "format_mix": mix,
        },
        "audio": {
            "trending_now": au.get("trending_now", 0),
            "local_tracks": au.get("local_tracks", 0),
            "top_viral": viral_tracks,
        },
        "performance": {
            "posts_measured": int(perf_d.get("posts_measured") or 0),
            "reach": int(perf_d.get("reach") or 0),
            "impressions": int(perf_d.get("impressions") or 0),
            "saves": int(perf_d.get("saves") or 0),
            "shares": int(perf_d.get("shares") or 0),
            "likes": int(perf_d.get("likes") or 0),
            "plays": int(perf_d.get("plays") or 0),
            "measured_reels": int(perf_d.get("measured_reels") or 0),
            "replays": int(perf_d.get("replays") or 0),
            "avg_watch_s": round(float(perf_d.get("avg_watch_s") or 0.0), 1),
        },
        "funnel": {
            "rules_count": len(funnel.get("rules") or []),
            "dms_sent": funnel.get("dms_sent", 0),
            "clicks": rev.get("clicks", 0),
            "sales": rev.get("sales", 0),
            "revenue": rev.get("revenue", 0.0),
            "cvr": rev.get("cvr", 0.0),
            "keywords": [r["keyword"] for r in (funnel.get("rules") or [])],
        },
        "ads": {
            "ads_count": int(ads_d.get("ads_count") or 0),
            "spend": round(ad_spend, 2),
            "impressions": int(ads_d.get("impressions") or 0),
            "clicks": int(ads_d.get("clicks") or 0),
            "purchases": int(ads_d.get("purchases") or 0),
            "revenue": round(ad_rev, 2),
            "roas": ad_roas,
        },
        "showcases": showcases,
        "arms": strategy.leaderboard(account_id, limit=8),
        "pitch_text": "\n".join(pitch_lines),
    }


def render_report_markdown(account_id: int) -> str:
    rep = build_pitch_report(account_id)
    acct = rep["account"]
    prod = rep["production"]
    perf = rep["performance"]
    fun = rep["funnel"]
    ads = rep["ads"]
    lines = [
        f"# @{acct['handle']} — Performance & Growth Pitch",
        "",
        rep["pitch_text"],
        "",
        "## Funnel & Channel Summary",
        "| Metric | Value |",
        "|---|---|",
        f"| Ingested Articles / Atoms | {prod['articles']} articles / {prod['atoms_total']} pieces |",
        f"| Reels Created (Unique Story FPs) | {prod['by_format'].get('reel', 0)} ({prod['unique_reels']} unique) |",
        f"| Carousels Created | {prod['by_format'].get('carousel', 0)} |",
        f"| Total Measured Reach | {perf['reach']:,} |",
        f"| Saves / Sends / Replays | {perf['saves']:,} / {perf['shares']:,} / {perf['replays']:,} |",
        f"| Comment-to-DM Triggers | {fun['rules_count']} ({', '.join(fun['keywords'])}) |",
        f"| Tracked Clicks / Sales / Revenue | {fun['clicks']:,} / {fun['sales']:,} / ${fun['revenue']:.2f} |",
        f"| Paid Ads Revenue / ROAS | ${ads['revenue']:.2f} / {ads['roas']:.2f}x |",
        "",
        "## Rendered Showcase Pieces",
    ]
    for sc in rep["showcases"]:
        lines.append(
            f"- **#{sc['id']} [{sc['format']} · {sc['topic']}]** {sc['title']} "
            + (f"(CTA `{sc['cta_keyword']}`)" if sc["cta_keyword"] else "")
        )
    return "\n".join(lines) + "\n"


def render_report_html(account_id: int) -> str:
    """Standalone printable shareable results deck for partners or stakeholders."""
    rep = build_pitch_report(account_id)
    acct = rep["account"]
    prod = rep["production"]
    perf = rep["performance"]
    fun = rep["funnel"]
    ads = rep["ads"]
    au = rep["audio"]

    showcase_cards = ""
    for sc in rep["showcases"]:
        media_tag = (
            f'<img src="{_html.escape(sc["thumb_url"])}" alt="" style="width:100%;height:260px;object-fit:cover;border-radius:10px;background:#0e1014">'
            if sc["thumb_url"] else
            '<div style="height:260px;border-radius:10px;background:#14171d;display:flex;align-items:center;justify-content:center;color:#7b828c;font-size:12px">MP4 Ready</div>'
        )
        kw = f'<span class="tag">{_html.escape(sc["cta_keyword"])}</span>' if sc["cta_keyword"] else ""
        aud = f'<div class="sub">♪ {_html.escape(sc["audio_label"])}</div>' if sc["audio_label"] else ""
        showcase_cards += f"""
        <div class="card">
          {media_tag}
          <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;gap:6px">
            <span class="tag">{_html.escape(sc["format"])} · {_html.escape(sc["topic"])}</span>
            {kw}
          </div>
          <div style="font-weight:600;margin-top:8px;font-size:14px;line-height:1.35">{_html.escape(sc["title"][:95])}</div>
          {aud}
        </div>"""

    viral_rows = "".join(
        f'<tr><td>{_html.escape(t.get("title") or t["audio_id"])}</td>'
        f'<td>{_html.escape(t.get("audio_type", "music"))}</td>'
        f'<td class="num">#{t.get("trending_rank", 0)}</td></tr>'
        for t in au["top_viral"][:5]
    ) or '<tr><td colspan="3" class="sub">Connect Meta Facebook Login to pull live Audio API charts</td></tr>'

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>@{_html.escape(acct["handle"])} — Cadence Growth &amp; Results Pitch</title>
<style>
  :root {{ --bg:#0b0d11; --card:#141820; --line:#232934; --ink:#f3f5f8; --muted:#97a1b1; --acc:#26d07c; --gold:#f6c844; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; padding:32px 20px 64px; }}
  .wrap {{ max-width:1080px; margin:0 auto; }}
  .hdr {{ display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:16px; border-bottom:1px solid var(--line); padding-bottom:20px; margin-bottom:26px; }}
  h1 {{ margin:0; font-size:28px; letter-spacing:-0.02em; }}
  .kicker {{ font-size:11px; letter-spacing:0.18em; text-transform:uppercase; color:var(--acc); font-weight:700; margin-bottom:6px; }}
  .sub {{ color:var(--muted); font-size:13px; margin-top:4px; }}
  .grid4 {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:14px; margin-bottom:26px; }}
  .kpi {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px; }}
  .kpi .lbl {{ font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:0.08em; }}
  .kpi .val {{ font-size:28px; font-weight:700; margin-top:4px; }}
  .pitch {{ background:var(--card); border:1px solid var(--line); border-left:4px solid var(--acc); border-radius:14px; padding:20px; margin-bottom:26px; white-space:pre-line; font-size:14.5px; }}
  .sec {{ font-size:18px; font-weight:650; margin:28px 0 12px; }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:14px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:12px; }}
  .tag {{ display:inline-block; background:#1e2633; color:var(--acc); font-size:11px; font-weight:650; padding:3px 9px; border-radius:999px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border:1px solid var(--line); border-radius:14px; overflow:hidden; }}
  th, td {{ padding:11px 14px; border-bottom:1px solid var(--line); text-align:left; font-size:13.5px; }}
  th {{ color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:0.08em; }}
  .num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .btn {{ background:var(--acc); color:#052216; border:0; border-radius:9px; padding:9px 16px; font-weight:700; cursor:pointer; font-size:13px; }}
  @media print {{ .no-print {{ display:none; }} body {{ background:#fff; color:#111; }} .card,.kpi,.pitch,table {{ border-color:#ddd; background:#fff; }} }}
</style></head>
<body><div class="wrap">
  <div class="hdr">
    <div>
      <div class="kicker">Autonomous Instagram &amp; Revenue Engine</div>
      <h1>@{_html.escape(acct["handle"])} — Results &amp; Growth Pitch</h1>
      <div class="sub">{_html.escape(acct["display_name"])} · Configured at {acct["posts_per_day"]:.1f} posts/day · {acct["products_count"]} product funnels active</div>
    </div>
    <button class="btn no-print" onclick="window.print()">Print / Save PDF</button>
  </div>

  <div class="grid4">
    <div class="kpi"><div class="lbl">Content Output</div><div class="val">{prod["by_format"].get("reel", 0)} Reels · {prod["by_format"].get("carousel", 0)} Carousels</div><div class="sub">{prod["unique_reels"]} unique Reel story arcs · {prod["articles"]} articles</div></div>
    <div class="kpi"><div class="lbl">Measured Reach</div><div class="val" style="color:var(--acc)">{perf["reach"]:,}</div><div class="sub">{perf["saves"]:,} saves · {perf["shares"]:,} sends · {perf["replays"]:,} replays</div></div>
    <div class="kpi"><div class="lbl">DM &amp; Link Funnel</div><div class="val">{fun["dms_sent"]} DMs → {fun["clicks"]} Clicks</div><div class="sub">{fun["rules_count"]} keyword triggers ({_html.escape(", ".join(fun["keywords"][:4]))})</div></div>
    <div class="kpi"><div class="lbl">Attributed Revenue</div><div class="val" style="color:var(--gold)">${fun["revenue"] + ads["revenue"]:.2f}</div><div class="sub">{fun["sales"]} organic sales · {ads["roas"]:.2f}x Ads ROAS</div></div>
  </div>

  <div class="pitch">{_html.escape(rep["pitch_text"])}</div>

  <div class="sec">Produced Reels &amp; Carousels</div>
  <div class="cards">{showcase_cards or '<div class="card"><div class="sub">No rendered previews cached yet.</div></div>'}</div>

  <div class="sec">Viral Sound Zone &amp; Strategy Proof</div>
  <table>
    <thead><tr><th>Trending Track</th><th>Type</th><th class="num">Chart Rank</th></tr></thead>
    <tbody>{viral_rows}</tbody>
  </table>
</div></body></html>"""
