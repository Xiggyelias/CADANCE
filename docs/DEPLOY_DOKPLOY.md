# Deploying on Dokploy

Dokploy is the fastest route to the one thing Cadence cannot do locally:
**be reachable on a public HTTPS domain.** Instagram fetches every rendered
image and video over the internet, so until that exists, nothing publishes.
Dokploy supplies Traefik and Let's Encrypt, so the domain and certificate are
handled for you.

Budget: a **$6–12/month VPS** (2 GB) comfortably runs Cadence. See the sizing
table at the bottom before enabling the HyperFrames renderer — that one needs
considerably more.

---

## 1. Point a domain at your server

An A record for `cadence.yourdomain.com` → your VPS IP. Let it propagate before
you deploy, or Let's Encrypt will fail the challenge and you'll have to retry.

## 2. Create the application in Dokploy

**Projects → Create Project → Create Service → Compose.**

| Field | Value |
|---|---|
| Source | your Git repository |
| Compose path | `deploy/dokploy/docker-compose.yml` |
| Branch | `main` |

## 3. Environment variables

Dokploy's **Environment** tab. Generate the two secrets first:

```bash
openssl rand -hex 32     # CADENCE_SECRET_KEY
openssl rand -hex 12     # CADENCE_ADMIN_PASSWORD
```

```ini
DOMAIN=cadence.yourdomain.com
CADENCE_SECRET_KEY=<the 32-byte hex>
CADENCE_ADMIN_PASSWORD=<the 12-byte hex>

# Leave true. Flip it from the dashboard's "Go live" button, not here.
CADENCE_DRY_RUN=true
CADENCE_AUTOPILOT=false

# Instagram — see SETUP_GRAPH_API.md. Can be added after the first deploy.
META_APP_ID=
META_APP_SECRET=
META_WEBHOOK_VERIFY_TOKEN=<any random string you invent>

# Source-based captions are the default. Optional AI calls require explicit opt-in.
CADENCE_AI_ENABLED=false
CADENCE_LLM_PROVIDER=offline
```

`CADENCE_SECRET_KEY` and `CADENCE_ADMIN_PASSWORD` have no defaults — the compose
file fails fast rather than silently booting with a host-derived fallback key
that would make your stored Instagram tokens unreadable after any migration.

## 4. Deploy

Hit **Deploy**. First build takes 3–6 minutes (the Inter font download and the
Python wheels). Then:

```
https://cadence.yourdomain.com/health   →   {"ok":true,"scheduler":true}
```

Sign in at `https://cadence.yourdomain.com` with your admin password.

## 5. Seed and verify

In Dokploy's **Terminal** for the service:

```bash
python run.py seed-blog "https://balancebodyblueprint.blogspot.com/" balancebodyblueprint
python run.py status
```

`status` should now show **no blockers** for hosting. What remains is Instagram
itself — the Meta app and the account connection.

## 6. Go live

Once the queue looks right, press **Go live** on the dashboard. No redeploy and
no env edit: the flag lives in the database, so it survives restarts and is
reversible in one click.

---

## Persistence — read this before your first redeploy

Everything that matters lives in the `cadence-data` volume:

- `cadence.db` — encrypted Instagram tokens, your content library, everything
  the strategy model has learned, and the revenue history behind attribution
- `media/` — rendered images and video
- `backups/` — nightly snapshots, 7 kept

Dokploy preserves named volumes across redeploys. It does **not** back them up
off-box. Cadence takes a nightly in-container snapshot, but that lives on the
same disk — so pull one down periodically:

```bash
docker cp <container>:/app/data/backups ./cadence-backups
```

Losing the database loses months of model learning, which cannot be rebuilt.

---

## Sizing

| Setup | RAM | Notes |
|---|---|---|
| Cadence only | **1 GB** works, 2 GB comfortable | ~150 MB idle, ~300 MB peak mid-render |
| Cadence + HyperFrames | **4 GB minimum** | Chromium alone wants 1–2 GB per render |

Cadence's built-in renderer is the default precisely because it needs no
browser. Start there.

---

## Optional: the HyperFrames renderer

[HyperFrames](https://github.com/heygen-com/hyperframes) (HeyGen, Apache-2.0)
turns HTML into deterministic MP4. It produces far richer motion than drawing
frames with Pillow — real CSS animation, transitions, a component catalog.

**How it works, and why that costs:** it launches Chromium through Puppeteer,
screenshots every frame, then encodes with ffmpeg
(`src/capture/launchCaptureBrowser.ts` → `captureCompositionFrame.ts`). A
browser per render is 1–2 GB. That is the exact dependency Cadence was built to
avoid, so it is opt-in and off by default.

Enable it:

```bash
docker compose --profile hyperframes up -d
```

and set `CADENCE_RENDER_BACKEND=hyperframes`.

**Three ways to use HyperFrames, cheapest first:**

1. **Don't** — Cadence's ffmpeg renderer already produces loop-closed, music-
   mixed Reels at 1080×1920. Start here and only move if the motion is the
   thing holding you back.
2. **HyperFrames Cloud** — the repo ships `src/commands/cloud/render.ts`, a
   hosted render API. Your VPS stays at 1 GB and the heavy work happens
   elsewhere. Best value if you render a handful of Reels a day.
3. **Self-host the sidecar** — the profile above. Full control, no per-render
   fee, but you are paying for a 4 GB box continuously to use Chromium for a
   few minutes a day.

**OpenMotion** ([nexu-io/openmotion](https://github.com/nexu-io/openmotion)) is
a full editor built *on* HyperFrames — it pins `HYPERFRAMES_VERSION` in its own
`hyperframes.ts`. It is a desktop/studio product, not a headless render
service, so it is the wrong shape for a server. Use it to design a composition
by hand, then render that composition through HyperFrames.

---

## Troubleshooting

**Publishing fails with a media error.** Almost always the public URL. Check
from outside your network:

```bash
curl -I https://cadence.yourdomain.com/m/<some-rendered-file>.jpg
```

Must return `200`. If Traefik is stripping it, confirm `DOMAIN` matches the
certificate exactly.

**Container restarts during a reel render.** Out of memory. Raise
`CADENCE_MEM_LIMIT` to `1g`, or lower `CADENCE_MAX_RSS_MB` so Cadence defers
heavy jobs sooner instead of being killed.

**Let's Encrypt fails.** DNS hadn't propagated when you deployed. Wait, then
redeploy — Traefik retries the challenge.

**HyperFrames renders crash on large frames.** Chromium needs real shared
memory; the compose sets `shm_size: 1gb` for this. Don't lower it.
