# Viral strategy

What Instagram actually rewards in 2026, what Cadence does about it
automatically, and what still needs you.

---

## The three signals that matter

Adam Mosseri has named them directly: **watch time**, **sends per reach**, and
**likes per reach**. Everything else is downstream.

The important one is **sends**. A send is someone caring enough to put your post
in a specific person's inbox, and it's the signal most tied to reaching people
who don't follow you. Likes are the easiest metric to move and the least
correlated with anything you care about — which is why Cadence weights them at
8% and sends at 26%.

Instagram also replaced "view rate" with **skip rate** in Reels Insights: the
share of viewers who swipe away inside the first 3 seconds. That tells you
exactly where the gate is.

---

## What Cadence does for you

### 1. The first frame is the whole game

Skip rate is measured in the first ~3 seconds, and reported benchmarks for
business Reels put average 3-second skip at **60–65%**. Two thirds of your
audience leave before the content starts.

So: no intro, no logo, no fade-in. Frame one is the hook at full size, legible
instantly. The renderer starts on the content and never dips to black between
frames — `fadeblack` is deliberately absent from the transition set, because a
mid-Reel dip to black reads as "this is over" and people swipe.

### 2. Seamless looping

Every Reel ends by fading back to its opening frame, so the restart is
invisible. Replays count as watch time, and with text content viewers genuinely
do loop — they missed a line. It's close to free retention.

The reward function now scores `replay_rate` explicitly, so the learner can tell
which content earns a second pass.

### 3. Trial Reels

Instagram's best growth feature and almost nobody uses it. A Trial Reel is shown
**only to people who don't follow you**. You get a clean read on whether content
works cold, without spending your existing audience's attention on an
experiment. If it performs, Instagram graduates it to your main feed by itself.

Cadence spends trials where uncertainty is highest: an untested combination gets
trialled at double the configured rate; a well-understood one goes straight to
the feed, because there's nothing left to learn.

Set it in Settings → Audio & reach. **25–30% is a sensible starting point.**
It's off by default.

### 4. Send-engineered captions

Every caption carries one line whose only job is to trigger a send, and it names
a *specific person the reader can picture*:

> "Send this to whoever's been scrubbing their face raw."
> "Tag the friend with fourteen serums and no barrier."

Not "share if you found this useful" — that names nobody and gets forwarded to
nobody. The lines are topic-specific for exactly this reason.

### 5. Recycling winners

Only a fraction of your followers saw any given post, your account has grown
since, and Instagram doesn't penalise a reworked repost. A proven idea re-cut
into a different format is the highest expected-value content you can make,
because the idea is already de-risked.

Daily, Cadence finds posts that are 30–180 days old and scored above 0.62, then
re-cuts them: **the format flips** (a Reel becomes a carousel), **the hook style
changes**, and the caption is regenerated. Returning followers see a genuinely
different piece; new followers see the idea for the first time.

Most accounts never do this and keep gambling on new ideas instead.

### 6. Format mix held in band

Reels 50–70%, carousels 18–32%, stills and Stories the rest. Reels win cold
reach; carousels win saves and depth. The bandit reallocates *inside* those
bands but can't collapse the feed into one format after a single lucky post.

### 7. Hook rotation with real feedback

Six hook styles — question, mistake, myth, number, plain, contrast — tested per
topic and per hour, scored on what happened. Within a few weeks the model knows
whether your audience responds to myth-busting or to plain instruction, which is
not something generic advice can tell you.

---

## What still needs you

Honest list. These matter and Cadence can't do them.

**Replying in the first hour.** The window where the ranker decides whether to
push a post is roughly the first hour. Cadence auto-replies to praise and to
questions it can answer from your own article, but a real reply from you in that
window is worth more than anything automated.

**Trend-jacking.** Reacting to something happening *this week* in the wellness
conversation. A machine working from your blog archive can't know that the
internet is arguing about creatine today.

**Your face and voice.** The highest-performing wellness accounts have a person
in them. Typographic Reels are an excellent floor, not a ceiling. If you ever
record pieces to camera, this system handles everything around them.

**Stories.** Cadence publishes Stories but can't use polls, quizzes or question
stickers — the API doesn't expose them, and those are what make Stories work for
audience relationships. Worth five manual minutes a day.

**Deciding what you're actually about.** The bandit optimises within the space
you give it. It can't decide that your account should be about skin barriers
specifically rather than wellness generally — and that kind of narrowing is
usually what makes an account take off.

---

## Realistic expectations

A system like this compounds; it does not spike.

| Phase | What happens |
|---|---|
| **Weeks 1–2** | Mostly exploration. The leaderboard looks noisy. This is correct, not broken. |
| **Weeks 3–6** | 20–30 posts with metrics. The model starts discriminating; your format mix and hook preferences emerge. |
| **Months 2–3** | Recycling kicks in. Audio preferences settle. Conversion data starts steering content toward what sells. |

**Posting 2–3×/day for the first fortnight** accumulates trials faster, then drop
to a sustainable rate. More trials early is worth more than consistency early.

**What won't happen:** one post doing 2 million views next Tuesday. Nothing
reliably produces that, and anything promising it is selling you something. What
this produces is a feed that posts good, on-brand, legally clean content every
day without you, gets measurably better at it, and routes the attention it earns
to a page that sells your guides.

---

## Tuning

All in `cadence/content/strategy.py`:

| Want | Change |
|---|---|
| Chase followers over sales | Raise `follow_rate`, lower `revenue_per_1k` in `WEIGHTS` |
| More cold testing | Raise `trial_rate` in Settings |
| Different format shape | `FORMAT_BANDS` |
| Recycle sooner / more aggressively | `RECYCLE_MIN_AGE_DAYS`, `RECYCLE_MIN_REWARD` |
| Your niche beats the benchmarks | Raise `TARGETS` — otherwise everything scores 1.0 and the model stops discriminating |

See [STRATEGY.md](STRATEGY.md) for how the learner works.
