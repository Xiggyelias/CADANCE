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

# The owner chose a six-publish daily ceiling to leave room for four Reels,
# one Story and (on Wednesday/Friday) one Carousel without burst posting.
# Organic reach is never guaranteed; rolling API and burst guards remain
# separate safeguards.
MAX_POSTS_PER_DAY = 6
DEFAULT_POSTS_PER_DAY = 6.0


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # core
    secret_key: str = Field("", alias="CADENCE_SECRET_KEY")
    db_path: str = Field("./data/cadence.db", alias="CADENCE_DB_PATH")
    media_dir: str = Field("./data/media", alias="CADENCE_MEDIA_DIR")
    scenes_dir: str = Field("", alias="CADENCE_SCENES_DIR")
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
    service_whatsapp: str = Field("", alias="CADENCE_SERVICE_WHATSAPP")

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
    # On. The offline template engine still backs every call, so a missing
    # key or a refusing provider costs nothing but the model's contribution.
    ai_enabled: bool = Field(True, alias="CADENCE_AI_ENABLED")
    llm_provider: str = Field("offline", alias="CADENCE_LLM_PROVIDER")
    anthropic_api_key: str = Field("", alias="ANTHROPIC_API_KEY")
    anthropic_model: str = Field("claude-opus-5", alias="ANTHROPIC_MODEL")
    openai_api_key: str = Field("", alias="OPENAI_API_KEY")
    openai_base_url: str = Field("https://api.openai.com/v1", alias="OPENAI_BASE_URL")
    openai_model: str = Field("gpt-4o-mini", alias="OPENAI_MODEL")
    gemini_api_key: str = Field("", alias="GEMINI_API_KEY")
    # The pinned gemini-3.1-flash-lite answers 503 "currently experiencing
    # high demand" and did so on every retry, while gemini-flash-lite-latest
    # answered first time. The alias is the point: Google keeps it pointed at
    # a flash-lite that is actually being served, so this does not rot the
    # next time a pinned preview is retired or saturated.
    gemini_model: str = Field("gemini-flash-lite-latest", alias="GEMINI_MODEL")
    # Hosted preview models go 503 for hours under load, and a retired one
    # answers 404 forever. When the model above is benched the writer walks
    # this chain instead of silently dropping to the offline template weaver.
    llm_model_fallbacks: str = Field(
        "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-3.6-flash",
        alias="CADENCE_LLM_MODEL_FALLBACKS",
    )
    groq_api_key: str = Field("", alias="GROQ_API_KEY")

    # Free keys from pexels.com/api, coverr.co and pixabay.com/api/docs. Only the
    # media library fetchers read them; without keys Cadence keeps using bundled
    # scenes & photos. Pexels has paused new key issuance, so on a fresh account
    # PEXELS_API_KEY cannot be obtained and Pixabay is the way in: one key, and
    # it serves both the photographs and the clips.
    pexels_api_key: str = Field("", alias="PEXELS_API_KEY")
    coverr_api_key: str = Field("", alias="COVERR_API_KEY")
    pixabay_api_key: str = Field("", alias="PIXABAY_API_KEY")

    # Video b-roll instead of stills. Off until it has been watched coming out
    # of the real renderer: HyperFrames composites video happily, but a clip
    # that has not buffered renders as a black frame rather than an error, so
    # this is not a flag to turn on blind.
    scene_video: bool = Field(False, alias="CADENCE_SCENE_VIDEO")
    # Make and queue the Pick One game Reels on the scheduler.
    studio: bool = Field(False, alias="CADENCE_STUDIO")
    studio_dir: str = Field("output/pick_one", alias="CADENCE_STUDIO_DIR")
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
    # Ceiling for one local HyperFrames render. A ~25s 1080x1920 Reel captured
    # through headless Chrome takes several minutes, and longer again when the
    # host is also encoding or fetching. Past this the renderer falls back to
    # the builtin Pillow path, which still ships a Reel but loses the motion
    # graphics — so raise it on a slow or busy box rather than accept the
    # downgrade.
    hyperframes_timeout_s: float = Field(420.0, alias="CADENCE_HYPERFRAMES_TIMEOUT_S")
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
    kokoro_model_path: str = Field("", alias="CADENCE_KOKORO_MODEL_PATH")
    kokoro_voices_path: str = Field("", alias="CADENCE_KOKORO_VOICES_PATH")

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
    def packaged_scenes_path(self) -> pathlib.Path:
        """The scenes that ship inside the image. Read-only in a container."""
        return ROOT / "cadence" / "assets" / "scenes"

    @property
    def scenes_path(self) -> pathlib.Path:
        """Where the scene library lives, including anything fetched.

        It defaults to the packaged directory, which is right for a checkout
        and wrong for the container: there /app/cadence/assets is owned by root
        and the process runs as `cadence`, so every fetched photo failed with
        "[Errno 13] Permission denied" and the pool never grew. It also sits in
        an image layer, so even a writable copy would be discarded on the next
        deploy. Pointing this at the data volume fixes both at once.
        """
        raw = str(self.scenes_dir or "").strip()
        p = pathlib.Path(raw) if raw else (ROOT / "cadence" / "assets" / "scenes")
        if not p.is_absolute():
            p = ROOT / p
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            # A read-only location is still worth reporting through the normal
            # path rather than crashing config.
            pass
        return p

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
