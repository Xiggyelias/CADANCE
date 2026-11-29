# Local music library

This folder is the fallback when Instagram's Audio API isn't available — if
your app is on the Instagram Login auth path, if you're using the private
adapter, or if the catalogue has nothing that fits.

Drop audio files here and describe them in `library.json`. **Cadence refuses to
use any track with no `licence` recorded.** If you can't say why you're allowed
to use it, it doesn't get published under your name.

## library.json

```json
{
  "tracks": [
    {
      "file": "soft-morning.mp3",
      "title": "Soft Morning",
      "artist": "Example Artist",
      "licence": "CC0",
      "source": "https://pixabay.com/music/...",
      "attribution": "",
      "topics": ["skincare", "wellbeing", "energy"],
      "volume": 70
    },
    {
      "file": "steady-steps.mp3",
      "title": "Steady Steps",
      "artist": "Another Artist",
      "licence": "CC BY 4.0",
      "source": "https://freemusicarchive.org/...",
      "attribution": "Music: Steady Steps by Another Artist (CC BY 4.0)",
      "topics": ["fitness", "weight_loss"],
      "volume": 65
    }
  ]
}
```

| Field | Required | Notes |
|---|---|---|
| `file` | yes | Filename in this folder. |
| `licence` | **yes** | `CC0`, `CC BY 4.0`, `Uppbeat Pro`, `Epidemic Sound`, etc. No licence, no use. |
| `attribution` | if the licence demands it | Appended to the caption automatically. CC BY requires this. |
| `topics` | no | Matched to post topic. Omit and it's eligible for everything. |
| `volume` | no | 1–100, default 70. |
| `source` | no | Where you got it — for your own records. |

## Where to get tracks you can actually use

| Source | Cost | Licence | Notes |
|---|---|---|---|
| [Pixabay Music](https://pixabay.com/music/) | free | Pixabay Content Licence | No attribution required. Easiest legitimate start. |
| [Free Music Archive](https://freemusicarchive.org/) | free | mixed CC | **Check each track.** Many are CC BY (attribution required) or NC (no commercial use — that rules out a feed selling guides). |
| [Uppbeat](https://uppbeat.io/) | free tier + paid | own licence | Free tier requires credit; paid removes it. Built for social. |
| [Epidemic Sound](https://www.epidemicsound.com/) | paid | subscription | Large catalogue, cleared for social. |
| [Artlist](https://artlist.io/) | paid | subscription | Similar. |

**Watch the NC trap.** A Creative Commons *NonCommercial* track cannot be used
on a feed that sells anything. Your blog sells guides, so NC is off the table —
`CC0` or `CC BY` only, or a commercial subscription.

## What to actually pick for this blog

Text-led wellness Reels have a narrow brief:

- **Instrumental.** Lyrics and on-screen text fight for the same attention.
  This is the single biggest mistake people make.
- **Low drama.** No drops, no builds. The viewer should finish reading, not
  wait for the beat.
- **60–90 BPM** for skincare, energy and wellbeing; **100–120 BPM** for fitness
  and weight loss.
- **At least as long as the Reel**, or Instagram loops it audibly.

## A note on what this is *not*

This library can't give you a **trending** sound. Trending audio only works via
Instagram's Audio API (`use_trending_audio` on the account, requires Facebook
Login), because the track is attached by id and mixed by Instagram.

Embedding a commercial track in the uploaded file — what most "auto-post with
trending audio" tools do — gets the audio muted, the post pulled, and
eventually the account struck. Cadence will not do it.
