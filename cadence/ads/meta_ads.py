"""Meta Marketing API v22.0 + Conversions API (CAPI) client and offline simulator.

Why both a live HTTP client and MockAdsClient live side-by-side:
Cadence defaults to `ad_dry_run=True`. That lets you plan blog-first + book-sales
campaigns, validate targeting payloads, upload HyperFrames Reels & .gif creatives,
simulate delivery/ROAS telemetry, and exercise stop-loss/scale/fatigue rules
before a single cent touches a Meta ad account.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import time
from typing import Any

import httpx

from ..config import decrypt, settings
from ..db import jdump, jload, q1


class AdsError(RuntimeError):
    pass


class AdsAuthError(AdsError):
    pass


def sha256_norm(value: str) -> str:
    cleaned = (value or "").strip().lower()
    if not cleaned:
        return ""
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()


def normalize_capi_event(event: dict[str, Any]) -> dict[str, Any]:
    """Prepare a Meta Conversions API v22.0 event payload with hashed PII."""
    ud_in = dict(event.get("user_data") or {})
    ud: dict[str, Any] = {}
    if ud_in.get("email"):
        ud["em"] = [sha256_norm(str(ud_in["email"]))]
    if ud_in.get("phone"):
        digits = "".join(ch for ch in str(ud_in["phone"]) if ch.isdigit())
        if digits:
            ud["ph"] = [sha256_norm(digits)]
    if ud_in.get("external_id"):
        ud["external_id"] = [sha256_norm(str(ud_in["external_id"]))]
    for raw_key in ("client_ip_address", "client_user_agent", "fbc", "fbp"):
        if ud_in.get(raw_key):
            ud[raw_key] = str(ud_in[raw_key])

    out: dict[str, Any] = {
        "event_name": str(event.get("event_name") or "ViewContent"),
        "event_time": int(event.get("event_time") or time.time()),
        "event_id": str(event.get("event_id") or f"cad-{int(time.time() * 1000)}"),
        "action_source": str(event.get("action_source") or "website"),
        "user_data": ud,
    }
    if event.get("event_source_url"):
        out["event_source_url"] = str(event["event_source_url"])
    custom_data = dict(event.get("custom_data") or {})
    if custom_data:
        out["custom_data"] = custom_data
    return out


class MetaAdsClient:
    """HTTP client for Meta Graph Marketing API v22.0 + Conversions API."""

    def __init__(
        self,
        *,
        ad_account_id: str,
        access_token: str,
        pixel_id: str = "",
        capi_token: str = "",
        page_id: str = "",
        ig_user_id: str = "",
        graph_version: str = "",
    ) -> None:
        raw_act = (ad_account_id or "").strip()
        self.ad_account_id = raw_act if raw_act.startswith("act_") or not raw_act else f"act_{raw_act}"
        self.access_token = access_token
        self.pixel_id = str(pixel_id or "").strip()
        self.capi_token = capi_token or access_token
        self.page_id = str(page_id or "").strip()
        self.ig_user_id = str(ig_user_id or "").strip()
        self.graph_version = graph_version or settings().graph_version
        self.base_url = f"https://graph.facebook.com/{self.graph_version}"

    def _request(self, method: str, path: str, *, params: dict | None = None,
                 data: dict | None = None, json_body: dict | None = None,
                 files: dict | None = None, timeout: float = 30.0) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        p = dict(params or {})
        d = dict(data or {})
        if method.upper() == "GET":
            p.setdefault("access_token", self.access_token)
        elif json_body is not None:
            p.setdefault("access_token", self.access_token)
        else:
            d.setdefault("access_token", self.access_token)

        with httpx.Client(timeout=timeout) as client:
            resp = client.request(method, url, params=p, data=d or None,
                                  json=json_body, files=files)
        try:
            body = resp.json()
        except Exception:
            body = {"raw": resp.text}

        if resp.status_code >= 400 or "error" in body:
            err = body.get("error") or {}
            msg = err.get("message") or resp.text[:300]
            code = int(err.get("code") or resp.status_code)
            if code in (190, 102) or resp.status_code == 401:
                raise AdsAuthError(f"Meta Ads auth error ({code}): {msg}")
            raise AdsError(f"Meta Ads API error ({code}): {msg}")
        return body

    def validate_account(self) -> dict[str, Any]:
        if not self.ad_account_id or not self.access_token:
            raise AdsAuthError("ad_account_id and access_token are required")
        return self._request(
            "GET", self.ad_account_id,
            params={"fields": "id,name,account_status,currency,spend_cap,amount_spent"},
        )

    def search_interests(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        body = self._request(
            "GET", "search",
            params={"type": "adinterest", "q": query, "limit": limit},
        )
        return list(body.get("data") or [])

    def reach_estimate(self, targeting_spec: dict[str, Any]) -> dict[str, Any]:
        body = self._request(
            "GET", f"{self.ad_account_id}/reachestimate",
            params={"targeting_spec": jdump(targeting_spec)},
        )
        data = body.get("data") or {}
        if isinstance(data, list) and data:
            data = data[0]
        return {
            "users_lower_bound": int(data.get("users_lower_bound") or 0),
            "users_upper_bound": int(data.get("users_upper_bound") or 0),
        }

    def create_custom_audience(self, spec: dict[str, Any]) -> dict[str, Any]:
        payload = {"name": spec["name"], "subtype": spec["subtype"]}
        for k in ("retention_days", "pixel_id", "prefill", "origin_audience_id"):
            if k in spec and spec[k] is not None:
                payload[k] = spec[k]
        if "rule" in spec:
            payload["rule"] = json.dumps(spec["rule"])
        if "lookalike_spec" in spec:
            payload["lookalike_spec"] = json.dumps(spec["lookalike_spec"])
        return self._request("POST", f"{self.ad_account_id}/customaudiences", data=payload)

    def create_campaign(
        self,
        *,
        name: str,
        objective: str,
        daily_budget_cents: int = 0,
        status: str = "PAUSED",
        special_ad_categories: list[str] | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": name,
            "objective": objective,
            "status": status,
            "special_ad_categories": json.dumps(special_ad_categories or []),
            "is_adset_budget_sharing_enabled": "false" if not daily_budget_cents else "true",
        }
        if daily_budget_cents > 0:
            data["daily_budget"] = str(int(daily_budget_cents))
        return self._request("POST", f"{self.ad_account_id}/campaigns", data=data)

    def update_campaign(
        self, campaign_id: str, *, status: str | None = None,
        daily_budget_cents: int | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if status is not None:
            data["status"] = status
        if daily_budget_cents is not None:
            data["daily_budget"] = str(int(daily_budget_cents))
        return self._request("POST", campaign_id, data=data)

    def create_adset(
        self,
        *,
        campaign_id: str,
        name: str,
        optimization_goal: str,
        daily_budget_cents: int,
        targeting_spec: dict[str, Any],
        billing_event: str = "IMPRESSIONS",
        promoted_object: dict[str, Any] | None = None,
        status: str = "PAUSED",
        bid_strategy: str = "LOWEST_COST_WITHOUT_CAP",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": name,
            "campaign_id": campaign_id,
            "optimization_goal": optimization_goal,
            "billing_event": billing_event,
            "bid_strategy": bid_strategy,
            "daily_budget": str(int(daily_budget_cents)),
            "targeting": json.dumps(targeting_spec),
            "status": status,
        }
        if promoted_object:
            data["promoted_object"] = json.dumps(promoted_object)
        return self._request("POST", f"{self.ad_account_id}/adsets", data=data)

    def update_adset(
        self, adset_id: str, *, status: str | None = None,
        daily_budget_cents: int | None = None,
        targeting_spec: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if status is not None:
            data["status"] = status
        if daily_budget_cents is not None:
            data["daily_budget"] = str(int(daily_budget_cents))
        if targeting_spec is not None:
            data["targeting"] = json.dumps(targeting_spec)
        return self._request("POST", adset_id, data=data)

    def upload_video(self, file_path: str, title: str = "") -> dict[str, Any]:
        p = pathlib.Path(file_path)
        if not p.exists():
            raise AdsError(f"video file not found: {file_path}")
        with p.open("rb") as fh:
            res = self._request(
                "POST", f"{self.ad_account_id}/advideos",
                data={"title": title or p.stem},
                files={"source": (p.name, fh, "video/mp4")},
                timeout=120.0,
            )
        return {"id": str(res.get("id") or "")}

    def upload_image(self, file_path: str) -> dict[str, Any]:
        p = pathlib.Path(file_path)
        if not p.exists():
            raise AdsError(f"image/gif file not found: {file_path}")
        mime = "image/gif" if p.suffix.lower() == ".gif" else "image/png"
        with p.open("rb") as fh:
            res = self._request(
                "POST", f"{self.ad_account_id}/adimages",
                files={"filename": (p.name, fh, mime)},
                timeout=60.0,
            )
        imgs = res.get("images") or {}
        first = next(iter(imgs.values()), {}) if isinstance(imgs, dict) else {}
        return {"hash": str(first.get("hash") or "")}

    def build_creative_payload(
        self,
        *,
        name: str,
        page_id: str,
        ig_user_id: str,
        primary_text: str,
        headline: str,
        link_url: str,
        cta_type: str = "LEARN_MORE",
        video_id: str = "",
        image_hash: str = "",
        thumb_url: str = "",
    ) -> dict[str, Any]:
        story_spec: dict[str, Any] = {"page_id": str(page_id or self.page_id)}
        if ig_user_id or self.ig_user_id:
            story_spec["instagram_user_id"] = str(ig_user_id or self.ig_user_id)

        if video_id:
            vdata: dict[str, Any] = {
                "video_id": str(video_id),
                "message": primary_text,
                "title": headline,
                "call_to_action": {"type": cta_type, "value": {"link": link_url}},
            }
            if image_hash:
                vdata["image_hash"] = image_hash
            elif thumb_url:
                vdata["image_url"] = thumb_url
            story_spec["video_data"] = vdata
        else:
            ldata: dict[str, Any] = {
                "link": link_url,
                "message": primary_text,
                "name": headline,
                "call_to_action": {"type": cta_type, "value": {"link": link_url}},
            }
            if image_hash:
                ldata["image_hash"] = image_hash
            story_spec["link_data"] = ldata

        return {"name": name, "object_story_spec": story_spec}

    def create_ad_creative(self, **kwargs: Any) -> dict[str, Any]:
        payload = self.build_creative_payload(**kwargs)
        return self._request(
            "POST", f"{self.ad_account_id}/adcreatives",
            data={
                "name": payload["name"],
                "object_story_spec": json.dumps(payload["object_story_spec"]),
            },
        )

    def create_ad(
        self,
        *,
        name: str,
        adset_id: str,
        creative_id: str,
        pixel_id: str = "",
        status: str = "PAUSED",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": name,
            "adset_id": adset_id,
            "creative": json.dumps({"creative_id": creative_id}),
            "status": status,
        }
        px = pixel_id or self.pixel_id
        if px:
            data["tracking_specs"] = json.dumps([
                {"action.type": ["offsite_conversion"], "fb_pixel": [str(px)]}
            ])
        return self._request("POST", f"{self.ad_account_id}/ads", data=data)

    def update_ad(
        self, ad_id: str, *, status: str | None = None,
        creative_id: str | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if status is not None:
            data["status"] = status
        if creative_id is not None:
            data["creative"] = json.dumps({"creative_id": creative_id})
        return self._request("POST", ad_id, data=data)

    def fetch_insights(
        self, *, level: str = "ad", object_ids: list[str] | None = None,
        date_preset: str = "last_7d",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "level": level,
            "date_preset": date_preset,
            "fields": (
                "campaign_id,adset_id,ad_id,impressions,reach,frequency,"
                "spend,clicks,ctr,cpc,cpm,actions,action_values,"
                "video_thruplay_watched_actions"
            ),
            "limit": 100,
        }
        if object_ids:
            params["filtering"] = json.dumps([
                {"field": f"{level}.id", "operator": "IN", "value": object_ids}
            ])
        body = self._request("GET", f"{self.ad_account_id}/insights", params=params)
        return list(body.get("data") or [])

    def send_capi_events(
        self, events: list[dict[str, Any]], *, test_event_code: str = "",
        pixel_id: str = "",
    ) -> dict[str, Any]:
        px = pixel_id or self.pixel_id
        if not px:
            raise AdsError("pixel_id required for Conversions API")
        payload: dict[str, Any] = {
            "data": [normalize_capi_event(e) for e in events],
        }
        if test_event_code:
            payload["test_event_code"] = test_event_code
        return self._request(
            "POST", f"{px}/events",
            params={"access_token": self.capi_token},
            json_body=payload,
        )


class MockAdsClient(MetaAdsClient):
    """Deterministic offline Meta Ads & CAPI simulator for dry-run & testing."""

    def __init__(self, ad_account_id: str = "act_mock_bbb",
                 pixel_id: str = "px_mock_bbb",
                 page_id: str = "pg_mock_bbb",
                 ig_user_id: str = "17841400000000000") -> None:
        super().__init__(
            ad_account_id=ad_account_id or "act_mock_bbb",
            access_token="mock_token",
            pixel_id=pixel_id or "px_mock_bbb",
            capi_token="mock_capi",
            page_id=page_id or "pg_mock_bbb",
            ig_user_id=ig_user_id or "17841400000000000",
        )
        self._seq = 1000

    def _next(self, prefix: str) -> str:
        self._seq += 1
        return f"mock_{prefix}_{int(time.time()) % 10000}_{self._seq}"

    def validate_account(self) -> dict[str, Any]:
        return {
            "id": self.ad_account_id,
            "name": "Balance Body Blueprint (Dry-Run)",
            "account_status": 1,
            "currency": "USD",
            "mode": "mock",
        }

    def search_interests(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        base = abs(hash(query.lower())) % 10_000_000 + 6003000000000
        return [{
            "id": str(base),
            "name": query,
            "audience_size_lower_bound": 2_400_000,
            "audience_size_upper_bound": 18_500_000,
            "path": ["Interests", "Fitness and wellness", query],
        }]

    def reach_estimate(self, targeting_spec: dict[str, Any]) -> dict[str, Any]:
        custom = len(targeting_spec.get("custom_audiences") or [])
        if custom:
            return {"users_lower_bound": 45_000, "users_upper_bound": 180_000}
        return {"users_lower_bound": 1_800_000, "users_upper_bound": 6_400_000}

    def create_custom_audience(self, spec: dict[str, Any]) -> dict[str, Any]:
        return {"id": self._next("aud"), "name": spec.get("name", "")}

    def create_campaign(self, *, name: str, objective: str, daily_budget_cents: int = 0,
                        status: str = "PAUSED", special_ad_categories: list[str] | None = None) -> dict[str, Any]:
        return {"id": self._next("cmp"), "name": name, "objective": objective, "status": status}

    def update_campaign(self, campaign_id: str, *, status: str | None = None,
                        daily_budget_cents: int | None = None) -> dict[str, Any]:
        return {"id": campaign_id, "success": True}

    def create_adset(self, **kwargs: Any) -> dict[str, Any]:
        return {"id": self._next("as"), "success": True}

    def update_adset(self, adset_id: str, **kwargs: Any) -> dict[str, Any]:
        return {"id": adset_id, "success": True}

    def upload_video(self, file_path: str, title: str = "") -> dict[str, Any]:
        return {"id": self._next("vid")}

    def upload_image(self, file_path: str) -> dict[str, Any]:
        return {"hash": hashlib.md5((file_path or "gif").encode()).hexdigest()[:16]}

    def create_ad_creative(self, **kwargs: Any) -> dict[str, Any]:
        self.build_creative_payload(**kwargs)
        return {"id": self._next("cr")}

    def create_ad(self, **kwargs: Any) -> dict[str, Any]:
        return {"id": self._next("ad")}

    def update_ad(self, ad_id: str, **kwargs: Any) -> dict[str, Any]:
        return {"id": ad_id, "success": True}

    def fetch_insights(
        self, *, level: str = "ad", object_ids: list[str] | None = None,
        date_preset: str = "last_7d",
    ) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for idx, oid in enumerate(object_ids or []):
            seed = sum(ord(c) for c in str(oid)) + idx * 17
            impr = 1200 + (seed % 2600)
            ctr = 0.011 + ((seed % 18) / 1000.0)
            clicks = max(8, int(impr * ctr))
            spend_dollars = round(impr / 1000.0 * (4.2 + (seed % 5)), 2)
            freq = round(1.3 + ((seed % 20) / 10.0), 2)
            purchases = 2 if (idx % 3 == 0 and spend_dollars >= 8.0) else (1 if seed % 5 == 0 else 0)
            purchase_val = round(purchases * 15.99, 2)
            rows.append({
                "ad_id": str(oid),
                "impressions": str(impr),
                "reach": str(int(impr / max(1.0, freq))),
                "frequency": str(freq),
                "spend": f"{spend_dollars:.2f}",
                "clicks": str(clicks),
                "ctr": f"{ctr * 100:.2f}",
                "cpc": f"{spend_dollars / max(1, clicks):.2f}",
                "cpm": f"{spend_dollars / (impr / 1000.0):.2f}",
                "video_thruplay_watched_actions": [{"action_type": "video_view", "value": str(int(impr * 0.24))}],
                "actions": [
                    {"action_type": "landing_page_view", "value": str(int(clicks * 0.78))},
                    {"action_type": "purchase", "value": str(purchases)},
                ],
                "action_values": [
                    {"action_type": "purchase", "value": f"{purchase_val:.2f}"},
                ] if purchases else [],
            })
        return rows

    def send_capi_events(self, events: list[dict[str, Any]], *, test_event_code: str = "",
                         pixel_id: str = "") -> dict[str, Any]:
        normalized = [normalize_capi_event(e) for e in events]
        return {
            "events_received": len(normalized),
            "fbtrace_id": self._next("trace"),
            "normalized": normalized,
        }


def for_ad_account(ad_acc: dict[str, Any] | None = None, *, force_mock: bool | None = None) -> MetaAdsClient:
    """Resolve MockAdsClient (in ad_dry_run or mock mode) or live MetaAdsClient."""
    from .. import flags

    row = dict(ad_acc or {})
    is_dry = flags.ad_dry_run() if force_mock is None else force_mock
    mode = str(row.get("mode") or "mock").lower()
    if is_dry or mode == "mock" or not row.get("access_token_enc"):
        return MockAdsClient(
            ad_account_id=row.get("ad_account_id") or settings().meta_ad_account_id or "act_mock_bbb",
            pixel_id=row.get("pixel_id") or settings().meta_pixel_id or "px_mock_bbb",
            page_id=row.get("page_id") or "pg_mock_bbb",
            ig_user_id=row.get("ig_user_id") or "17841400000000000",
        )

    token = decrypt(row.get("access_token_enc", ""))
    capi = decrypt(row.get("capi_token_enc", "")) if row.get("capi_token_enc") else settings().meta_capi_token
    if not token:
        raise AdsAuthError("Meta Ads access token is empty or could not be decrypted")
    return MetaAdsClient(
        ad_account_id=row.get("ad_account_id") or settings().meta_ad_account_id,
        access_token=token,
        pixel_id=row.get("pixel_id") or settings().meta_pixel_id,
        capi_token=capi or token,
        page_id=row.get("page_id") or "",
        ig_user_id=row.get("ig_user_id") or "",
    )
