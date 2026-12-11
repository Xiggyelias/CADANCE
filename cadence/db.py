"""SQLite storage layer.

Why SQLite and not Postgres: on a 1 GB VPS, Postgres alone wants 100-200 MB
before it does any work, and Redis another 30-50. SQLite in WAL mode costs us
roughly a megabyte of page cache and handles this workload (a few thousand rows
a month, one writer) with room to spare.

One connection per thread, WAL journaling, a busy timeout so the scheduler and
the web layer never collide on a write.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterable

from .config import MAX_POSTS_PER_DAY, settings

_local = threading.local()

SCHEMA_VERSION = 6

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- ── accounts ────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS accounts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    handle            TEXT NOT NULL UNIQUE,
    display_name      TEXT DEFAULT '',
    adapter           TEXT NOT NULL DEFAULT 'graph',   -- graph | private | mock
    ig_user_id        TEXT DEFAULT '',
    fb_page_id        TEXT DEFAULT '',
    facebook_crosspost INTEGER NOT NULL DEFAULT 1,
    token_enc         TEXT DEFAULT '',
    token_expires_at  INTEGER DEFAULT 0,
    session_enc       TEXT DEFAULT '',                 -- private adapter session blob
    status            TEXT NOT NULL DEFAULT 'draft',   -- draft|active|paused|error
    autopilot         INTEGER NOT NULL DEFAULT 0,
    timezone          TEXT NOT NULL DEFAULT 'UTC',
    posts_per_day     REAL NOT NULL DEFAULT 6.0,   -- config.DEFAULT_POSTS_PER_DAY
    brand_json        TEXT NOT NULL DEFAULT '{}',      -- voice, palette, products, CTAs
    last_error        TEXT DEFAULT '',
    created_at        INTEGER NOT NULL
);

-- ── content sources & ingested articles ─────────────────────────────────────
CREATE TABLE IF NOT EXISTS sources (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL DEFAULT 'rss',
    url          TEXT NOT NULL,
    label        TEXT DEFAULT '',
    active       INTEGER NOT NULL DEFAULT 1,
    last_polled  INTEGER DEFAULT 0,
    last_status  TEXT DEFAULT '',
    etag         TEXT DEFAULT '',
    UNIQUE(account_id, url)
);

CREATE TABLE IF NOT EXISTS articles (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id      INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    guid           TEXT NOT NULL,
    url            TEXT NOT NULL,
    title          TEXT NOT NULL,
    published_at   INTEGER DEFAULT 0,
    text           TEXT NOT NULL DEFAULT '',
    excerpt        TEXT NOT NULL DEFAULT '',
    hero_image_url TEXT DEFAULT '',
    labels_json    TEXT NOT NULL DEFAULT '[]',
    products_json  TEXT NOT NULL DEFAULT '[]',   -- offers detected in the post
    topic          TEXT NOT NULL DEFAULT 'general',
    word_count     INTEGER DEFAULT 0,
    fetched_at     INTEGER NOT NULL,
    UNIQUE(source_id, guid)
);
CREATE INDEX IF NOT EXISTS idx_articles_topic ON articles(topic);

-- ── atoms: the reusable content units carved out of each article ────────────
CREATE TABLE IF NOT EXISTS atoms (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id    INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
    account_id    INTEGER NOT NULL,
    kind          TEXT NOT NULL,                -- hook|tip|myth|stat|faq|step|mistake|quote
    text          TEXT NOT NULL,
    support       TEXT NOT NULL DEFAULT '',
    topic         TEXT NOT NULL DEFAULT 'general',
    quality       REAL NOT NULL DEFAULT 0.5,
    used_count    INTEGER NOT NULL DEFAULT 0,
    last_used_at  INTEGER DEFAULT 0,
    fingerprint   TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_atoms_pick ON atoms(account_id, kind, used_count, last_used_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_atoms_fp ON atoms(account_id, fingerprint);

-- ── the posting pipeline ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS posts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id     INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    arm_id         INTEGER DEFAULT NULL REFERENCES arms(id),
    article_id     INTEGER DEFAULT NULL,
    format         TEXT NOT NULL,                -- reel|carousel|image|story
    topic          TEXT NOT NULL DEFAULT 'general',
    hook_style     TEXT NOT NULL DEFAULT 'plain',
    title          TEXT NOT NULL DEFAULT '',
    caption        TEXT NOT NULL DEFAULT '',
    hashtags_json  TEXT NOT NULL DEFAULT '[]',
    slides_json    TEXT NOT NULL DEFAULT '[]',   -- the text content of each frame
    media_json     TEXT NOT NULL DEFAULT '[]',   -- local rendered file paths
    atom_ids_json  TEXT NOT NULL DEFAULT '[]',
    link_id        INTEGER DEFAULT NULL,
    cta_keyword    TEXT DEFAULT '',              -- comment-to-DM trigger word
    status         TEXT NOT NULL DEFAULT 'planned',
      -- planned|rendering|ready|awaiting_approval|approved|publishing|published|failed|skipped
    scheduled_at   INTEGER NOT NULL,
    published_at   INTEGER DEFAULT 0,
    ig_media_id    TEXT DEFAULT '',
    permalink      TEXT DEFAULT '',
    error          TEXT DEFAULT '',
    review_note    TEXT NOT NULL DEFAULT '',
    attempts       INTEGER NOT NULL DEFAULT 0,
    created_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_posts_due ON posts(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_posts_acct ON posts(account_id, scheduled_at DESC);

CREATE TABLE IF NOT EXISTS facebook_crossposts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id          INTEGER NOT NULL UNIQUE REFERENCES posts(id) ON DELETE CASCADE,
    account_id       INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    page_id          TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'queued',
    video_id         TEXT NOT NULL DEFAULT '',
    facebook_post_id TEXT NOT NULL DEFAULT '',
    error            TEXT NOT NULL DEFAULT '',
    attempts         INTEGER NOT NULL DEFAULT 0,
    retry_at         INTEGER NOT NULL DEFAULT 0,
    created_at       INTEGER NOT NULL DEFAULT 0,
    updated_at       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_fb_crossposts_due
    ON facebook_crossposts(status, retry_at, created_at);

-- ── measurement ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS metrics (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id      INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
    captured_at  INTEGER NOT NULL,
    reach        INTEGER DEFAULT 0,
    impressions  INTEGER DEFAULT 0,
    likes        INTEGER DEFAULT 0,
    comments     INTEGER DEFAULT 0,
    saves        INTEGER DEFAULT 0,
    shares       INTEGER DEFAULT 0,
    plays        INTEGER DEFAULT 0,
    views_available INTEGER NOT NULL DEFAULT 0,
    watch_s      REAL DEFAULT 0,
    skip_rate    REAL DEFAULT NULL,
    follows      INTEGER DEFAULT 0,
    profile_taps INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_metrics_post ON metrics(post_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS account_metrics (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    captured_at  INTEGER NOT NULL,
    followers    INTEGER DEFAULT 0,
    following    INTEGER DEFAULT 0,
    media_count  INTEGER DEFAULT 0,
    reach_28d    INTEGER DEFAULT 0
);

-- ── the learner: one arm per (topic × format × hook × hour-bucket) ──────────
CREATE TABLE IF NOT EXISTS arms (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    topic       TEXT NOT NULL,
    format      TEXT NOT NULL,
    hook_style  TEXT NOT NULL,
    hour_bucket INTEGER NOT NULL,
    alpha       REAL NOT NULL DEFAULT 1.0,   -- Beta posterior successes
    beta        REAL NOT NULL DEFAULT 1.0,   -- Beta posterior failures
    trials      INTEGER NOT NULL DEFAULT 0,
    reward_sum  REAL NOT NULL DEFAULT 0,
    revenue     REAL NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL DEFAULT 0,
    UNIQUE(account_id, topic, format, hook_style, hour_bucket)
);

-- ── series: a named run of posts that gives a reason to come back ─────────
-- Every other mechanic here buys one view. A series is the only one that
-- compounds: episode 1 is a reason to follow, and the follow pays for every
-- episode after it. The row exists so an episode number survives a restart --
-- "part 3 of 5" that resets to 1 is worse than never having started.
CREATE TABLE IF NOT EXISTS series (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    topic         TEXT NOT NULL DEFAULT 'general',
    episodes      INTEGER NOT NULL DEFAULT 5,
    next_episode  INTEGER NOT NULL DEFAULT 1,
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    INTEGER NOT NULL,
    UNIQUE(account_id, name)
);
CREATE INDEX IF NOT EXISTS idx_series_open ON series(account_id, active);

-- ── funnel: trackable links, clicks, conversions ────────────────────────────
CREATE TABLE IF NOT EXISTS links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    slug        TEXT NOT NULL UNIQUE,
    target_url  TEXT NOT NULL,
    label       TEXT NOT NULL DEFAULT '',
    product     TEXT NOT NULL DEFAULT '',
    price       REAL NOT NULL DEFAULT 0,
    post_id     INTEGER DEFAULT NULL,
    in_bio      INTEGER NOT NULL DEFAULT 0,
    bio_order   INTEGER NOT NULL DEFAULT 0,
    clicks      INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS clicks (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id   INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
    ts        INTEGER NOT NULL,
    visitor   TEXT NOT NULL DEFAULT '',   -- salted hash, not an identifier
    referrer  TEXT NOT NULL DEFAULT '',
    source    TEXT NOT NULL DEFAULT ''    -- bio|post|dm|story
);
CREATE INDEX IF NOT EXISTS idx_clicks_link ON clicks(link_id, ts DESC);

CREATE TABLE IF NOT EXISTS conversions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER NOT NULL,
    link_id      INTEGER DEFAULT NULL REFERENCES links(id),
    post_id      INTEGER DEFAULT NULL REFERENCES posts(id),
    value        REAL NOT NULL DEFAULT 0,
    currency     TEXT NOT NULL DEFAULT 'USD',
    product      TEXT NOT NULL DEFAULT '',
    external_ref TEXT NOT NULL DEFAULT '',
    ts           INTEGER NOT NULL,
    UNIQUE(external_ref)
);

-- ── comment-to-DM funnel ────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS dm_rules (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id   INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    keyword      TEXT NOT NULL,
    reply_text   TEXT NOT NULL,
    public_reply TEXT NOT NULL DEFAULT '',
    link_id      INTEGER DEFAULT NULL REFERENCES links(id),
    active       INTEGER NOT NULL DEFAULT 1,
    cap_per_day  INTEGER NOT NULL DEFAULT 150,
    sent_count   INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL,
    UNIQUE(account_id, keyword)
);

CREATE TABLE IF NOT EXISTS dm_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL,
    rule_id     INTEGER DEFAULT NULL,
    comment_id  TEXT NOT NULL DEFAULT '',
    ig_user     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'sent',   -- sent|failed|skipped_dupe|capped
    detail      TEXT NOT NULL DEFAULT '',
    ts          INTEGER NOT NULL,
    UNIQUE(comment_id)
);

CREATE TABLE IF NOT EXISTS comments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL,
    post_id     INTEGER DEFAULT NULL,
    ig_media_id TEXT NOT NULL DEFAULT '',
    ig_comment  TEXT NOT NULL UNIQUE,
    from_user   TEXT NOT NULL DEFAULT '',
    text        TEXT NOT NULL DEFAULT '',
    ts          INTEGER NOT NULL,
    handled     INTEGER NOT NULL DEFAULT 0,
    intent      TEXT NOT NULL DEFAULT ''        -- keyword|question|praise|spam|other
);

-- ── rate-limit ledger & event log ───────────────────────────────────────────
CREATE TABLE IF NOT EXISTS actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL,
    kind        TEXT NOT NULL,       -- publish|dm|comment_reply|follow|like
    ok          INTEGER NOT NULL DEFAULT 1,
    detail      TEXT NOT NULL DEFAULT '',
    ts          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_window ON actions(account_id, kind, ts DESC);

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    level    TEXT NOT NULL DEFAULT 'info',   -- debug|info|warn|error
    scope    TEXT NOT NULL DEFAULT 'app',
    message  TEXT NOT NULL,
    data     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);

-- ── audio ───────────────────────────────────────────────────────────────────
-- Cache of Instagram's Audio API results. Searching on every publish would
-- burn API calls for data that changes slowly, so trending lists are cached
-- and refreshed on a timer.
CREATE TABLE IF NOT EXISTS audio_tracks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id     INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    audio_id       TEXT NOT NULL,
    audio_type     TEXT NOT NULL DEFAULT 'music',   -- music | original_sound
    title          TEXT NOT NULL DEFAULT '',
    artist         TEXT NOT NULL DEFAULT '',
    duration_ms    INTEGER NOT NULL DEFAULT 0,
    is_ads_eligible INTEGER NOT NULL DEFAULT 0,
    download_url   TEXT NOT NULL DEFAULT '',
    trending_rank  INTEGER NOT NULL DEFAULT 999,
    used_count     INTEGER NOT NULL DEFAULT 0,
    last_used_at   INTEGER NOT NULL DEFAULT 0,
    reward_sum     REAL NOT NULL DEFAULT 0,
    trials         INTEGER NOT NULL DEFAULT 0,
    fetched_at     INTEGER NOT NULL,
    UNIQUE(account_id, audio_id)
);
CREATE INDEX IF NOT EXISTS idx_audio_pick
    ON audio_tracks(account_id, trending_rank, used_count);

-- ── autonomous paid ads & conversions api ────────────────────────────────────
CREATE TABLE IF NOT EXISTS ad_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL UNIQUE REFERENCES accounts(id) ON DELETE CASCADE,
    ad_account_id TEXT NOT NULL DEFAULT '',
    pixel_id TEXT NOT NULL DEFAULT '',
    page_id TEXT NOT NULL DEFAULT '',
    ig_user_id TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'USD',
    daily_budget_cap_cents INTEGER NOT NULL DEFAULT 2500,
    blog_share REAL NOT NULL DEFAULT 0.70,
    target_cpa_cents INTEGER NOT NULL DEFAULT 1200,
    target_roas REAL NOT NULL DEFAULT 2.0,
    autopilot INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'mock',
    access_token_enc TEXT NOT NULL DEFAULT '',
    capi_token_enc TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ad_audiences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    meta_audience_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT 'general',
    spec_json TEXT NOT NULL DEFAULT '{}',
    estimated_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'ready',
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ad_campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    meta_campaign_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    objective TEXT NOT NULL DEFAULT 'OUTCOME_TRAFFIC',
    funnel_stage TEXT NOT NULL DEFAULT 'blog',
    topic TEXT NOT NULL DEFAULT 'general',
    status TEXT NOT NULL DEFAULT 'PAUSED',
    daily_budget_cents INTEGER NOT NULL DEFAULT 1000,
    buying_type TEXT NOT NULL DEFAULT 'AUCTION',
    special_ad_categories TEXT NOT NULL DEFAULT '[]',
    created_at INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ad_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    campaign_id INTEGER NOT NULL REFERENCES ad_campaigns(id) ON DELETE CASCADE,
    audience_id INTEGER DEFAULT NULL REFERENCES ad_audiences(id) ON DELETE SET NULL,
    meta_adset_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    optimization_goal TEXT NOT NULL DEFAULT 'LANDING_PAGE_VIEWS',
    billing_event TEXT NOT NULL DEFAULT 'IMPRESSIONS',
    daily_budget_cents INTEGER NOT NULL DEFAULT 500,
    targeting_json TEXT NOT NULL DEFAULT '{}',
    promoted_object_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'PAUSED',
    learning_stage TEXT NOT NULL DEFAULT 'LEARNING',
    last_budget_change_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ad_creatives (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    post_id INTEGER DEFAULT NULL REFERENCES posts(id) ON DELETE SET NULL,
    meta_creative_id TEXT NOT NULL DEFAULT '',
    meta_video_id TEXT NOT NULL DEFAULT '',
    meta_image_hash TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    archetype TEXT NOT NULL DEFAULT 'blueprint_editorial',
    format TEXT NOT NULL DEFAULT 'reel_mp4',
    video_path TEXT NOT NULL DEFAULT '',
    gif_path TEXT NOT NULL DEFAULT '',
    primary_text TEXT NOT NULL DEFAULT '',
    headline TEXT NOT NULL DEFAULT '',
    cta_type TEXT NOT NULL DEFAULT 'LEARN_MORE',
    destination_url TEXT NOT NULL DEFAULT '',
    compliance_ok INTEGER NOT NULL DEFAULT 1,
    compliance_notes TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    ad_set_id INTEGER NOT NULL REFERENCES ad_sets(id) ON DELETE CASCADE,
    creative_id INTEGER NOT NULL REFERENCES ad_creatives(id) ON DELETE CASCADE,
    meta_ad_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    funnel_stage TEXT NOT NULL DEFAULT 'blog',
    topic TEXT NOT NULL DEFAULT 'general',
    product_label TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PAUSED',
    last_rotated_at INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ad_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL REFERENCES ads(id) ON DELETE CASCADE,
    ts INTEGER NOT NULL DEFAULT 0,
    impressions INTEGER NOT NULL DEFAULT 0,
    reach INTEGER NOT NULL DEFAULT 0,
    frequency REAL NOT NULL DEFAULT 0.0,
    spend_cents INTEGER NOT NULL DEFAULT 0,
    clicks INTEGER NOT NULL DEFAULT 0,
    landing_page_views INTEGER NOT NULL DEFAULT 0,
    thruplays INTEGER NOT NULL DEFAULT 0,
    ctr REAL NOT NULL DEFAULT 0.0,
    cpc_cents REAL NOT NULL DEFAULT 0.0,
    cpm_cents REAL NOT NULL DEFAULT 0.0,
    purchases INTEGER NOT NULL DEFAULT 0,
    purchase_value_cents INTEGER NOT NULL DEFAULT 0,
    roas REAL NOT NULL DEFAULT 0.0
);

CREATE INDEX IF NOT EXISTS idx_ad_metrics_ad_ts ON ad_metrics(ad_id, ts);

CREATE TABLE IF NOT EXISTS ad_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    ad_id INTEGER DEFAULT NULL REFERENCES ads(id) ON DELETE SET NULL,
    ad_set_id INTEGER DEFAULT NULL REFERENCES ad_sets(id) ON DELETE SET NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    applied INTEGER NOT NULL DEFAULT 0,
    ts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS capi_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    event_id TEXT NOT NULL UNIQUE,
    event_name TEXT NOT NULL,
    event_time INTEGER NOT NULL DEFAULT 0,
    source_url TEXT NOT NULL DEFAULT '',
    value_cents INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    ad_id INTEGER DEFAULT NULL REFERENCES ads(id) ON DELETE SET NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    response_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL DEFAULT 0
);

-- ── asset ledger: every visual ever placed in a Reel ───────────────────────
-- Selection used to rotate a pool in memory, which meant two Reels on the same
-- topic drew the same clips in the same order: the pool is small (a handful of
-- clips per topic) and nothing persisted what had already aired. This table is
-- the memory. `phash` is a perceptual hash of the first frame, so a clip
-- re-uploaded under a different id is still recognised as the same picture.
CREATE TABLE IF NOT EXISTS asset_usage (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_key     TEXT NOT NULL,                 -- library filename, stable per asset
    kind          TEXT NOT NULL DEFAULT 'clip',  -- clip|photo|cover
    provider      TEXT NOT NULL DEFAULT '',      -- coverr|pexels|mixkit|bundled
    topic         TEXT NOT NULL DEFAULT 'general',
    phash         TEXT NOT NULL DEFAULT '',
    query         TEXT NOT NULL DEFAULT '',
    use_count     INTEGER NOT NULL DEFAULT 0,
    first_used_at INTEGER NOT NULL DEFAULT 0,
    last_used_at  INTEGER NOT NULL DEFAULT 0,
    last_post_id  INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_asset_usage_key ON asset_usage(asset_key, kind);
CREATE INDEX IF NOT EXISTS idx_asset_usage_pick ON asset_usage(kind, topic, use_count, last_used_at);
CREATE INDEX IF NOT EXISTS idx_asset_usage_phash ON asset_usage(phash) WHERE phash != '';

-- Which assets went into which post, so a re-render can reuse its own frames
-- and a duplicate audit can say exactly where a picture aired before.
CREATE TABLE IF NOT EXISTS asset_placements (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id    INTEGER NOT NULL,
    scene_idx  INTEGER NOT NULL DEFAULT 0,
    asset_key  TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'clip',
    query      TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_asset_placements_post ON asset_placements(post_id);
CREATE INDEX IF NOT EXISTS idx_asset_placements_key ON asset_placements(asset_key);
"""

# Columns added after v1. SQLite has no "ADD COLUMN IF NOT EXISTS", so these
# are applied by _migrate() against the live table list.
ADDED_COLUMNS: list[tuple[str, str, str]] = [
    # (table, column, definition)
    ("posts", "audio_json", "TEXT NOT NULL DEFAULT '{}'"),
    # 1 when the script was written by the offline templates because every
    # LLM provider was unreachable. The post is still complete and on-brand,
    # but it is a tip script rather than the book story, and without this the
    # dashboard showed no difference between the two.
    ("posts", "written_offline", "INTEGER NOT NULL DEFAULT 0"),
    ("posts", "is_trial", "INTEGER NOT NULL DEFAULT 0"),
    ("posts", "loop_safe", "INTEGER NOT NULL DEFAULT 0"),
    ("posts", "recycled_from", "INTEGER DEFAULT NULL"),
    ("posts", "gif_path", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "archetype", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "story_fp", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "source_post_id", "INTEGER DEFAULT NULL"),
    ("posts", "publish_started_at", "INTEGER NOT NULL DEFAULT 0"),
    ("posts", "review_note", "TEXT NOT NULL DEFAULT ''"),
    ("posts", "render_started_at", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "use_trending_audio", "INTEGER NOT NULL DEFAULT 1"),
    ("accounts", "facebook_crosspost", "INTEGER NOT NULL DEFAULT 1"),
    ("accounts", "trial_rate", "REAL NOT NULL DEFAULT 0.0"),
    ("metrics", "replays", "INTEGER DEFAULT 0"),
    ("metrics", "views_available", "INTEGER NOT NULL DEFAULT 0"),
    ("metrics", "skip_rate", "REAL DEFAULT NULL"),
    # Trending audio decays fast. `trending_rank` is now the CURRENT rank from
    # the latest pull; `last_trending_at` is when the track was last actually
    # seen trending, which is what freshness scoring keys off.
    ("audio_tracks", "last_trending_at", "INTEGER NOT NULL DEFAULT 0"),
    ("audio_tracks", "peak_rank", "INTEGER NOT NULL DEFAULT 999"),
    ("audio_tracks", "discovered_at", "INTEGER NOT NULL DEFAULT 0"),
    ("audio_tracks", "download_url", "TEXT NOT NULL DEFAULT ''"),
    ("audio_tracks", "tags", "TEXT NOT NULL DEFAULT ''"),
    ("clicks", "ad_id", "INTEGER DEFAULT NULL"),
    ("clicks", "fbclid", "TEXT NOT NULL DEFAULT ''"),
    ("clicks", "fbp", "TEXT NOT NULL DEFAULT ''"),
    ("conversions", "ad_id", "INTEGER DEFAULT NULL"),
    ("conversions", "event_id", "TEXT NOT NULL DEFAULT ''"),
]


def close_connection() -> None:
    """Drop this thread's connection so the database file can be replaced.

    SQLite keeps the file (and its -wal/-shm siblings) open for the life of a
    connection. On Windows that makes the file unreplaceable, and on every
    platform it risks a restored database being mixed with a stale WAL. A
    restore therefore has to close first and let the next connect() reopen.
    """
    conn = getattr(_local, "conn", None)
    if conn is None:
        return
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    try:
        conn.close()
    except sqlite3.Error:
        pass
    _local.conn = None


def connect() -> sqlite3.Connection:
    """Thread-local connection. Cheap to call."""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        return conn
    conn = sqlite3.connect(
        settings().db_file, timeout=30.0, isolation_level=None, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.execute("PRAGMA foreign_keys=ON")
    # 4 MB page cache. Deliberately modest — this is the low-RAM target.
    cur.execute("PRAGMA cache_size=-4000")
    cur.execute("PRAGMA temp_store=MEMORY")
    cur.close()
    _local.conn = conn
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Additive, idempotent column migrations.

    Everything in ADDED_COLUMNS has a DEFAULT, so an existing row stays valid
    and a half-applied migration can simply be re-run.
    """
    for table, column, definition in ADDED_COLUMNS:
        try:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        except sqlite3.Error:
            continue
        if not cols or column in cols:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        except sqlite3.Error:
            pass

    _add_virality_columns(conn)
    _backfill_story_fingerprints(conn)
    _enforce_story_uniqueness(conn)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_posts_story_source "
        "ON posts(account_id, source_post_id) "
        "WHERE format='story' AND source_post_id IS NOT NULL"
    )


def story_content_fingerprint(title: str, slides: Any, keyword: str = "") -> str:
    """Fingerprint visible Story copy so old and new teasers share one rule."""
    if isinstance(slides, str):
        try:
            slides = json.loads(slides)
        except (TypeError, ValueError):
            slides = []
    parts = [str(title or ""), str(keyword or "")]
    if isinstance(slides, list):
        for slide in slides[:4]:
            if not isinstance(slide, dict):
                continue
            for key in ("text", "support", "keyword"):
                value = str(slide.get(key) or "").strip()
                if value:
                    parts.append(value)
    normalized = [re.sub(r"\s+", " ", value).strip().casefold() for value in parts]
    if not any(normalized):
        return ""
    raw = "|".join(normalized).encode("utf-8")
    return "story:" + hashlib.sha256(raw).hexdigest()[:32]


def _backfill_story_fingerprints(conn: sqlite3.Connection) -> None:
    """Bring older Story rows into the same durable duplicate check."""
    try:
        rows = conn.execute(
            "SELECT id,title,slides_json,cta_keyword FROM posts "
            "WHERE format='story' AND COALESCE(story_fp,'')=''"
        ).fetchall()
        for row in rows:
            fingerprint = story_content_fingerprint(
                row["title"], row["slides_json"], row["cta_keyword"],
            )
            if fingerprint:
                conn.execute("UPDATE posts SET story_fp=? WHERE id=?", (fingerprint, row["id"]))
    except sqlite3.Error:
        # A partially migrated database can retry this idempotent backfill at
        # the next startup; do not prevent service startup over old rows.
        return


def _add_virality_columns(conn) -> None:
    """Carry the predictor's judgement on the post it judged.

    Kept on the row rather than recomputed: the score that mattered is the one
    the post was admitted with, and recomputing later against a changed
    heuristic would quietly rewrite history.
    """
    cols = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
    if "virality_score" not in cols:
        conn.execute("ALTER TABLE posts ADD COLUMN virality_score INTEGER DEFAULT 0")
    if "virality_json" not in cols:
        conn.execute("ALTER TABLE posts ADD COLUMN virality_json TEXT DEFAULT '{}'")
    if "series_id" not in cols:
        conn.execute("ALTER TABLE posts ADD COLUMN series_id INTEGER DEFAULT NULL")
    if "series_episode" not in cols:
        conn.execute("ALTER TABLE posts ADD COLUMN series_episode INTEGER DEFAULT 0")

    # Carousels ship as video clips with a licensed bed under them by default.
    # It is a column rather than a constant because it is a real trade-off:
    # clips upload slower than stills, and an account on a thin connection may
    # rightly want them silent.
    acols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
    if "carousel_audio" not in acols:
        conn.execute("ALTER TABLE accounts ADD COLUMN carousel_audio INTEGER DEFAULT 1")

    # The daily posting target used to be allowed up to 15, which is far past
    # the point where any measured study still shows a gain and well into the
    # range that reads as spam to an audience. Every read path clamps to
    # MAX_POSTS_PER_DAY, so a stored 15 would display as the ceiling while the
    # row still said 15 — two different numbers for one setting. Bring the
    # rows down once, here, so what is stored is what is enforced.
    stale = conn.execute(
        "SELECT COUNT(*) FROM accounts WHERE posts_per_day > ?", (MAX_POSTS_PER_DAY,)
    ).fetchone()[0]
    if stale:
        conn.execute(
            "UPDATE accounts SET posts_per_day=? WHERE posts_per_day > ?",
            (float(MAX_POSTS_PER_DAY), MAX_POSTS_PER_DAY),
        )


def _enforce_story_uniqueness(conn: sqlite3.Connection) -> None:
    """Make "no duplicate stories" a database guarantee, not a convention.

    The planner already checks story fingerprints before queueing, but that
    check is advisory: it runs in Python, against a snapshot, and anything
    that inserts a post by another route — a retry, a recycle, a manual
    re-plan, two planner runs overlapping — can slip past it. A partial unique
    index makes the database refuse the second copy outright, so a duplicate
    becomes an error at the point of insert rather than a surprise in the feed.

    Partial (`WHERE story_fp != ''`) because older rows and formats that carry
    no fingerprint must stay insertable.
    """
    try:
        rows = conn.execute(
            """SELECT account_id, story_fp, COUNT(*) n
                 FROM posts WHERE story_fp != ''
                GROUP BY account_id, story_fp HAVING n > 1"""
        ).fetchall()
    except sqlite3.Error:
        return

    # The index cannot be built while duplicates exist. Keep the oldest of
    # each group — it may already be published — and mark the remaining rows
    # with unique retired keys so startup does not keep reprocessing them.
    for row in rows:
        try:
            conn.execute(
                """UPDATE posts SET story_fp = 'legacy-duplicate:' || id
                    WHERE account_id = ? AND story_fp = ?
                      AND id NOT IN (
                          SELECT id FROM posts
                           WHERE account_id = ? AND story_fp = ?
                           ORDER BY (status='published') DESC, id ASC LIMIT 1)""",
                (row[0], row[1], row[0], row[1]),
            )
        except sqlite3.Error:
            continue

    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_posts_story_fp "
            "ON posts(account_id, story_fp) WHERE story_fp != ''"
        )
    except sqlite3.Error:
        # Something still collides; leave the advisory check in charge rather
        # than failing startup over it.
        pass


def init_db() -> None:
    conn = connect()
    conn.executescript(SCHEMA)
    _migrate(conn)
    cur = conn.execute("SELECT value FROM meta WHERE key='schema_version'")
    row = cur.fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),)
        )
    else:
        conn.execute(
            "UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),)
        )


@contextmanager
def tx():
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


# ── small query helpers ─────────────────────────────────────────────────────
def q(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    return connect().execute(sql, tuple(params)).fetchall()


def q1(sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
    return connect().execute(sql, tuple(params)).fetchone()


def ex(sql: str, params: Iterable[Any] = ()) -> int:
    cur = connect().execute(sql, tuple(params))
    return cur.lastrowid or 0


def now() -> int:
    return int(time.time())


def jdump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def jload(raw: str | None, default: Any = None):
    if not raw:
        return default if default is not None else []
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default if default is not None else []


def log_event(message: str, level: str = "info", scope: str = "app", **data) -> None:
    try:
        ex(
            "INSERT INTO events(ts,level,scope,message,data) VALUES(?,?,?,?,?)",
            (now(), level, scope, message[:500], jdump(data)),
        )
        # Keep the log bounded; this table is the only thing that grows unchecked.
        if now() % 50 == 0:
            ex("DELETE FROM events WHERE id < (SELECT MAX(id)-5000 FROM events)")
    except Exception:
        pass


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def rows_to_dicts(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]
