# Music on Reels

## The short answer

**Turn on "Attach Instagram audio to Reels"** (Settings → Audio & reach) and let
Cadence pick. It searches Meta's catalogue, prefers trending tracks, rotates so
your feed doesn't sound like one song, and learns which audio actually performs
for your account.

If that's unavailable for your setup, drop royalty-free files into
`cadence/assets/music/` and Cadence mixes them in instead.

## Why this was harder than it looks

Until mid-2026 the honest answer was *you can't*. The Graph API had no way to
attach Instagram's licensed audio, and the only workaround was embedding a
commercial track in the uploaded file — which is copyright infringement. That is
what most "auto-post with trending audio" tools still do, and it gets the audio
muted, the post pulled, and eventually a strike on the account.

**Meta shipped the Instagram Audio API on 1 June 2026.** You can now search the
catalogue and attach a track by id at publish time. Instagram mixes it
server-side, so nothing licensed ever touches the file you upload. That makes
trending audio both possible and legitimate for the first time.

Most guides you'll find online still say it's impossible. They're out of date.

## The three sources, in order

### 1. Instagram Audio API — preferred

```
GET /ig_audio?audio_type=music&user_id=<ig-user-id>
POST /<ig-user-id>/media
     media_type=REELS
     audio_configuration={"audio_id":"...","audio_volume":100,"video_volume":0}
```

**Requirements** — and this is the catch:

| Needs | Detail |
|---|---|
| Auth path | **Facebook Login** or Unified Login. **Not** Instagram Login. |
| Permissions | `instagram_basic`, `instagram_content_publish` |
| Account | Business or Creator, linked to a Facebook Page |

If you set up your Meta app following [SETUP_GRAPH_API.md](SETUP_GRAPH_API.md),
you're on Facebook Login and this works. Settings shows a warning if not.

**Limits worth knowing:**

- Meta returns only audio *"authorized for third party use"*. The selection is
  narrower than the in-app picker — a sound you saw trending in the app may
  simply not be there. That's a licensing boundary, not a bug.
- A Reel with attached audio **can't be previewed** via the API.
- `media_url` is omitted from API responses for media with licensed audio, even
  your own. Cadence doesn't rely on that field, so nothing breaks.

### 2. Local royalty-free library — fallback

Works everywhere. You supply files and licences; ffmpeg mixes them in with
loudness normalisation to −14 LUFS (Instagram's playback target) so a quiet
track and a loud one land at the same perceived level.

See [`cadence/assets/music/README.md`](../cadence/assets/music/README.md) for the
manifest format and where to get tracks you can legally use.

**Cadence refuses any track with no `licence` field.** If you can't say why
you're allowed to use it, it doesn't go out under your name.

> **The NC trap.** A Creative Commons *NonCommercial* track can't be used on a
> feed that sells anything. Your blog sells guides, so NC is off the table —
> `CC0`, `CC BY`, or a commercial subscription only.

### 3. Silence — honest fallback

A silent Reel still publishes. You give up the audio signal, that's all.

## How "viral" is decided

Trending audio is the most time-sensitive thing on Instagram. A sound at the
top of the charts today is ordinary in a week and embarrassing in three. So
every cached track carries a **freshness** score that decays from when it was
last actually seen on a trending pull:

| Last seen trending | Freshness |
|---|---|
| now | 1.00 |
| 1 day ago | 0.76 |
| 2.5 days ago | 0.50 |
| 5 days ago | 0.25 |
| 10 days ago | 0.00 — no longer counted as trending |

A track picked up by catalogue search rather than a trending pull scores **0**
on this term permanently. It is perfectly good background music; it is not a
viral sound, and the scoring doesn't pretend otherwise.

Each Reel's track is then chosen by:

```
score = 0.50 × (freshness × chart position)     ← is it viral right now
      + 0.32 × Thompson draw from its own history ← does it work for us
      + 0.18 × novelty                            ← have we overused it
```

Virality leads because the audio page is its own discovery surface — people
browse by sound, which is most of the reason to attach one at all. The
performance term is a Thompson draw rather than a plain average so exploration
stays proportional to uncertainty, instead of the first track that does okay
winning permanently.

> **The bug this replaced.** An earlier version merged each refresh with
> `MIN(rank)`, which locked in the best rank a track ever held. A sound that
> was #1 three weeks ago stayed "#1" forever and kept getting picked. It now
> loses to a fresh #5 essentially always — there's a regression test for it.

### Both catalogues

Cadence pulls two trending lists, not one:

- **`music`** — Meta's licensed catalogue.
- **`original_sound`** — audio lifted from other creators' Reels. This is where
  a great deal of Instagram virality actually starts, and it is often where a
  niche sound takes off before the music catalogue catches up.

Original sounds are typically short (8–20s), which leads to the next part.

### Pacing the Reel to the sound

When a short trending sound is chosen, Cadence **shortens the deck to fit it**
rather than letting Instagram loop the audio underneath a longer Reel. That
loop seam is audible and is a large part of what makes an automated account
sound cheap.

Frame timings are scaled down, floored at 1.6 seconds — below which text
genuinely cannot be read — so a very short sound simply won't fit a long deck
and Cadence keeps the natural pacing instead. A 13-second sound produces a
~12.7-second Reel.

This is also just good practice: 7–15 second Reels have the highest completion
rates, and completion feeds watch time.

## Which track to actually use

For text-led educational Reels the brief is narrow:

**Instrumental, or near enough.** This is the single biggest mistake people
make. Lyrics and on-screen text compete for the same language-processing
attention — a viewer reading your hook cannot also parse a chorus. Your content
is read, not watched.

**Low drama.** No drops, no builds. The viewer should finish the sentence, not
wait for the beat.

**Tempo by topic:**

| Topic | BPM | Feel |
|---|---|---|
| Skincare, energy, wellbeing | 60–90 | calm, spacious |
| Nutrition | 80–100 | warm, unhurried |
| Fitness, weight loss | 100–120 | forward motion, still not aggressive |

**Trending beats perfect.** A merely-fine trending sound usually
out-distributes an ideal obscure one, because the audio page is its own
discovery surface — people browse by sound. Cadence weights trending rank
accordingly.

**Rotate.** The same track on twenty posts makes a feed feel templated. Cadence
enforces a 10-day cooldown per track.

**Long enough.** A track shorter than the Reel gets looped by Instagram, and the
seam is audible. Cadence filters those out.

## The mix

| Situation | `audio_volume` | `video_volume` |
|---|---|---|
| Text-only Reel (the default here) | 100 | 0 |
| Reel with a voiceover baked in | ~22 | 100 |

The 22% figure is the usual broadcast convention for bed music under speech —
present enough to carry energy, quiet enough that the words stay intelligible.

## It learns

Each track carries its own posterior, updated from the reward of every post that
used it. Audio is a genuine lever on reach, and the same hook can live or die on
the sound, so it gets its own memory rather than being buried in the content
model. Settings → Audio & reach shows which tracks are earning their place.

## Checking it worked

Settings → Audio & reach shows cached track count and whether your connection
supports the API. The Queue shows a ♪ tag on each Reel naming its track. Or:

```powershell
curl -s http://localhost:8080/api/accounts/1/audio
```
