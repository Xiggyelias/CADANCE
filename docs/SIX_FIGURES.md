# What would have to change to make this a six-figure brand

Written 2026-12-08, from the live database rather than from guesswork.
Every number below is either measured or an assumption that says it is one.

## 1. Where the account actually stands

| | |
|---|---|
| Followers | 416, flat — the last four snapshots run 415, 414, 416, 412 |
| Posts published, ever | **0** |
| Posts waiting | 39 `awaiting_approval`, 14 `planned` |
| Reach / likes / saves recorded | 0 rows in `metrics` |
| Comments captured | 0 |
| DMs sent | 0 |
| Link clicks | 0 |
| Sales attributed | 0 |
| Articles mined | 134 |
| Atoms available | 1,840 |
| Bandit arms | 1,106 |

The content side is not the bottleneck. There are 1,840 atoms and 134
articles — years of raw material. Nothing has ever gone out.

## 2. The four things that are stopping it dead

**A. The account is not connected to Instagram.** In `accounts`, `ig_user_id`
is empty, `token_enc` is empty, `fb_page_id` is empty. Cadence cannot publish
and never could. This is why every counter above is zero. Nothing else on this
page matters until this is done.

**B. Autopilot is off** (`autopilot = 0`) and 39 posts are sitting in
`awaiting_approval`, the oldest from late November. Even connected, nothing
would leave.

**C. The learner has 1,106 arms and zero evidence.** Thompson sampling with no
observations is a random number generator. Every hour spent tuning hooks
before the first real week of data is worth less than that week of data. The
first 50 published posts are the most valuable thing this system can acquire.

**D. The DM funnel points at a laptop.** `CADENCE_PUBLIC_URL` is
`http://localhost:8080`, so all six keyword rules — ACCESS, BLUEPRINT, ENERGY,
METABOLISM, PLAYBOOK, RESET — carried links to a machine no reader can reach.
There is now a guard that refuses to send a dead link rather than send it, so
the funnel will decline instead of embarrassing you; it still needs the real
host set and `python run.py dm-rules --rebuild`.

## 3. The arithmetic nobody wants to do

Six figures means $100,000 a year. The catalogue is six titles between $12.99
and $16.99. Assume Selar keeps roughly a tenth, so about $13.50 net on an
average order.

| Average order | Sales a year | Sales a day |
|---|---|---|
| $15 (today) | ~7,400 | ~20 |
| $97 | ~1,030 | ~3 |
| $297 | ~340 | ~1 |

Now the traffic. A comment-to-DM funnel on a good Reel converts something like
this: of the accounts reached, 0.5–1.5% comment the keyword; of those, 20–40%
click the link in the DM; of those, 2–5% buy a $15 guide. That is roughly
**10,000 reach per sale** — and these are generous assumptions, not measured
ones, because nothing has been measured yet.

Twenty sales a day at $15 therefore needs on the order of **200,000 reach a
day**, which is 70-odd million a year. That is not a content-quality problem
or a hook problem. It is not reachable from 416 followers in a year, by this
system or any other.

One sale a day at $297 needs perhaps 30,000–60,000 reach a day. Still a lot,
but a different order of difficulty — and within reach of an account that
actually posts.

**The conclusion is uncomfortable but clean: at a $15 average order, six
figures is a volume problem that cannot be solved. The lever is the offer, not
the hooks.**

## 4. What to change, in order

1. **Connect the Instagram account.** Everything else is theatre until this is
   done.
2. **Set `CADENCE_PUBLIC_URL` to the real host** and run
   `python run.py dm-rules --rebuild`, so the six keyword rules carry a link a
   reader can open.
3. **Approve the 39 queued posts** — read them, cut the ones you dislike,
   release the rest. This buys the learner its first evidence. Leave autopilot
   off until you have watched a week of output you did not hand-check.
4. **Fix the bundle.** "The complete Balance Body Blueprint library" is priced
   at **$14.99 — below four of the six single titles**, and its URL
   (`selar.com/m/balancebodyblueprint`) is a *storefront*, not a product page.
   So the one thing you would most like to sell cannot be bought, and if it
   could, nobody would rationally buy a single book. Singles at $19, the
   library at $79–$97, is the shape that works.
5. **Build one offer above $97.** A 30-day guided challenge, a cohort, a
   membership — something with a human in it, because that is what justifies
   the price. Without a tier like this the arithmetic in §3 never closes.
6. **Capture email.** There is no email capture anywhere in this codebase.
   Every reader currently lives in an Instagram DM inbox you rent and can lose
   to one policy change. A list is the only audience you own, and it is what
   makes a $297 launch possible to a small following.
7. **Reconcile the cadence.** `posts_per_day` is 2.0 on the account while the
   planner now applies a six-post weekly cadence (~0.86/day). The cadence
   wins; the dashboard number is misleading and should be made to agree.
8. **Then, and only then, optimise content.** The hook gate, the honest style
   labels and the opening-card pacing are all in — they make the first three
   seconds worth watching. They cannot make an unpublished Reel perform.

## 5. What I am not promising

I cannot guarantee 1,000–10,000 views on a Reel, and neither can anyone else.
What the recent work does is remove things that were provably costing reach: an
opening line cut off mid-sentence, a hook gate that banned the strongest
templates and passed flat instructions, posts filed under a creative style
they never delivered, and a funnel mailing people a link to our own laptop.
Those were real and they are fixed. The rest is the offer and the arithmetic
above.
