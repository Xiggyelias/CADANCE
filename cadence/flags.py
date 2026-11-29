"""Runtime switches.

Two settings decide whether anything reaches the public — DRY_RUN and
AUTOPILOT — and both used to live only in `.env`, so changing either meant
editing a file on the server and restarting the process. That is a poor place
for the one decision you will actually want to make and reverse often.

They now live in the database, with the `.env` value as the initial default.
The dashboard can flip them instantly, and the change survives a restart.
`.env` still wins on a fresh install, so a deployment that sets
CADENCE_DRY_RUN=true starts safe.
"""
from __future__ import annotations

from typing import Any

from .config import settings
from .db import ex, log_event, q1


def _get(key: str) -> str | None:
    try:
        row = q1("SELECT value FROM meta WHERE key=?", (f"flag:{key}",))
    except Exception:
        return None
    return row["value"] if row else None


def _set(key: str, value: bool) -> None:
    ex(
        "INSERT INTO meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (f"flag:{key}", "1" if value else "0"),
    )


def dry_run() -> bool:
    """True while nothing may be sent to Instagram."""
    stored = _get("dry_run")
    if stored is None:
        return settings().dry_run
    return stored == "1"


def autopilot() -> bool:
    """True when posts publish without per-post approval."""
    stored = _get("autopilot")
    if stored is None:
        return settings().autopilot
    return stored == "1"


def ad_dry_run() -> bool:
    """True while paid ads run in simulation mode without calling Meta Ads spend APIs."""
    stored = _get("ad_dry_run")
    if stored is None:
        return settings().ad_dry_run
    return stored == "1"


def ad_autopilot() -> bool:
    """True when autonomous ad rules (launch/pause/scale) apply automatically."""
    stored = _get("ad_autopilot")
    if stored is None:
        return settings().ad_autopilot
    return stored == "1"


def set_dry_run(value: bool) -> None:
    was = dry_run()
    _set("dry_run", value)
    if was != value:
        # Adapters are cached per account and the mock is chosen by this flag,
        # so the cache has to go or the next publish uses the wrong one.
        from .instagram import invalidate

        invalidate()
        if not value:
            # Drop simulated mock_* tracks so live mode fetches and picks genuine Meta audio.
            from .content import audio

            audio.purge_mock_tracks()
        log_event(
            "DRY RUN enabled — nothing will reach Instagram" if value
            else "LIVE — posts will now publish to Instagram",
            level="warn", scope="flags",
        )


def set_autopilot(value: bool) -> None:
    was = autopilot()
    _set("autopilot", value)
    if was != value:
        log_event(
            f"autopilot {'on' if value else 'off'}", scope="flags"
        )


def set_ad_dry_run(value: bool) -> None:
    was = ad_dry_run()
    _set("ad_dry_run", value)
    if was != value:
        log_event(
            "AD DRY RUN enabled — ad campaigns stay simulated" if value
            else "ADS LIVE — Meta Marketing API spend enabled",
            level="warn", scope="flags",
        )


def set_ad_autopilot(value: bool) -> None:
    was = ad_autopilot()
    _set("ad_autopilot", value)
    if was != value:
        log_event(
            f"ad autopilot {'on' if value else 'off'}", scope="flags"
        )


def snapshot() -> dict[str, Any]:
    return {
        "dry_run": dry_run(),
        "autopilot": autopilot(),
        "ad_dry_run": ad_dry_run(),
        "ad_autopilot": ad_autopilot(),
        "dry_run_from_env": _get("dry_run") is None,
        "autopilot_from_env": _get("autopilot") is None,
    }
