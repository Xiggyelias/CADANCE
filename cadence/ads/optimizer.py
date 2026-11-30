"""Autonomous media-buying optimizer & Conversions API (CAPI) dispatcher.

Implements disciplined paid-social guardrails rather than naive thrashing:
  1. Learning-Phase Protection: never pause or scale before min impressions
     (1,000) or min spend floor (~1.5x target CPA).
  2. Budget Ramp Limits: cap budget changes at <= +20% per 24h cooldown so
     Meta ad sets don't reset back into Learning Limited.
  3. Objective-Aware Stop-Loss:
     - Book / Retargeting ads: pause if spend >= 2x target CPA & 0 purchases.
     - Blog Traffic ads: pause if impressions >= 1500 & CTR < 0.6%.
  4. Creative Fatigue Rotation: when frequency >= 2.8 & CTR drops or < 1.0%,
     rotate in a fresh HyperFrames archetype creative.
  5. Hard Daily Spend Cap: never exceed ad_account.daily_budget_cap_cents.
"""
from __future__ import annotations

import uuid
from typing import Any

from .. import flags
from ..db import ex, jdump, log_event, now, q, q1, rows_to_dicts
from .meta_ads import AdsError, for_ad_account
from .planner import ensure_ad_account, generate_ad_creative

MIN_IMPRESSIONS_FOR_DECISION = 1000
MAX_BUDGET_STEP = 1.20
BUDGET_COOLDOWN_S = 24 * 3600
FATIGUE_FREQUENCY = 2.8


def _parse_actions(actions: list[dict[str, Any]] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in actions or []:
        atype = str(item.get("action_type") or "")
        val = int(float(item.get("value") or 0))
        out[atype] = out.get(atype, 0) + val
    return out


def _parse_values_cents(values: list[dict[str, Any]] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in values or []:
        atype = str(item.get("action_type") or "")
        val_cents = int(round(float(item.get("value") or 0.0) * 100))
        out[atype] = out.get(atype, 0) + val_cents
    return out


def sync_ad_metrics(account_id: int) -> dict[str, Any]:
    """Pull Meta Marketing insights (or dry-run simulation) into ad_metrics."""
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    ads = rows_to_dicts(q(
        "SELECT * FROM ads WHERE account_id=? AND status IN ('ACTIVE','PAUSED')",
        (account_id,),
    ))
    if not ads:
        return {"ads": 0, "synced": 0}

    by_meta_id = {str(a["meta_ad_id"]): a for a in ads if a.get("meta_ad_id")}
    if not by_meta_id:
        return {"ads": len(ads), "synced": 0}

    insights = client.fetch_insights(level="ad", object_ids=list(by_meta_id.keys()))
    synced = 0
    t = now()
    for row in insights:
        ad = by_meta_id.get(str(row.get("ad_id") or ""))
        if not ad:
            continue
        impr = int(float(row.get("impressions") or 0))
        reach = int(float(row.get("reach") or 0))
        freq = float(row.get("frequency") or 0.0)
        spend_cents = int(round(float(row.get("spend") or 0.0) * 100))
        clicks = int(float(row.get("clicks") or 0))
        ctr = float(row.get("ctr") or 0.0) / 100.0 if float(row.get("ctr") or 0.0) > 1.0 else float(row.get("ctr") or 0.0)
        cpc_cents = float(row.get("cpc") or 0.0) * 100.0
        cpm_cents = float(row.get("cpm") or 0.0) * 100.0

        acts = _parse_actions(row.get("actions"))
        vals = _parse_values_cents(row.get("action_values"))
        lpv = acts.get("landing_page_view", 0)
        purchases = acts.get("purchase", 0) or acts.get("offsite_conversion.fb_pixel_purchase", 0)
        rev_cents = vals.get("purchase", 0) or vals.get("offsite_conversion.fb_pixel_purchase", 0)

        # Merge any locally recorded /c/<token> purchase conversions attributed to this ad
        local_conv = q1(
            """SELECT COUNT(*) AS n, COALESCE(SUM(value), 0.0) AS total
               FROM conversions WHERE account_id=? AND ad_id=?""",
            (account_id, ad["id"]),
        )
        if local_conv and int(local_conv["n"] or 0) > purchases:
            purchases = int(local_conv["n"])
            rev_cents = max(rev_cents, int(round(float(local_conv["total"] or 0.0) * 100)))

        thruplays = sum(int(float(v.get("value") or 0)) for v in (row.get("video_thruplay_watched_actions") or []))
        roas = round(rev_cents / spend_cents, 3) if spend_cents > 0 else 0.0

        ex(
            """INSERT INTO ad_metrics(
                   ad_id, ts, impressions, reach, frequency, spend_cents, clicks,
                   landing_page_views, thruplays, ctr, cpc_cents, cpm_cents,
                   purchases, purchase_value_cents, roas
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ad["id"], t, impr, reach, freq, spend_cents, clicks, lpv, thruplays,
             ctr, cpc_cents, cpm_cents, purchases, rev_cents, roas),
        )
        synced += 1

    return {"ads": len(ads), "synced": synced}


def _record_decision(
    account_id: int, *, ad_id: int | None = None, ad_set_id: int | None = None,
    action: str, reason: str, details: dict[str, Any], applied: bool,
) -> dict[str, Any]:
    t = now()
    ex(
        """INSERT INTO ad_decisions(account_id, ad_id, ad_set_id, action, reason,
               details_json, applied, ts) VALUES(?,?,?,?,?,?,?,?)""",
        (account_id, ad_id, ad_set_id, action, reason, jdump(details), 1 if applied else 0, t),
    )
    return {
        "ad_id": ad_id, "ad_set_id": ad_set_id, "action": action,
        "reason": reason, "applied": applied, **details,
    }


def _blocked_by_pause() -> bool:
    from .. import flags

    if flags.paused():
        log_event("ad optimisation skipped — system paused", scope="ads")
        return True
    return False


def evaluate_and_optimize(
    account_id: int,
    *,
    apply_changes: bool | None = None,
    rotate_on_fatigue: bool = True,
) -> dict[str, Any]:
    """Run autonomous media-buying checks and optional execution on one account."""
    if _blocked_by_pause():
        return {'evaluated': 0, 'applied': False, 'paused': True, 'decisions': []}
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    autopilot_on = bool(ad_acc["autopilot"]) or flags.ad_autopilot()
    can_apply = bool(apply_changes) if apply_changes is not None else autopilot_on

    target_cpa = max(400, int(ad_acc.get("target_cpa_cents") or 1200))
    target_roas = float(ad_acc.get("target_roas") or 2.0)
    daily_cap = max(500, int(ad_acc.get("daily_budget_cap_cents") or 2500))
    t = now()

    ads = rows_to_dicts(q(
        """SELECT a.*, s.daily_budget_cents AS set_budget_cents,
                  s.last_budget_change_at, s.meta_adset_id,
                  c.archetype, c.format AS creative_format
           FROM ads a
           JOIN ad_sets s ON s.id = a.ad_set_id
           JOIN ad_creatives c ON c.id = a.creative_id
           WHERE a.account_id=? AND a.status='ACTIVE'""",
        (account_id,),
    ))

    active_total_row = q1(
        "SELECT COALESCE(SUM(daily_budget_cents), 0) AS total FROM ad_sets WHERE account_id=? AND status='ACTIVE'",
        (account_id,),
    )
    total_active_budget = int(active_total_row["total"] or 0) if active_total_row else 0

    decisions: list[dict[str, Any]] = []

    for ad in ads:
        m = q1(
            "SELECT * FROM ad_metrics WHERE ad_id=? ORDER BY id DESC LIMIT 1",
            (ad["id"],),
        )
        if not m:
            continue
        impr = int(m["impressions"])
        freq = float(m["frequency"])
        spend = int(m["spend_cents"])
        ctr = float(m["ctr"])
        lpv = int(m["landing_page_views"])
        purchases = int(m["purchases"])
        roas = float(m["roas"])
        stage = ad["funnel_stage"]

        # Guard 1: Learning-phase protection
        min_spend_guard = max(800, int(target_cpa * 1.5))
        if impr < MIN_IMPRESSIONS_FOR_DECISION and spend < min_spend_guard:
            decisions.append(_record_decision(
                account_id, ad_id=ad["id"], ad_set_id=ad["ad_set_id"],
                action="hold_learning",
                reason=f"Learning guard: {impr} impr / ${spend/100:.2f} spend below evaluation floor",
                details={"impressions": impr, "spend_cents": spend},
                applied=False,
            ))
            continue

        # Rule A: Stop-Loss Pause
        should_pause = False
        pause_reason = ""
        if stage in ("book", "retarget"):
            if spend >= target_cpa * 2 and purchases == 0:
                should_pause = True
                pause_reason = (
                    f"Book ad spent ${spend/100:.2f} (>= 2x target CPA ${target_cpa/100:.2f}) with 0 purchases"
                )
        else:
            # Blog traffic objective: optimize CTR and cost per landing page view
            if impr >= 1500 and ctr < 0.006:
                should_pause = True
                pause_reason = f"Blog ad CTR {ctr*100:.2f}% below 0.60% floor after {impr} impressions"
            elif lpv > 0 and (spend / lpv) > max(250, target_cpa * 0.35) and ctr < 0.009:
                should_pause = True
                pause_reason = f"Cost per blog read ${(spend/lpv)/100:.2f} too high with weak CTR {ctr*100:.2f}%"

        if should_pause:
            if can_apply:
                client.update_ad(str(ad["meta_ad_id"]), status="PAUSED")
                ex("UPDATE ads SET status='PAUSED' WHERE id=?", (ad["id"],))
            decisions.append(_record_decision(
                account_id, ad_id=ad["id"], ad_set_id=ad["ad_set_id"],
                action="pause_ad", reason=pause_reason,
                details={"impressions": impr, "spend_cents": spend, "ctr": ctr, "purchases": purchases},
                applied=can_apply,
            ))
            continue

        # Rule B: Creative Fatigue Rotation
        if freq >= FATIGUE_FREQUENCY and ctr < 0.011 and rotate_on_fatigue:
            from ..content.render_hyperframes import CREATIVE_ARCHETYPES

            cur_arch = ad.get("archetype") or "blueprint_editorial"
            alts = [a for a in CREATIVE_ARCHETYPES if a != cur_arch]
            next_arch = alts[ad["id"] % len(alts)] if alts else cur_arch
            details: dict[str, Any] = {
                "frequency": freq, "ctr": ctr, "from_archetype": cur_arch, "to_archetype": next_arch,
            }
            if can_apply:
                art = q1(
                    """SELECT a.* FROM articles a
                       JOIN sources s ON s.id = a.source_id
                       WHERE s.account_id=? AND a.topic=?
                       ORDER BY a.published_at DESC, a.id DESC LIMIT 1""",
                    (account_id, ad["topic"]),
                )
                fresh_cr = generate_ad_creative(
                    account_id,
                    funnel_stage=stage,
                    topic=ad["topic"],
                    article=dict(art) if art else None,
                    archetype=next_arch,
                    render_media=False,
                )
                client.update_ad(str(ad["meta_ad_id"]), creative_id=fresh_cr["meta_creative_id"])
                ex(
                    "UPDATE ads SET creative_id=?, last_rotated_at=? WHERE id=?",
                    (fresh_cr["id"], t, ad["id"]),
                )
                details["new_creative_id"] = fresh_cr["id"]
            decisions.append(_record_decision(
                account_id, ad_id=ad["id"], ad_set_id=ad["ad_set_id"],
                action="rotate_creative",
                reason=f"Frequency {freq:.2f} >= {FATIGUE_FREQUENCY} with low CTR {ctr*100:.2f}% → swap to {next_arch}",
                details=details,
                applied=can_apply,
            ))
            continue

        # Rule C: Winner Budget Scaling (<= +20%, 24h cooldown, daily_cap enforced)
        winner = (
            (stage in ("book", "retarget") and purchases >= 1 and roas >= target_roas)
            or (stage == "blog" and ctr >= 0.018 and lpv >= 15)
        )
        if winner:
            last_chg = int(ad.get("last_budget_change_at") or 0)
            if t - last_chg < BUDGET_COOLDOWN_S:
                decisions.append(_record_decision(
                    account_id, ad_id=ad["id"], ad_set_id=ad["ad_set_id"],
                    action="scale_deferred_cooldown",
                    reason="Winner meets scale criteria, waiting 24h Meta learning cooldown",
                    details={"roas": roas, "ctr": ctr, "purchases": purchases},
                    applied=False,
                ))
                continue

            cur_b = int(ad["set_budget_cents"])
            proposed = int(round(cur_b * MAX_BUDGET_STEP))
            headroom = max(0, daily_cap - total_active_budget)
            new_b = cur_b + min(proposed - cur_b, headroom)
            if new_b > cur_b:
                if can_apply:
                    client.update_adset(str(ad["meta_adset_id"]), daily_budget_cents=new_b)
                    ex(
                        "UPDATE ad_sets SET daily_budget_cents=?, last_budget_change_at=? WHERE id=?",
                        (new_b, t, ad["ad_set_id"]),
                    )
                    total_active_budget += (new_b - cur_b)
                decisions.append(_record_decision(
                    account_id, ad_id=ad["id"], ad_set_id=ad["ad_set_id"],
                    action="scale_up",
                    reason=f"Winner ({'ROAS ' + str(roas) + 'x' if purchases else f'CTR {ctr*100:.2f}%'}): +{(new_b-cur_b)*100//cur_b}% budget",
                    details={"old_budget_cents": cur_b, "new_budget_cents": new_b, "roas": roas, "ctr": ctr},
                    applied=can_apply,
                ))

    if decisions:
        log_event(
            f"ads optimizer evaluated {len(ads)} active ads → {len(decisions)} decision(s) "
            f"(applied={can_apply})",
            scope="ads",
        )
    return {
        "evaluated": len(ads),
        "applied": can_apply,
        "decisions": decisions,
    }


def dispatch_capi_event(
    account_id: int,
    *,
    event_name: str,
    event_id: str = "",
    source_url: str = "",
    value: float = 0.0,
    currency: str = "USD",
    ad_id: int | None = None,
    user_data: dict[str, Any] | None = None,
    custom_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue and send a deduplicated Meta Conversions API server event."""
    ad_acc = ensure_ad_account(account_id)
    client = for_ad_account(ad_acc)
    eid = event_id or f"cad_{event_name.lower()}_{uuid.uuid4().hex[:12]}"

    # Idempotency check
    dup = q1("SELECT * FROM capi_events WHERE event_id=?", (eid,))
    if dup:
        return dict(dup)

    ev_time = now()
    cd = dict(custom_data or {})
    if value > 0:
        cd.setdefault("value", round(float(value), 2))
        cd.setdefault("currency", currency)

    payload = {
        "event_name": event_name,
        "event_time": ev_time,
        "event_id": eid,
        "event_source_url": source_url,
        "action_source": "website",
        "user_data": dict(user_data or {}),
        "custom_data": cd,
    }
    status = "mock"
    resp_obj: dict[str, Any] = {}
    try:
        resp_obj = client.send_capi_events([payload], pixel_id=ad_acc.get("pixel_id") or "")
        status = "mock" if flags.ad_dry_run() or ad_acc.get("mode") == "mock" else "sent"
    except AdsError as exc:
        status = "error"
        resp_obj = {"error": str(exc)[:300]}

    ex(
        """INSERT INTO capi_events(
               account_id, event_id, event_name, event_time, source_url,
               value_cents, currency, ad_id, payload_json, status, response_json, created_at
           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (account_id, eid, event_name, ev_time, source_url[:300],
         int(round(value * 100)), currency, ad_id, jdump(payload), status,
         jdump(resp_obj), ev_time),
    )
    row = q1("SELECT * FROM capi_events WHERE event_id=?", (eid,))
    return dict(row) if row else {}
