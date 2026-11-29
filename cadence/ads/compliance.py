"""Meta Advertising Standards compliance guards for health, wellness & skincare ads.

Why this exists: Meta's Health & Wellness + Personal Attributes policies reject
ads that directly assert or imply a viewer has a medical, dermatological, or
weight condition ("Struggling with acne?", "Your belly fat...", "Guaranteed cure").
Checking and normalizing copy *before* publishing prevents ad rejections and
protects ad-account quality scores.
"""
from __future__ import annotations

import re
from typing import Any

# Phrases that make exaggerated or prohibited medical/weight-loss claims.
BANNED_CLAIMS: tuple[str, ...] = (
    "miracle",
    "cure",
    "guaranteed",
    "melts fat",
    "burn belly fat fast",
    "detox your body",
    "doctors hate",
    "overnight results",
    "lose weight overnight",
    "instantly clears",
    "permanent weight loss",
    "before and after",
)

# Second-person condition assumptions that trigger Meta "Personal Attributes" flags.
_PERSONAL_ATTR_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(r"\b(struggling|dealing)\s+with\s+(your\s+)?(acne|weight|fat|fatigue|insomnia|skin)\b", re.I),
        "Personal attribute assumption ('struggling/dealing with condition')",
        r"building steadier routines around \3",
    ),
    (
        re.compile(r"\b(tired|sick)\s+of\s+(feeling\s+)?(exhausted|bloated|overweight|tired|breaking out)\b", re.I),
        "Personal attribute assumption ('tired of feeling ...')",
        "looking for calmer, repeatable daily habits",
    ),
    (
        re.compile(r"\byour\s+(acne|belly fat|bad skin|hormonal imbalance|insomnia|fatigue)\b", re.I),
        "Direct second-person attribution of a condition ('your <condition>')",
        r"common \1 patterns",
    ),
    (
        re.compile(r"\bare\s+you\s+(overweight|exhausted|chronically tired|breaking out)\b", re.I),
        "Direct question assuming personal health state ('are you ...')",
        r"want evidence-informed routines for \1",
    ),
]


def check_ad_copy(primary_text: str, headline: str = "") -> dict[str, Any]:
    """Inspect ad primary text and headline for Meta policy risks."""
    combined = f"{headline}\n{primary_text}".strip()
    low = combined.lower()
    issues: list[str] = []

    for phrase in BANNED_CLAIMS:
        if phrase in low:
            issues.append(f"Prohibited health/result claim: '{phrase}'")

    for pat, label, _rep in _PERSONAL_ATTR_PATTERNS:
        if pat.search(combined):
            issues.append(label)

    # Meta discourages excessive ALL-CAPS shouting or clickbait punctuation
    if re.search(r"[!]{3,}|[?]{3,}", combined):
        issues.append("Excessive punctuation (3+ repeated ! or ?)")

    return {
        "ok": len(issues) == 0,
        "severity": "ok" if not issues else "block",
        "issues": issues,
    }


def sanitize_ad_copy(text: str, topic: str = "general") -> tuple[str, list[str]]:
    """Rewrite personal-attribute phrasing & strip banned claims into Meta-safe copy."""
    out = (text or "").strip()
    notes: list[str] = []

    for pat, label, rep in _PERSONAL_ATTR_PATTERNS:
        if pat.search(out):
            out = pat.sub(rep, out)
            notes.append(f"Rewrote: {label}")

    for phrase in BANNED_CLAIMS:
        pat = re.compile(re.escape(phrase), re.I)
        if pat.search(out):
            out = pat.sub("evidence-informed", out)
            notes.append(f"Replaced prohibited claim '{phrase}'")

    out = re.sub(r"[!]{2,}", ".", out)
    out = re.sub(r"\s{2,}", " ", out).strip()
    if not out:
        out = f"Read the full {topic.replace('_', ' ')} breakdown on Balance Body Blueprint."
    return out, notes


def enforce_targeting_compliance(spec: dict[str, Any]) -> dict[str, Any]:
    """Normalize targeting to meet Meta Health/Wellness & Advantage+ rules."""
    cleaned = dict(spec or {})
    cleaned["age_min"] = max(18, int(cleaned.get("age_min") or 18))
    if "age_max" in cleaned:
        cleaned["age_max"] = min(65, max(cleaned["age_min"], int(cleaned["age_max"] or 55)))

    # Health/wellness ads run cleanly across Advantage+ audience expansion
    ta = dict(cleaned.get("targeting_automation") or {})
    ta.setdefault("advantage_audience", 1)
    cleaned["targeting_automation"] = ta

    if not cleaned.get("publisher_platforms"):
        cleaned["publisher_platforms"] = ["instagram"]
    if "instagram" in cleaned["publisher_platforms"] and not cleaned.get("instagram_positions"):
        cleaned["instagram_positions"] = ["reels", "stream", "story"]

    geos = dict(cleaned.get("geo_locations") or {})
    if not geos.get("countries") and not geos.get("regions") and not geos.get("cities"):
        geos["countries"] = ["US", "GB", "CA", "AU"]
    cleaned["geo_locations"] = geos
    return cleaned
