"""Configuration, paths and the secrets box.

Everything is env-driven with working defaults so the app boots on a bare VPS
with no .env at all (in DRY_RUN).
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
import pathlib
from functools import lru_cache
from urllib.parse import urlparse

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = pathlib.Path(__file__).resolve().parent.parent

# How much this account is allowed to post, and how much it *should*.
#
# These are two different numbers and the old code used one for both, which is
# how a 38-follower account ended up with a default target of fifteen Reels a
# day. The platform would have allowed it — Meta's publishing cap is 50-100 per
# rolling 24 h — but nothing in the evidence supports it:
#
#   * Buffer's 2.1 M-post study measures reach by *weekly* frequency and stops
#     improving at its top bucket, 10+ posts a week — about 1.5 a day.
#   * Dash Hudson's brand panel shows reach *per post* falling as daily volume
#     rises: ~3% below average at two a day, ~13% at four.
#   * Social Media Today finds per-post engagement declining with frequency and
#     flattening out at roughly 1.5 a day.
#
# So: 2 a day is the default, because that is where the measured curve sits for
# an account this size, and 6 is the ceiling, because no study shows a gain
# past four and the ceiling should leave room for a launch week without
# inviting a spam flag. Raise MAX_POSTS_PER_DAY only with numbers in hand.
MAX_POSTS_PER_DAY = 6
DEFAULT_POSTS_PER_DAY = 2.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # core
    secret_key: str = Field("", alias="CADENCE_SECRET_KEY")
    db_path: str = Field("./data/cadence.db", alias="CADENCE_DB_PATH")
    media_dir: str = Field("./data/media", alias="CADENCE_MEDIA_DIR")
    mongo_url: str = Field(
        "",
        validation_alias=AliasChoices(
            "CADENCE_MONGO_URL", "MONGO_URL", "MONGODB_URL", "MONGODB_URI",
            "CADENCE_MONGODB_URL", "MONGO_URI",
        ),
    )
    bootstrap_handle: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_HANDLE", "CADENCE_IG_HANDLE"))
    bootstrap_display_name: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_NAME", "CADENCE_BRAND_NAME"))
    bootstrap_blog_url: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_BLOG", "CADENCE_BLOG_URL"))
    bootstrap_ig_user_id: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_IG_ID", "IG_USER_ID"))
    bootstrap_fb_page_id: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_PAGE_ID", "FB_PAGE_ID"))
    bootstrap_token: str = Field("", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_TOKEN", "META_ACCESS_TOKEN"))
    bootstrap_timezone: str = Field("UTC", validation_alias=AliasChoices("CADENCE_BOOTSTRAP_TZ", "CADENCE_TIMEZONE"))
    bootstrap_posts_per_day: float = Field(DEFAULT_POSTS_PER_DAY, validation_alias=AliasChoices("CADENCE_BOOTSTRAP_PPD", "CADENCE_POSTS_PER_DAY"))
    host: str = Field("127.0.0.1", alias="CADENCE_HOST")
    port: int = Field(8080, alias="CADENCE_PORT")
    public_url: str = Field("http://localhost:8080", alias="CADENCE_PUBLIC_URL")

    # safety
    # Master stop. Everything outward-facing checks this before acting.
    paused: bool = Field(False, alias="CADENCE_PAUSED")
    dry_run: bool = Field(True, alias="CADENCE_DRY_RUN")
    autopilot: bool = Field(False, alias="CADENCE_AUTOPILOT")
    max_rss_mb: int = Field(420, alias="CADENCE_MAX_RSS_MB")
    admin_password: str = Field("", alias="CADENCE_ADMIN_PASSWORD")

    # meta / graph
    meta_app_id: str = Field("", alias="META_APP_ID")
    meta_app_secret: str = Field("", alias="META_APP_SECRET")
    meta_webhook_verify_token: str = Field("", alias="META_WEBHOOK_VERIFY_TOKEN")
    graph_version: str = Field("v22.0", alias="META_GRAPH_VERSION")

    # meta / paid ads & conversions API
    meta_ad_account_id: str = Field("", alias="META_AD_ACCOUNT_ID")
    meta_pixel_id: str = Field("", alias="META_PIXEL_ID")
    meta_capi_token: str = Field("", alias="META_CAPI_TOKEN")
    ad_dry_run: bool = Field(True, alias="CADENCE_AD_DRY_RUN")
    ad_autopilot: bool = Field(False, alias="CADENCE_AD_AUTOPILOT")
    ad_daily_budget_cap_cents: int = Field(2500, alias="CADENCE_AD_DAILY_BUDGET_CAP_CENTS")
    ad_blog_share: float = Field(0.70, alias="CADENCE_AD_BLOG_SHARE")

    # llm
    # Optional model calls are off unless an operator explicitly opts in.
    ai_enabled: bool = Field(False, alias="CADENCE_AI_ENABLED")
    llm_provider: str = Field("offline", alias="CADENCE_LLM_PROVIDER")
    anthropic_api_key: str = Field("", alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field("claude-opus-5", alias="ANTHROPIC_MODEL")
    openai_api_key: str = Field("", alias="OPENAI_API_KEY")
    openai_base_url: str = Field("https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    openai_model: str = Field("gpt-4o-mini", alias="OPENAI_MODEL")
    gemini_api_key: str = Field("", alias="GEMINI_API_KEY")
    gemini_model: str = Field("gemini-3.1-flash-lite", alias="GEMINI_MODEL")
    groq_api_key: str = Field("", alias="GROQ_API_KEY")

    # Free key from pexels.com/api. Only the scene fetcher reads it; without one
    # Cadence keeps using the photographs already on disk.
    pexels_api_key: str = Field("", alias="PEXELS_API_KEY")
    coverr_api_key: str = Field("", alias="COVERR_API_KEY")

    # Video b-roll instead of stills. Off until it has been watched coming out
    # of the real renderer: HyperFrames composites video happily, but a clip
    # that has not buffered renders as a black frame rather than an error, so
    # this is not a flag to turn on blind.
    scene_video: bool = Field(False, alias="CADENCE_SCENE_VIDEO")
    groq_model: str = Field("llama-3.3-70b-versatile", alias="GROQ_MODEL")

    # media
    ffmpeg_bin: str = Field("ffmpeg", alias="FFMPEG_BIN")
    ffmpeg_threads: int = Field(1, alias="CADENCE_FFMPEG_THREADS")
    render_concurrency: int = Field(1, alias="CADENCE_RENDER_CONCURRENCY")
    # auto = prefer HyperFrames when sidecar/local CLI+Chrome is available, else builtin.
    # builtin = Pillow + ffmpeg (~300 MB peak, no browser).
    # hyperframes = force HTML/motion compositions (sidecar HTTP or local CLI).
    render_backend: str = Field("auto", alias="CADENCE_RENDER_BACKEND")
    hyperframes_url: str = Field(
        "", validation_alias=AliasChoices("CADENCE_HYPERFRAMES_URL", "HYPERFRAMES_URL")
    )
    hyperframes_mode: str = Field("auto", alias="CADENCE_HYPERFRAMES_MODE")
    hyperframes_browser_path: str = Field(
        "",
        validation_alias=AliasChoices(
            "CADENCE_HYPERFRAMES_BROWSER_PATH", "HYPERFRAMES_BROWSER_PATH"
        ),
    )
    generate_gif: bool = Field(True, alias="CADENCE_GENERATE_GIF")
    voiceover_enabled: bool = Field(True, alias="CADENCE_VOICEOVER_ENABLED")
    voiceover_provider: str = Field("auto", alias="CADENCE_VOICEOVER_PROVIDER")
    voiceover_voice: str = Field("", alias="CADENCE_VOICEOVER_VOICE")

    # private adapter
    enable_private_adapter: bool = Field(False, alias="CADENCE_ENABLE_PRIVATE_ADAPTER")

    # ---- derived ----
    @property
    def db_file(self) -> pathlib.Path:
        p = pathlib.Path(self.db_path)
        if not p.is_absolute():
            p = ROOT / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def media_path(self) -> pathlib.Path:
        p = pathlib.Path(self.media_dir)
        if not p.is_absolute():
            p = ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def assets_path(self) -> pathlib.Path:
        return ROOT / "cadence" / "assets"

    @property
    def web_path(self) -> pathlib.Path:
        return ROOT / "cadence" / "web"

    def fernet_key(self) -> bytes:
        """Derive a stable Fernet key from the secret.

        If no secret is configured we fall back to a machine-local one so the
        app still runs; tokens encrypted with it do not survive a host change,
        which is noisy but safe (worse would be storing them in plaintext).
        """
        seed = self.secret_key or f"cadence-dev-{ROOT}"
        return base64.urlsafe_b64encode(hashlib.sha256(seed.encode()).digest())

    def is_production_ready(self) -> list[str]:
        """Return a list of human-readable blockers for going live."""
        gaps: list[str] = []
        if not self.secret_key:
            gaps.append("CADENCE_SECRET_KEY is unset — tokens are encrypted with a host-derived fallback key.")
        elif len(self.secret_key) < 32:
            gaps.append("CADENCE_SECRET_KEY is too short — use at least 32 random characters before going live.")
        if not self.meta_app_id or not self.meta_app_secret:
            gaps.append("META_APP_ID / META_APP_SECRET unset — the Graph adapter cannot publish.")
        public = urlparse(self.public_url)
        host = (public.hostname or "").lower()
        private_host = host in ("localhost", "127.0.0.1") or host.endswith((".localhost", ".local", ".internal"))
        try:
            private_host = private_host or not ipaddress.ip_address(host).is_global
        except ValueError:
            pass
        if public.scheme != "https" or not host or private_host:
            gaps.append("CADENCE_PUBLIC_URL must be a public HTTPS URL so Instagram can fetch media safely.")
        if not self.admin_password and self.host not in ("127.0.0.1", "localhost"):
            gaps.append("Dashboard is bound to a public interface with no CADENCE_ADMIN_PASSWORD.")
        return gaps


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


def secrets_box():
    from cryptography.fernet import Fernet

    return Fernet(settings().fernet_key())


def encrypt(value: str) -> str:
    if not value:
        return ""
    return secrets_box().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return secrets_box().decrypt(value.encode()).decode()
    except Exception:
        return ""


os.environ.setdefault("PYTHONUNBUFFERED", "1")
