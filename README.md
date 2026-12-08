# Cadence

Cadence turns a blog into a measured Instagram publishing loop. Once connected,
it can run routine publishing and learn from results, with explicit setup gates
and review holds for risky health or outcome claims.

Built for [balancebodyblueprint.blogspot.com](https://balancebodyblueprint.blogspot.com/),
but it works with any RSS/Atom feed.

```
blog feed  →  atomiser  →  strategy  →  renderer  →  Instagram  →  insights
                  ↑                                      ↓            ↓
                  └────────── learner ←── conversions ←── link router
```

---

## What it actually does

**Reads your blog.** Polls the feed, walks the archive, and breaks every article
into reusable pieces — hooks, tips, myths, mistakes, FAQs, stats. Your blog's
127 posts became **1,831 content pieces**, roughly a year of posting.

**Decides what to post.** A Thompson-sampling learner compares seven creative
treatments separately for Reels and carousels, pools results and retains topic
and posting-window data for analysis. Reels open on a clear viewer question or
source-backed detail and deliver the promised answer in the same video. The
carousel test action compares three different reading paths.

**Makes the media.** The lightweight Pillow + ffmpeg renderer is the default.
HyperFrames is an optional explicit opt-in through `CADENCE_RENDER_BACKEND=hyperframes`
and a non-off `CADENCE_HYPERFRAMES_MODE`:
- **Built-in lightweight renderer** (`Pillow` + `ffmpeg` + kinetic word stagger):
  runs on a $5/month, 1 GB VPS (~300 MB peak) with no headless browser required.
- **HyperFrames cinema renderer** (`story_cinema` HTML/Chromium + neural
  `edge-tts` / OpenAI TTS narration): generates story-led 9:16 Reels whose cuts
  and animations lock directly to spoken `WordBoundary` pause timestamps, plus
  palette GIFs (`CADENCE_GENERATE_GIF=true`) for blog, DM, and ad placements.

**Writes the caption.** A clear opening, useful source-backed details and one
next step to the article and guides on the profile link. Rule-based writing is
the default, with no AI calls or model credits. Optional model writing or
neural narration requires an explicit `CADENCE_AI_ENABLED=true` setting.

**Adds the music.** Via Instagram's Audio API (shipped June 2026), so trending
audio is attached by id and mixed by Instagram — legitimate, unlike the
embed-a-commercial-track trick most automation tools use. Falls back to your own
royalty-free library. See [MUSIC.md](docs/MUSIC.md).

**Learns from results.** Cadence uses the account's observed insights to tune
formats and timing. A 15-Reel batch starts rendering immediately and live
autopilot publishes eligible posts in spaced slots throughout active hours.
The default daily target for new accounts is 15; preparing a 15-Reel batch sets
that target for the selected account, and Settings can lower it later. No
system can promise viral reach. See
[VIRAL.md](docs/VIRAL.md).

**Publishes and replies.** Uses Instagram's official Graph API and sends a
configured guide reply when someone requests it with a comment keyword.

**Closes the loop.** Every outbound link is trackable, so a sale attaches to the
post that caused it — and the learner starts favouring content that *sells*,
not content that merely performs.

---

## The comment-to-DM funnel

Comment-keyword replies are one optional way to deliver a guide someone asks
for. Configure the offer and reply text, keep it factual, and avoid using the
keyword in every post. Cadence applies duplicate prevention, per-rule caps and
whole-word matching (`resetting my routine` will not fire `RESET`). Nothing is
sent in dry run, and personal health questions are held for a person.

---

## Running on a small VPS

Target: **1 vCPU / 1 GB RAM**, the $4–6/month tier anywhere.

Measured on this build: **36 MB idle**, 110–180 MB running, ~300 MB peak during
a Reel render.

What makes that possible is mostly what is *absent*:

| Instead of | Cadence uses | Saves |
|---|---|---|
| Postgres | SQLite in WAL mode | ~150 MB |
| Redis + Celery | APScheduler, 1 thread, SQLite queue | ~80 MB |
| Selenium / Puppeteer | the HTTP API directly | ~250 MB |
| React + node_modules | 35 KB of vanilla JS | a build step |
| An image model | Pillow primitives | a GPU |
| lxml | stdlib HTML parsing | ~25 MB |

Plus: a memory guard that defers heavy jobs instead of risking the OOM killer,
`ffmpeg -threads 1`, one canvas open at a time, a bounded font cache, and a
`MemoryMax` in the unit file so systemd restarts cleanly if anything ever leaks.

---

## Install

### On a VPS (Debian/Ubuntu)

```bash
git clone <this repo> /opt/cadence && cd /opt/cadence
sudo bash deploy/install.sh yourdomain.com
```

Sets up swap, ffmpeg, fonts, the venv, systemd, nginx and a TLS certificate,
and prints your dashboard password.

### With Docker

```bash
cp .env.example .env
docker compose -f deploy/docker-compose.yml up -d
```

Put a TLS proxy in front and set `CADENCE_PUBLIC_URL` to that domain. On a 1 GB
box the native install is still the better choice — the Docker daemon costs
60–90 MB you could spend on a Reel render.

### Locally

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
cp .env.example .env
python run.py seed-blog "https://balancebodyblueprint.blogspot.com/" yourhandle
python run.py serve
```

Open <http://localhost:8080>. It starts in **dry run**: everything plans,
renders and queues, nothing reaches Instagram.

---

## First 30 minutes

1. **`python run.py doctor`** — checks ffmpeg, fonts, memory, config.
2. **Seed the blog** (above). Watch the library fill.
3. **Dashboard → Home → Write up to 4 Reels.** Cadence queues one companion
   Story after a Reel publishes and tests a Carousel on Wednesday and Friday.
4. **Connect Instagram** — Settings → Connection. See
   [docs/SETUP_GRAPH_API.md](docs/SETUP_GRAPH_API.md). You need a Business or
   Creator account linked to a Facebook Page.
5. **Set `CADENCE_PUBLIC_URL`** to your real domain. Instagram fetches media
   from your server, so localhost cannot work.
6. **Funnel tab** — copy your bio link into Instagram. Point your Selar
   webhook at the conversion URL.
7. Preview the first batch and confirm the source material and visual style.
   Resolve the dashboard's live blockers, switch off dry run, then enable
   automatic publishing. Flagged health or outcome claims stay in review.
   The default pace is 6 posts a day, with a hard limit of 6 per account.
   Cadence spaces the posts and does not send the batch as a burst. Reels are
   capped at 4 per day, companion Stories at 1 per day, and Carousels are
   reserved for Wednesday and Friday. The rolling queue is limited to three
   days so repeated planning cannot create a months-long backlog.

See [AUTONOMY.md](docs/AUTONOMY.md) for the live gates, safety holds and owner
actions when external services or credentials need attention.

---

## Multiple accounts

Add as many as you like — each has its own blog sources, brand kit, palette,
timezone, posting rate, library, strategy model, links and funnel. They share
one process and one database, which is the point: three accounts cost the same
RAM as one.

The rate limiter is per account, so they never contend.

---

## Configuration

Everything is in `.env` (see `.env.example`). The ones that matter:

| Variable | Why it matters |
|---|---|
| `CADENCE_DRY_RUN` | `true` until you've reviewed the queue. |
| `CADENCE_AUTOPILOT` | `false` keeps the approval queue. The Home control applies to all active accounts. |
| `CADENCE_PUBLIC_URL` | Instagram fetches media from here. Must be a real HTTPS domain. |
| `CADENCE_SECRET_KEY` | Encrypts stored tokens. `openssl rand -hex 32`. |
| `CADENCE_MAX_RSS_MB` | Memory ceiling. 380 on a 1 GB box. |
| `CADENCE_AI_ENABLED` | `false` by default; set `true` only to opt into model calls. |
| `CADENCE_LLM_PROVIDER` | `offline` by default; used only when AI is enabled. |

---

## Two adapters

**Graph API (default).** Official, sanctioned, stable. Does Reels, carousels,
images, Stories, insights, comment replies and the DM funnel — everything that
earns money here.

**Private API (off by default).** Drives Instagram's internal mobile API with
your password. **This violates the Instagram Terms of Use and can get the
account permanently disabled.** It exists only for cold DMs, follow/unfollow and
writing the bio link — the first two of which are also the fastest way to lose
an account, and buy followers who never purchase anything.

You do not need it. Read [docs/ADAPTERS.md](docs/ADAPTERS.md) before enabling it.

---

## What it will not do

Deliberate limits, not missing features:

- **Never answers a medical question.** Anything that reads as a personal health
  question is flagged for you and left alone — no template, no model.
- **Never posts about sensitive subjects unaided.** Your blog has an Addiction
  section, and an earlier build cheerfully queued a carousel titled
  *Sex Addiction*. Articles on addiction, eating disorders, self-harm, grief and
  similar are ingested and visible, but never atomised and never scheduled.
  Those need a person deciding tone and framing — not a template engine and a
  bandit optimising for shares.
- **Holds health and outcome claims for source review.** It does not quietly
  rewrite a claim into a different unsupported promise.
- **No cold DMs on the official adapter.** Instagram offers no API for it, by
  design, and that is the right design.
- **No follower-count vanity.** The reward function weights sends, saves and
  attributed revenue above likes.
- **No engagement pods, no bought followers, no hashtag stuffing.** The hashtag
  blocklist actively strips `#followforfollow` and its relatives, because that
  engagement never converts and pollutes your reach pool.

---

## Commands

```bash
python run.py serve                     # dashboard + scheduler
python run.py doctor                    # environment, hyperframes & voiceover check
python run.py status                    # what works, what is missing, go-live blockers
python run.py seed-blog <url> <handle>  # create an account from a blog
python run.py sync-catalog [handle]     # re-scan blog & storefront books into links/DMs
python run.py sync-music                # download curated royalty-free beats into data/music
python run.py generate-reels 15         # queue 15 unique non-duplicate Reels
python run.py generate-carousels 3      # queue unique photo-backed 4:5 Carousels
python run.py report [--save]           # generate shareable Pitch & Results report
python run.py once                      # one full pipeline cycle
python run.py preview <post_id>         # render one post, print the caption
python run.py render-gif <post_id>      # render HyperFrames Reel MP4 + palette GIF
python run.py ads-plan [handle]         # plan blog-first & book-sales Meta Ads funnel
python run.py ads-optimize [handle]     # sync ad metrics & run autonomous optimizer
python run.py ads-status [handle]       # inspect active campaigns, audiences & CAPI
python run.py backup                    # snapshot the database now
python run.py style                     # show or set palette and layout
python run.py test                      # run all offline verification suites
python scripts/style_preview.py         # render palette + layout comparison sheets
python scripts/reel_preview.py          # lay a rendered reel out as a filmstrip
```

---

## Docs

- [SETUP_GRAPH_API.md](docs/SETUP_GRAPH_API.md) — getting Instagram credentials
- [ADS_AUTONOMY.md](docs/ADS_AUTONOMY.md) — blog-first Meta Ads, CAPI, targeting & GIF workflows
- [VIRAL.md](docs/VIRAL.md) — what drives reach, what's automated, what needs you
- [MUSIC.md](docs/MUSIC.md) — trending audio, licensing, and which track to pick
- [ADAPTERS.md](docs/ADAPTERS.md) — official vs private, and the real risks
- [CONVERSIONS.md](docs/CONVERSIONS.md) — wiring Selar/Gumroad sales back in
- [STRATEGY.md](docs/STRATEGY.md) — how the learner works and how to tune it
- [DEPLOY_DOKPLOY.md](docs/DEPLOY_DOKPLOY.md) — deploying on Dokploy, and the optional HyperFrames renderer

---

## Layout

```
cadence/
  config.py        settings, env aliases, token encryption
  flags.py         runtime DRY_RUN / AUTOPILOT toggles stored in SQLite
  db.py            SQLite WAL schema, backups metadata, and helpers
  memory.py        soft RSS headroom guard
  backup.py        nightly SQLite snapshots
  pipeline.py      plan → render → publish → measure → learn → ads
  scheduler.py     APScheduler single-thread job runner
  instagram/       base · graph · private · mock · ratelimit
  ads/             compliance · targeting · meta_ads · planner · optimizer
  content/         ingest · atomizer · story · voiceover · anim_worlds
                   brand · captions · hashtags · audio · strategy
                   render_image · render_kinetic · render_video · render_hyperframes
  growth/          dm (comment→DM funnel) · engage (comment triage)
  funnel/          links (redirects, bio page, Selar/CAPI attribution)
  llm/             offline templates · Anthropic · OpenAI client wrapper
  api/app.py       FastAPI: dashboard, media routes, redirects, webhooks
  web/             the dashboard (zero build step)
  assets/          music/ (royalty-free beds) · scenes/ (full-bleed 9:16 plates)
Dockerfile         root container image (COPY . . → python run.py serve)
.dockerignore      excludes .git, .env, data/, and caches from image builds
deploy/            install.sh · systemd · nginx · docker-compose · dokploy/
docs/              setup, viral reach, audio API, ads autonomy, conversions, Dokploy
scripts/           smoke_test.py · test_ads_gif_hyperframes.py · style_preview.py · reel_preview.py
```

---

## Licence

Yours. Use it, change it, sell with it.

---

## Is it deployed?

Not unless you ran `deploy/install.sh` on a server. `python run.py serve` on
your own machine is a local instance — useful for reviewing the queue, but it
**cannot publish**, because Instagram fetches media from a public URL and
`localhost` is not one.

Run this at any time for a straight answer:

```powershell
python run.py status
```

It reports what works, what is missing, and what specifically blocks going
live — and exits non-zero if there are blockers, so it works in a deploy check.
