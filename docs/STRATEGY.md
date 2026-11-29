# How the strategy model works

## The problem

You have ~1,800 content pieces and can post maybe 1.5 times a day. Which piece,
in which format, with which hook, at what hour? That is roughly
6 topics × 4 formats × 6 hook styles × 6 hour-buckets = **864 combinations**,
and each trial costs you a day.

## The approach

Thompson sampling over a Beta posterior per *arm*, where an arm is
`(topic × format × hook_style × hour_bucket)`.

Each arm holds `Beta(α, β)`, starting at `Beta(1,1)` — a uniform prior, meaning
"no idea". To pick what to post, Cadence draws one sample from every arm's
posterior and takes the highest draw. Arms it has never tried have wide
posteriors, so they sometimes win by luck — that is the exploration, and it
costs nothing to arrange.

Thompson sampling rather than ε-greedy because it explores in proportion to
genuine uncertainty. With only a few hundred trials ever available, spending a
fixed 10% on random choices is wasteful; sampling concentrates exploration where
the model is actually unsure.

## The reward

A post scores in `[0, 1]`:

```
reward = 0.28 · min(1, sends/reach    ÷ 0.012)
       + 0.22 · min(1, saves/reach    ÷ 0.025)
       + 0.10 · min(1, likes/reach    ÷ 0.070)
       + 0.15 · min(1, follows/reach  ÷ 0.006)
       + 0.25 · min(1, revenue/1k reach ÷ $2.50)

then, for video:  reward = 0.85·reward + 0.15·min(1, watch_s/12)
```

Then `α += reward`, `β += (1 − reward)`.

**Why those weights.** Adam Mosseri has named sends-per-reach, likes-per-reach
and average watch time as the signals Instagram ranks on, with sends the one
most tied to reaching non-followers. Saves sit next to shares in Instagram's own
creator guidance. Likes are deliberately down-weighted: they are the easiest
metric to move and the least correlated with anything you care about.

Revenue carries 25% on its own. That is the whole point — an account optimised
for engagement grows an audience that never buys.

**Normalisation.** Everything is a *rate*, not a count, so a post that reached
400 people competes fairly against one that reached 40,000.

**Maturity gate.** A post is only scored once it is ~20 h old and has reached at
least 30 accounts. Scoring early rewards whatever posted at a busy hour.

## The format guard

Left alone, a bandit that gets one lucky Reel collapses to posting only Reels by
week two — a well-known failure mode when arms are correlated and trials are
few.

So the mix is clamped:

| Format | Band |
|---|---|
| Reel | 50–70% |
| Carousel | 18–32% |
| Image | 4–15% |
| Story | 2–12% |

Any format below its floor jumps the queue. The bandit reallocates *within* the
bands. These numbers follow the 2026 data: Reels win cold reach (roughly a third
more than carousels), carousels win saves and depth.

## The coherence rule

Slides for one post come from **one article**. This is not a modelling decision,
it is a quality one: a carousel whose cover asks about workout timing and whose
slides discuss drinking water reads as machine-made, because it is. Cadence only
widens the net when a single article is too thin to fill the deck.

## The freshness guard

An atom used within 45 days will not be picked again. Fingerprints are hashed
over the meaningful words, so the same idea reworded is also caught. This is
what stops the account becoming visibly repetitive — the single most common tell
of an automated feed.

## Reading the Analytics tab

**Tried** — how many posts that arm has. Under ~5 the score is mostly prior;
ignore it.

**Score** — `α / (α + β)`, the posterior mean. Treat it as a ranking, not a
probability.

**Revenue** — attributed sales. The column that should drive your decisions.

## Tuning it

All in `cadence/content/strategy.py`:

- **Different goal?** Change `WEIGHTS`. Chasing followers over sales: raise
  `follow_rate`, drop `revenue_per_1k`.
- **Benchmarks wrong for your niche?** `TARGETS` is what a 1.0 means. If you
  routinely beat 2.5% saves, raise it or every post scores 1.0 and the model
  stops discriminating.
- **Different posting hours?** `CANDIDATE_HOURS`.
- **Different mix?** `FORMAT_BANDS`.

## Cold start

The first ~2 weeks are mostly exploration and the leaderboard will look noisy.
That is correct behaviour, not a bug. Useful signal needs roughly 20–30
published posts with metrics. Until then it is a very good scheduler.

To speed it up: post 2–3×/day for the first fortnight so trials accumulate
faster, then drop to a sustainable rate.
