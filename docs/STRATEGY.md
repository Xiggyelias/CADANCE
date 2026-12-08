# Growth strategy: Instagram and Facebook, one film

For `@healt_h1000` / the "Health tips 1000" Page. Written 2026-12-04.

The target is **1,000 views a Reel**, which this account has hit before. That
history matters more than any tactic below: an account that has done it is not
being asked to do something new, it is being asked to do it again.

---

## 0. Do this before anything else

**If distribution is restricted, nothing in this document works.** A weak hook
loses people *after* Instagram shows the Reel. The four Reels sitting at zero
views were never shown at all, and no rewrite recovers a view that was never
offered.

```
python run.py reach-audit
```

It compares early against recent median reach and checks the non-follower
share — recommendations (Reels tab, Explore) are what carry a 38-follower
account past its own followers. Read the verdict before investing in creative.

A fall from ~1,000 to ~0 is the restriction signature, not a creative slide.
If that is what comes back, the work is account health — check **Settings →
Account → Account Status** in the app — and the rest of this waits.

---

## 1. What the two platforms actually rank on

Instagram has publicly named three signals: **watch time, sends per reach,
likes per reach**. Everything else is downstream of those.

Facebook's Reels surface is not the same product and should not be assumed to
behave the same way. Reported differences worth planning around:

| | Instagram | Facebook |
|---|---|---|
| Carries a small account | Reels tab / Explore recommendations | Reels surface, but crossposts don't always land in it |
| Caption style | short, hashtag-bearing | 2–3 sentences of context that invite a comment |
| Audience | discovery-led | older, more comment-driven |
| Kills reach | unoriginal/reposted content | other platforms' watermarks and logos |

Treat per-platform numbers as unverified vendor claims; the structural points
(different surfaces, different caption register) are consistent across sources.

**The practical consequence:** the same Reel genuinely performs differently on
each platform. A Reel that flops on Instagram can take off on Facebook. Judge
them separately or you will kill good creative on one platform's evidence.

---

## 2. The crossposting decision, and its cost

Facebook currently receives each Reel through **Meta's own IG→FB mirror**. It
is free, simultaneous, and needs no code. Cadence does not post to Facebook and
has never asked for `pages_manage_posts`.

What the mirror costs you:

- **One caption for two audiences.** Facebook gets Instagram's hashtag-led
  caption, which is the wrong register for a comment-driven feed.
- **No separate measurement.** Cadence's `metrics` table records Instagram
  insights only. Facebook performance is invisible to the learner, so the bandit
  is optimising for one platform while publishing to two.
- **It may not land in Reels.** A natively crossposted Reel does not always
  reach Facebook's dedicated Reels surface.

That trade is correct while Facebook is 4 followers. It stops being correct the
moment Facebook reach becomes worth measuring — at which point the native path
(reconnect with `pages_manage_posts`, publish and measure per platform) earns
its complexity.

**Before leaning on Facebook:** that Page's bio still reads "ultimate movie
channel for film lovers everywhere!". Every mirrored Reel sends people there.

---

## 3. What the learner now optimises for

`strategy.WEIGHTS` was rebuilt to match the signals above:

| signal | weight | why |
|---|---|---|
| `send_rate` | 0.24 | the strongest non-follower signal; a send is a recommendation |
| `retention` | 0.22 | named by Instagram; was a 15% afterthought, now second |
| `save_rate` | 0.14 | intent to return |
| `follow_rate` | 0.14 | the account's actual goal |
| `replay_rate` | 0.10 | a loop watched twice is watch time twice |
| `like_rate` | 0.08 | named, but the cheapest signal to give |
| `revenue_per_1k` | 0.08 | renormalised away entirely until a sale exists |

Two guards worth knowing:

- **A missing number is not a zero.** Watch time is withheld on some formats;
  scoring that as zero would mark every carousel unwatched. The weight is
  dropped and the rest renormalised.
- **A blackout is not a creative failure.** When every mature post on the
  account is at zero reach, `learn()` folds nothing in and says so. Recording
  0.0 would teach the bandit that every hook style, format and topic failed,
  when nothing was shown to anyone.

---

## 4. The creative rules that follow from the ranking

Derived from the signals, not from taste:

1. **Earn the first second.** No logo, no greeting, no "today I want to talk
   about". The hook card now holds the post's own opening line on frame 0, with
   captions dark underneath it, and the voice waits 0.6s so the hook lands
   before words compete with it.
2. **Short enough to finish.** A 15s Reel watched through beats a 60s Reel
   abandoned at 20s — the first wins on retention *and* replay. Keep to the
   12–16s band unless the story genuinely needs more.
3. **Build for the loop.** The closing frame should make the opening frame make
   sense. A loop a viewer doesn't notice is free watch time.
4. **One idea per Reel.** Scene changes that don't serve the idea cost
   retention.
5. **Ask for the send, not the like.** Sends carry the most weight and the most
   reach. "Send this to the person who…" outperforms "double tap".
6. **Captions always.** Muted viewing is the default.
7. **Never carry another platform's watermark.** Facebook reportedly suppresses
   it, and there is no upside.

---

## 5. The road to 1,000 views

In order. Do not skip ahead.

1. **Clear the restriction** (§0). Everything else is blocked on this.
2. **Hold the first second.** Already shipped: hook card, lead-in beat, caption
   gate.
3. **Give the bandit room to learn.** It needs ≥30 reach a post to score at all.
   Below that it stays at its priors and explores blind. Reach fixes the brain;
   the brain does not fix reach.
4. **Stop shipping the same film.** Eight photographs per Reel from a pool of
   eight meant one film with a moving entry point. The shuffle fixes the
   *ordering*; only a bigger pool fixes the *content*. See §6.
5. **Then iterate on hooks.** Once reach is real and retention is measured,
   the arms separate on their own and the planner starts compounding.

---

## 6. Known gaps

**The asset pool is still too small, but it can now grow.**
`run.py import-scenes --from <folder> --source unsplash` takes photographs you
downloaded yourself into `cadence/assets/scenes/`, recording the licence and a
content hash in `scenes.json`. That is the live route: Pexels has paused new
API key issuance, and the Pixabay and Unsplash API terms do not fit an
automated renderer, though all three licences permit the images themselves.
`run.py fetch-scenes` still works the moment a Pexels key exists again. `scene_library.load_library` refuses any entry with no
licence, the rule the music library has always had. Needs a free
`PEXELS_API_KEY`; fetch locally and commit, because the folder is inside the
Docker image.

Until a topic holds roughly 24 images, eight cuts a Reel will still repeat.
The built-in 27 stay outside the manifest on purpose: nobody knows where they
came from, and that is exactly the question `is_ai_generated` turns on.

**Stock video works, but nobody has watched it yet.** A cut can now be a short
clip instead of a still: `fetch-scenes --video` fills the pool and
`CADENCE_SCENE_VIDEO=true` turns it on. The sidecar's own media sync is
disabled for Cadence compositions, so the renderer seeks each clip itself,
setting `currentTime` per frame and never calling `play()`. That seeking is
verified frame-accurate against a clip whose colour encodes its own timestamp,
but **no finished Reel has been rendered through the real sidecar with it on**.
A clip that has not buffered renders black rather than failing loudly, which is
worse than a still. Render one and watch it before letting autopilot have it.

**Facebook is unmeasured.** See §2.

**`is_ai_generated` is declared unconditionally** on every Reel
(`pipeline.py`), which is what produces the "AI content" badge. The comment
justifying it conflates programmatic rendering with generative AI. If the scene
photographs are AI-generated the label is correct and must stay; if they are
licensed stock, it is an unnecessary distribution cost. Nobody has recorded
where those 27 images came from.

This is now answerable for anything fetched from Coverr, which returns
`is_ai_generated` per clip and has it recorded in `scenes.json`. A Reel built
only from assets known not to be AI-generated could declare the flag honestly
instead of defensively. The 27 built-ins remain the blocker: until somebody
settles where they came from, every Reel that uses one has to assume the worst.
