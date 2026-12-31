"""One-step Instagram connection.

The documented way to connect an Instagram Business account is five separate
curl calls: exchange the short-lived token, list the Facebook Pages, read the
Page's `instagram_business_account`, copy a 17-digit id by hand, then paste
both into a form. Every one of those steps is a place to mistype something,
and the failure that follows ("Instagram token rejected") does not say which
step went wrong.

So this module does the whole thing from one short-lived token: works out what
kind of token it was given, upgrades it to a 60-day one if it can, discovers
the Page and the Instagram account behind it, checks the permissions that
Cadence actually depends on, and stores the result encrypted.

The part worth understanding before using it: **which login path the token
came from decides whether viral audio works at all.** Meta's `/ig_audio`
endpoint — the only lawful way to put trending Instagram music on a Reel — is
available on Facebook Login and Unified Login, and is not available on
Instagram Login. The two paths look identical once you hold a token, so this
module probes the endpoint and reports the answer rather than letting it
surface weeks later as reels that quietly use the local library instead.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..config import settings

# What Cadence genuinely needs, and why — so a missing scope can be explained
# rather than just listed.
NEEDED_SCOPES: dict[str, str] = {
    "instagram_basic": "read the profile and follower count",
    "instagram_content_publish": "publish reels, carousels and stories",
    "instagram_manage_comments": "reply to comments and send the one private DM per comment",
    "instagram_manage_insights": "read reach, saves and sends — the signal the bandit learns from",
    "pages_show_list": "find the Facebook Page the Instagram account is linked to",
    "pages_read_engagement": "read that Page",
}
OPTIONAL_SCOPES: dict[str, str] = {
    "instagram_manage_messages": "answer DMs beyond the comment reply window",
    "business_management": "needed only if the account sits in a Business Portfolio you do not own",
    "pages_manage_posts": "publish Reels to the linked Facebook Page",
}


@dataclass
class Candidate:
    """An Instagram account reachable with this token."""

    ig_user_id: str
    username: str
    page_id: str
    page_name: str


@dataclass
class Discovery:
    """Everything the connect flow learned, successes and gaps alike."""

    token: str = ""
    long_lived: bool = False
    expires_at: int = 0            # 0 means "never" (System User token)
    token_type: str = ""
    app_matches: bool = False
    scopes: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    missing_optional: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    audio_ok: bool = False
    audio_note: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and bool(self.candidates) and not self.missing


def _base() -> str:
    return f"https://graph.facebook.com/{settings().graph_version}"


def _get(path: str, **params) -> dict[str, Any]:
    with httpx.Client(timeout=httpx.Timeout(30.0, connect=12.0)) as c:
        r = c.get(f"{_base()}/{path.lstrip('/')}", params=params)
    try:
        payload = r.json()
    except ValueError:
        return {"error": {"message": f"non-JSON response ({r.status_code})"}}
    return payload if isinstance(payload, dict) else {"data": payload}


def inspect_token(token: str) -> Discovery:
    """What is this token, and does it carry what Cadence needs?"""
    d = Discovery(token=token.strip())
    s = settings()
    if not d.token:
        d.error = "No token given."
        return d
    if not (s.meta_app_id and s.meta_app_secret):
        d.error = ("META_APP_ID and META_APP_SECRET are not set, so the token cannot be "
                   "inspected or upgraded. Add them to .env first.")
        return d

    payload = _get("debug_token",
                   input_token=d.token,
                   access_token=f"{s.meta_app_id}|{s.meta_app_secret}")
    if "error" in payload:
        d.error = f"Meta would not inspect the token: {payload['error'].get('message')}"
        return d

    data = payload.get("data") or {}
    if not data.get("is_valid"):
        # Meta puts the real reason in data.error, not the envelope.
        why = (data.get("error") or {}).get("message") or "no reason given"
        d.error = f"Token is not valid: {why}"
        return d

    d.token_type = str(data.get("type") or "")
    # A token may have no token-level expiry but still have a data-access
    # expiry. Use the earliest recorded expiry; only two zero values mean
    # Meta confirms it does not expire.
    token_expiry = int(data.get("expires_at") or 0)
    expiries = [
        int(data.get(key) or 0)
        for key in ("expires_at", "data_access_expires_at")
        if int(data.get(key) or 0) > 0
    ]
    d.expires_at = min(expiries) if expiries else 0
    d.scopes = sorted(str(x) for x in (data.get("scopes") or []))
    # A token minted by a *different* app will authenticate but cannot publish
    # through this one, and the resulting error is opaque. Say so now.
    d.app_matches = str(data.get("app_id") or "") == str(s.meta_app_id)
    if not d.app_matches:
        d.error = (f"This token belongs to Meta app {data.get('app_id')}, not "
                   f"{s.meta_app_id}. Generate it from the Cadence app.")
        return d

    d.missing = [k for k in NEEDED_SCOPES if k not in d.scopes]
    d.missing_optional = [k for k in OPTIONAL_SCOPES if k not in d.scopes]
    # expires_at 0 = never (System User). Anything over ~50 days is already long-lived.
    d.long_lived = token_expiry == 0 or (
        token_expiry - int(data.get("issued_at") or 0)
    ) > 45 * 86400
    return d


def exchange_for_long_lived(token: str) -> tuple[str, int, str]:
    """Trade a short-lived user token for a ~60-day one.

    Returns (token, expires_in_seconds, error). On failure the original token
    is handed back: a short-lived token still works for an hour, which is long
    enough to connect and verify, and refusing outright would be worse.
    """
    s = settings()
    payload = _get("oauth/access_token",
                   grant_type="fb_exchange_token",
                   client_id=s.meta_app_id,
                   client_secret=s.meta_app_secret,
                   fb_exchange_token=token)
    if "error" in payload or not payload.get("access_token"):
        msg = (payload.get("error") or {}).get("message", "no token returned")
        return token, 0, str(msg)
    return str(payload["access_token"]), int(payload.get("expires_in") or 0), ""


def find_accounts(token: str) -> tuple[list[Candidate], str]:
    """Every Instagram Business account this token can reach, via its Pages."""
    payload = _get("me/accounts",
                   fields="id,name,instagram_business_account{id,username}",
                   limit=100,
                   access_token=token)
    if "error" in payload:
        return [], str(payload["error"].get("message"))

    out: list[Candidate] = []
    for page in payload.get("data") or []:
        iba = page.get("instagram_business_account") or {}
        if not iba.get("id"):
            continue
        out.append(Candidate(
            ig_user_id=str(iba["id"]),
            username=str(iba.get("username") or ""),
            page_id=str(page.get("id") or ""),
            page_name=str(page.get("name") or ""),
        ))
    if not out:
        return [], ("No Facebook Page with a linked Instagram Business account. "
                    "In the Instagram app: Settings → Account type → switch to "
                    "Business or Creator, then link it to a Facebook Page.")
    return out, ""


def probe_audio(ig_user_id: str, token: str) -> tuple[bool, str]:
    """Can this token actually fetch Instagram's licensed music?

    This is the Facebook-Login-only endpoint. A clean empty list still counts
    as working — it means the catalogue answered.
    """
    payload = _get("ig_audio", audio_type="music", user_id=ig_user_id,
                   limit=1, access_token=token)
    if "error" in payload:
        err = payload["error"]
        msg = str(err.get("message") or "")
        code = err.get("code")
        if code in (3, 10, 200) or "permission" in msg.lower():
            return False, (f"Instagram's music catalogue refused this token ({msg}). "
                           "That is usually the Instagram Login path, which Meta does "
                           "not allow /ig_audio on — reconnect through Facebook Login. "
                           "Until then reels use the local royalty-free library.")
        return False, f"Music catalogue unreachable: {msg}"
    tracks = payload.get("audio") or payload.get("data") or []
    return True, (f"Instagram's licensed music catalogue answered "
                  f"({len(tracks)} track{'s' if len(tracks) != 1 else ''} on the first page).")


def connect(token: str, *, handle: str = "") -> Discovery:
    """The whole flow: inspect, upgrade, discover, check audio.

    Deliberately does not write to the database — the caller decides which
    candidate to keep, and a read-only probe that reports honestly is more
    useful than one that half-commits.
    """
    d = inspect_token(token)
    if d.error:
        return d

    if not d.long_lived:
        upgraded, _expires_in, err = exchange_for_long_lived(d.token)
        if not err:
            d.token, d.long_lived = upgraded, True
            # Re-inspect so the reported expiry belongs to the token we store,
            # not the one-hour token that was handed in.
            fresh = inspect_token(upgraded)
            d.expires_at = fresh.expires_at
            d.scopes = fresh.scopes or d.scopes

    candidates, err = find_accounts(d.token)
    if err:
        d.error = err
        return d
    d.candidates = candidates

    wanted = handle.lstrip("@").lower()
    if wanted:
        match = [c for c in candidates if c.username.lower() == wanted]
        if match:
            d.candidates = match + [c for c in candidates if c not in match]

    d.audio_ok, d.audio_note = probe_audio(d.candidates[0].ig_user_id, d.token)
    return d


def choose(d: Discovery, *, username: str = "", ig_user_id: str = "",
           taken: dict[str, str] | None = None) -> tuple[Candidate | None, str]:
    """The Instagram account to attach, or None and the reason.

    One Facebook login often reaches several Instagram accounts. Taking the
    first one would publish one brand's posts on another brand's account, so
    anything short of a clear match is refused. `taken` maps the Instagram ids
    already used by other Cadence accounts to their handles.
    """
    taken = taken or {}
    wanted = username.strip().lstrip("@").lower()
    pick = next((c for c in d.candidates if wanted and c.username.lower() == wanted), None)
    if pick is None and ig_user_id:            # already connected once, since renamed on Instagram
        pick = next((c for c in d.candidates if c.ig_user_id == ig_user_id), None)
    if pick is None and len(d.candidates) == 1:
        pick = d.candidates[0]
    if pick is None:
        names = ", ".join("@" + (c.username or "?") for c in d.candidates) or "none"
        return None, (f"This token reaches several Instagram accounts ({names}) and none is "
                      f"@{wanted or '?'}. Say which one this is and try again.")
    if pick.ig_user_id in taken:
        return None, (f"@{pick.username} is already connected to @{taken[pick.ig_user_id]} in Cadence. "
                      "Enter the username of the account you meant, and check that its Facebook Page "
                      "was ticked when the token was made.")
    return pick, ""


def describe(d: Discovery) -> str:
    """A report a human can act on, not a dump of fields."""
    lines: list[str] = []
    if d.error:
        lines.append(f"  Could not connect: {d.error}")
        return "\n".join(lines)

    import datetime as _dt

    when = ("never expires (System User token)" if not d.expires_at else
            _dt.datetime.fromtimestamp(d.expires_at).strftime("expires %Y-%m-%d"))
    lines.append(f"  Token: {d.token_type or 'USER'}, {when}"
                 f"{'' if d.long_lived else '  — SHORT-LIVED, could not upgrade'}")

    if d.missing:
        lines.append("  Missing permissions — these block real work:")
        for k in d.missing:
            lines.append(f"      {k:<30} {NEEDED_SCOPES[k]}")
    else:
        lines.append(f"  Permissions: all {len(NEEDED_SCOPES)} required scopes present")
    for k in d.missing_optional:
        lines.append(f"  Optional, not granted: {k:<24} {OPTIONAL_SCOPES[k]}")

    lines.append(f"  Reachable accounts: {len(d.candidates)}")
    for c in d.candidates:
        lines.append(f"      @{c.username or '?'}  ig={c.ig_user_id}  "
                     f"page={c.page_name or c.page_id}")

    lines.append(f"  Viral audio: {'available' if d.audio_ok else 'NOT available'}")
    lines.append(f"      {d.audio_note}")
    return "\n".join(lines)


def to_json(d: Discovery) -> str:
    return json.dumps({
        "long_lived": d.long_lived, "expires_at": d.expires_at,
        "scopes": d.scopes, "missing": d.missing,
        "audio_ok": d.audio_ok,
        "candidates": [c.__dict__ for c in d.candidates],
        "error": d.error,
    }, indent=2)
