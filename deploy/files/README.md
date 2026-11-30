# Persistent data

Dokploy keeps this directory across redeploys. Cadence mounts
`cadence-data/` at `/app/data` inside the container, which holds:

- `cadence.db` — connected accounts and their **encrypted Instagram tokens**,
  the content library built from your blog, and everything the strategy model
  has learned
- `media/` — rendered Reels, carousels and Stories
- `backups/` — nightly snapshots, 7 retained

**Do not delete this directory.** Losing it disconnects every account and
erases months of learning. Cadence detects the loss at startup and restores
from the newest backup, but only if the backups are still here.
