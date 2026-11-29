"""Audience persona and Meta v22.0 targeting spec builders for Balance Body Blueprint."""
from __future__ import annotations

from typing import Any

from .compliance import enforce_targeting_compliance

DEFAULT_COUNTRIES = ("US", "GB", "CA", "AU")

# Per-topic Meta interest seeds & demographic bounds tailored to Balance Body Blueprint.
# Each entry maps content topic -> audience persona, Meta AdInterest search queries,
# age band, and primary Instagram placement focus.
TOPIC_PERSONAS: dict[str, dict[str, Any]] = {
    "skincare": {
        "persona": "Sensitive-skin & barrier-first routine readers",
        "interest_queries": [
            "Skin care",
            "Natural skin care",
            "Dermatology",
            "Facial cleanser",
            "Sensitive skin",
        ],
        "age_min": 20,
        "age_max": 48,
        "placements": ["reels", "stream", "story"],
    },
    "weight_loss": {
        "persona": "Sustainable fat loss & metabolic habit builders",
        "interest_queries": [
            "Weight management",
            "Metabolism",
            "Healthy diet",
            "Physical fitness",
            "Home workout",
        ],
        "age_min": 22,
        "age_max": 54,
        "placements": ["reels", "stream", "story"],
    },
    "nutrition": {
        "persona": "Busy professionals looking for structured meal prep & clean eating",
        "interest_queries": [
            "Clean eating",
            "Healthy eating",
            "Meal preparation",
            "Nutrition",
            "Whole food",
        ],
        "age_min": 23,
        "age_max": 54,
        "placements": ["reels", "stream", "story"],
    },
    "fitness": {
        "persona": "Home workout & progressive strength practitioners",
        "interest_queries": [
            "Home workout",
            "Strength training",
            "Physical fitness",
            "Active lifestyle",
            "Bodyweight exercise",
        ],
        "age_min": 21,
        "age_max": 50,
        "placements": ["reels", "stream", "story"],
    },
    "energy": {
        "persona": "Professionals optimizing sleep, circadian rhythm, and daily energy",
        "interest_queries": [
            "Sleep hygiene",
            "Circadian rhythm",
            "Personal productivity",
            "Wellness",
            "Mindfulness",
        ],
        "age_min": 23,
        "age_max": 54,
        "placements": ["reels", "stream", "story"],
    },
    "wellbeing": {
        "persona": "Holistic habit & calm routine readers",
        "interest_queries": [
            "Holistic health",
            "Self-care",
            "Stress management",
            "Wellness",
            "Healthy lifestyle",
        ],
        "age_min": 22,
        "age_max": 55,
        "placements": ["reels", "stream", "story"],
    },
    "general": {
        "persona": "Evidence-informed wellness, nutrition & habit readers",
        "interest_queries": [
            "Wellness",
            "Healthy lifestyle",
            "Nutrition",
            "Physical fitness",
            "Self-care",
        ],
        "age_min": 22,
        "age_max": 54,
        "placements": ["reels", "stream", "story"],
    },
}


def persona_for(topic: str) -> dict[str, Any]:
    return dict(TOPIC_PERSONAS.get(topic, TOPIC_PERSONAS["general"]))


def deterministic_interest_objects(queries: list[str]) -> list[dict[str, str]]:
    """Fallback Meta-style interest descriptor when live /search isn't queried yet."""
    out: list[dict[str, str]] = []
    for i, q in enumerate(queries[:5], start=1):
        stable_id = str(6003100000000 + sum(ord(c) * (idx + 1) for idx, c in enumerate(q)) + i)
        out.append({"id": stable_id, "name": q})
    return out


def build_targeting_spec(
    topic: str,
    *,
    countries: list[str] | tuple[str, ...] = DEFAULT_COUNTRIES,
    resolved_interests: list[dict[str, Any]] | None = None,
    custom_audience_ids: list[str] | None = None,
    excluded_audience_ids: list[str] | None = None,
    advantage_audience: bool = True,
    placements: list[str] | None = None,
) -> dict[str, Any]:
    """Build a Meta Marketing API v22.0 compliant targeting JSON dict."""
    persona = persona_for(topic)
    interests = resolved_interests or deterministic_interest_objects(persona["interest_queries"])

    spec: dict[str, Any] = {
        "geo_locations": {"countries": [c.upper() for c in countries]},
        "age_min": persona["age_min"],
        "age_max": persona["age_max"],
        "publisher_platforms": ["instagram"],
        "instagram_positions": list(placements or persona["placements"]),
        "device_platforms": ["mobile"],
        "targeting_automation": {"advantage_audience": 1 if advantage_audience else 0},
    }

    if custom_audience_ids:
        spec["custom_audiences"] = [{"id": str(aid)} for aid in custom_audience_ids]
    elif interests:
        spec["flexible_spec"] = [
            {"interests": [{"id": str(it["id"]), "name": str(it["name"])} for it in interests[:6]]}
        ]

    if excluded_audience_ids:
        spec["exclusions"] = {
            "custom_audiences": [{"id": str(aid)} for aid in excluded_audience_ids]
        }

    return enforce_targeting_compliance(spec)


def website_custom_audience_spec(
    pixel_id: str,
    *,
    name: str,
    blog_domain: str = "balancebodyblueprint.blogspot.com",
    retention_days: int = 30,
    url_contains: str = "",
    event_name: str = "",
) -> dict[str, Any]:
    """Meta Custom Audience rule JSON for blog visitors (retarging & lookalike seeds)."""
    filters: list[dict[str, Any]] = [
        {"field": "url", "operator": "i_contains", "value": url_contains or blog_domain}
    ]
    if event_name:
        event_filter: dict[str, Any] = {"field": "event", "operator": "eq", "value": event_name}
        filters.insert(0, event_filter)

    return {
        "name": name,
        "subtype": "WEBSITE",
        "retention_days": max(1, min(180, int(retention_days))),
        "pixel_id": str(pixel_id or "0"),
        "prefill": True,
        "rule": {
            "inclusions": {
                "operator": "or",
                "rules": [
                    {
                        "event_sources": [{"id": str(pixel_id or "0"), "type": "pixel"}],
                        "retention_seconds": max(1, min(180, int(retention_days))) * 86400,
                        "filter": {"operator": "and", "filters": filters},
                    }
                ],
            }
        },
    }


def ig_engagement_audience_spec(
    ig_user_id: str,
    *,
    name: str,
    retention_days: int = 90,
) -> dict[str, Any]:
    """Meta Custom Audience spec for Instagram account engagers."""
    return {
        "name": name,
        "subtype": "ENGAGEMENT",
        "retention_days": max(1, min(365, int(retention_days))),
        "rule": {
            "inclusions": {
                "operator": "or",
                "rules": [
                    {
                        "event_sources": [{"id": str(ig_user_id or "0"), "type": "ig_business"}],
                        "retention_seconds": max(1, min(365, int(retention_days))) * 86400,
                        "filter": {
                            "operator": "and",
                            "filters": [{"field": "event", "operator": "eq", "value": "ig_business_profile_all"}],
                        },
                    }
                ],
            }
        },
    }


def lookalike_audience_spec(
    origin_audience_id: str,
    *,
    name: str,
    country: str = "US",
    ratio: float = 0.01,
) -> dict[str, Any]:
    """Meta 1% Lookalike Audience seeded from blog readers or Selar book buyers."""
    return {
        "name": name,
        "subtype": "LOOKALIKE",
        "origin_audience_id": str(origin_audience_id),
        "lookalike_spec": {
            "type": "similarity",
            "country": country.upper(),
            "ratio": round(max(0.01, min(0.20, float(ratio))), 2),
        },
    }
