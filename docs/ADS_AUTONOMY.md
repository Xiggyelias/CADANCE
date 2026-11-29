# Autonomous Meta Ads & HyperFrames GIF Engine

Cadence pairs organic Instagram content with an autonomous Meta Marketing API (v22.0) and Conversions API (CAPI) media-buying loop tailored for **Balance Body Blueprint** (`https://balancebodyblueprint.blogspot.com/`).

## Strategy: Blog-First Traffic + Book Conversion Funnel

By default (`CADENCE_AD_BLOG_SHARE=0.70`), Cadence allocates paid budget in two complementary stages:

1. **70% Blog Reader & Pixel Feeder (`OUTCOME_TRAFFIC` / `LANDING_PAGE_VIEWS`)**
   - Promotes creative Reels and animated GIF ads into high-converting articles on `balancebodyblueprint.blogspot.com` via tracked `/l/<slug>?s=ad` links.
   - Builds warm Meta Pixel **Website Custom Audiences** (`BBB Blog Visitors 30d`), **IG Engagers 90d**, and **1% Lookalikes** while letting readers discover book banners and email opt-ins naturally on the blog.
2. **30% Book Sales & Retargeting (`OUTCOME_SALES` / `OFFSITE_CONVERSIONS`)**
   - Retargets warm blog visitors and Instagram engagers with direct ads matched by topic to Balance Body Blueprint's Selar / Gumroad books (`RESET`, `ENERGY`, `BLUEPRINT`, `PLAYBOOK`, `METABOLISM`).

## Why Reels (`.mp4`) and `.gif` Work Together

Meta and Instagram enforce strict container rules:

- **Instagram Graph API (organic Reels & Stories)** and **Meta Reels Ads** reject raw `.gif` uploads and require H.264 `.mp4` / `.mov`.
- **Blog articles, Blogger promo widgets, DMs, and Meta feed image-ad slots** benefit directly from lightweight, palette-optimized infinite-loop `.gif` animations.

Cadence renders both automatically from the same creative composition:
- `HyperFrames` (`cadence/content/render_hyperframes.py`) renders bespoke 1080x1920 vertical HTML/CSS/SVG motion compositions across 6 archetypes (`blueprint_editorial`, `kinetic_hook`, `checklist_card`, `myth_vs_truth`, `data_pulse`, `book_spotlight`) into `.mp4`, or directly to `.gif` (`--format gif --fps 15 --gif-loop 0`).
- FFmpeg (`cadence/content/render_video.py`) provides two-pass `palettegen`/`paletteuse` `.gif` export (`mp4_to_gif()`) with clean fallback if headless Chrome / HyperFrames sidecar is disabled or constrained on RAM.

## Meta API & Targeting Guardrails

- **Creative payload (`v22.0`)**: uses `instagram_user_id` inside `object_story_spec` (never deprecated `instagram_actor_id`).
- **Advantage+ targeting**: uses `targeting_automation: {"advantage_audience": 1}`, Instagram placement filters (`reels`, `stream`, `story`), and topic interest seeds verified against `/search?type=adinterest`.
- **Health & Wellness + Personal Attributes compliance** (`cadence/ads/compliance.py`):
  - Enforces `age_min >= 18` on every ad set.
  - Blocks/rewrites second-person condition assumptions (*"struggling with acne?"*, *"your belly fat"*) and prohibited claims (*"miracle"*, *"overnight results"*, *"cure"*) before any creative reaches Meta review.

## Autonomous Optimizer Rules (`cadence/ads/optimizer.py`)

1. **Learning-phase protection**: holds decisions until an ad reaches at least `1,000` impressions or `1.5x` target CPA spend.
2. **Stop-loss pause**: pauses `book`/`retarget` ads after `>= 2x` target CPA with `0` purchases, and pauses `blog` ads with CTR `< 0.60%` after `1,500+` impressions.
3. **Controlled scaling**: raises winning ad set budgets by at most `+20%` per `24h` cooldown, strictly bounded by `CADENCE_AD_DAILY_BUDGET_CAP_CENTS`.
4. **Creative fatigue rotation**: when `frequency >= 2.8` and CTR weakens (`< 1.1%`), automatically rotates in a different HyperFrames motion archetype.
5. **Dry-run & approval defaults**: `CADENCE_AD_DRY_RUN=true` and `CADENCE_AD_AUTOPILOT=false` keep all campaigns `PAUSED` or simulated via `MockAdsClient` until you explicitly flip the switches in `.env` or the **Ads** dashboard tab.

## Blogger Integration & CAPI Deduplication

1. Run `python run.py ads-plan` (or click **Blogger Pixel & GIF embed** in the dashboard **Ads** tab) to copy the Pixel script (`PageView` + `ViewContent` with `eventID`) into your Blogger theme `<head>`.
2. Paste the generated animated GIF book card widget into Blogger posts or sidebar gadgets.
3. Point your Selar/Gumroad webhook at `https://<your-domain>/c/<token>` — `cadence/funnel/links.py` attributes clicks (`ad_id`, `fbclid`, `fbp`) and dispatches deduplicated `Purchase` events to Meta Conversions API (`POST /v22.0/<pixel_id>/events` with SHA-256 normalized `em`/`ph`/`external_id`).

## Useful Commands

```powershell
# Re-discover all blog & Selar books and repair topic-matched DM keywords
python run.py sync-catalog balancebodyblueprint

# Render a creative Reel MP4 + palette-optimized GIF for a post
python run.py render-gif <post_id>

# Plan the 70% blog / 30% book ad funnel (dry-run safe)
python run.py ads-plan balancebodyblueprint

# Pull insights and run autonomous stop-loss / scale / fatigue rules
python run.py ads-optimize balancebodyblueprint
python run.py ads-status balancebodyblueprint
```
