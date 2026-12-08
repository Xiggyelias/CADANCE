# Scene photographs and clips

Every cut in a Reel is one of these. Eight go into each film.

## The rule

**No licence recorded, no use** — the same rule the music library runs under.
`scene_library.load_library()` skips any manifest entry without a `licence`,
and skips any entry whose file is missing. It does not repair either case,
because a manifest that quietly invents a licence is not a record.

## The 27 that came before this

The files listed in `anim_worlds._TOPIC_POOL` predate the manifest and have
**no provenance at all**. Nobody can say whether they are licensed stock or
generated images. They still work — deleting them would empty every pool — but
they are deliberately left out of `scenes.json`, so the difference between what
is known and what is assumed stays visible.

This matters beyond licensing: `pipeline.py` declares `is_ai_generated=True` on
every Reel, which is what puts the "AI content" badge on the post. If those 27
are licensed photographs rather than generated images, that declaration is
costing reach for nothing. If they are generated, it is correct and must stay.
Settle it and the flag can become a real decision instead of an assumption.

## Growing the pool: import a folder

**This is the way in.** No key, and it works today.

```
python run.py import-scenes --topic nutrition --from ./downloads --source unsplash
```

Download photographs from the website, drop them in a folder, point this at it.
`--source` may be `unsplash`, `pexels` or `pixabay` and fills the licence in;
anything else needs `--licence` spelled out. Files are copied, never moved. The
content hash is the identity, so re-running over the same folder adds nothing.
Landscape photographs are counted and reported, not refused.

### Why not the APIs

| | website download | API |
|---|---|---|
| Pexels | fine | **no new keys issued** since late 2026 |
| Pixabay | fine | request form asks you to confirm no automated requests |
| Unsplash | fine | must hotlink their URLs and credit on display |
| Coverr | fine | works - see below |

All four licences permit commercial use with **no attribution** when you
download the file yourself. It is the *API terms* that differ, and three of
them are a poor fit: Cadence is automated by definition, and a rendered MP4
cannot hotlink an image or carry a link back - its pixels are baked in at
capture and there is nowhere for a link to live.

So the licence was never the obstacle. The key was.

## Coverr clips

```
python run.py fetch-scenes --topic nutrition --count 4 --coverr
```

Needs `COVERR_API_KEY` in `.env`. Coverr is the one API whose terms this can
keep: its licence says *"the Coverr API is built for exactly this"*, it asks
for no hotlinking, and it returns `is_ai_generated` per clip.

Four things the fetcher does because the terms require it:

- **Skips premium clips.** They need a paid plan; the watermarked preview is
  not licensed for any use.
- **Pings `/stats/downloads`** on every file actually taken. A stated
  condition of access.
- **Carries the credit into the caption.** On the free Demo plan each clip
  owes a credit to Coverr and the creator. `pipeline._with_scene_credits`
  appends it at render time, beside the existing CC-BY music credit, for the
  clips that Reel actually uses. Coverr Pro removes the requirement; so does
  downloading from the website.

  The credit is keyed on the *creator*, not the file, so two clips by one
  person are one line. Coverr also asks for a link to the creator's profile:
  the API returns no profile URL and the pattern is not discoverable from
  their site, so the line names the creator and links `coverr.co`, which can
  be verified. **Worth confirming with them that this is enough.** A
  fabricated profile link in a published caption would be worse than a
  missing one.
- **Drops the contributor's email.** The API returns it in full. It has no
  business in a file that is committed to git and baked into a Docker image.

Two measured facts worth knowing before you rely on it:

- **Short queries only.** `breakfast` returns 47 clips; `healthy breakfast
  bowl overhead` returns zero. `COVERR_QUERIES` holds terms shaped for it.
- **Almost nothing is vertical.** Across the seven topics' queries the
  library holds a few hundred clips and about five are portrait. The renderer
  centre-crops through `object-fit: cover`, so a landscape clip still fills
  the stage - it arrives at 1080p and loses its sides. That is the trade.

Demo is 50 requests an hour. A run that hits the limit says so rather than
reporting an empty library.

## Growing the pool: the fetcher

```
python run.py fetch-scenes                    # every topic, 12 each
python run.py fetch-scenes --topic nutrition --count 30
```

Kept because it works the moment a key exists again. Needs one from
[pexels.com/api](https://www.pexels.com/api/) in `.env`:

```
PEXELS_API_KEY=...
```

Portrait orientation only — the stage is 1080x1920 and a landscape crop throws
most of the frame away. Already-held source ids are skipped, so running it
again grows the pool rather than re-downloading it.

**How many are enough?** Eight cuts a Reel. Under about 24 images in a topic,
a regular viewer will start recognising photographs between posts. The seeded
shuffle varies the *order* every time; only volume varies the *content*.

## Moving pictures (off by default)

A cut can be a short clip instead of a still. It is opt-in:

```
PEXELS_API_KEY=...
CADENCE_SCENE_VIDEO=true
```

```
python run.py fetch-scenes --video                       # every topic, 4 each
python run.py fetch-scenes --topic fitness --count 8 --video
```

Clips land in this same folder and this same manifest, marked `"kind": "video"`,
under the same licence rule. They are kept to portrait, under 20 seconds and at
least 1000px tall; anything longer or smaller is skipped at fetch time.

**Why it is off.** The renderer sets `currentTime` on each clip itself, one
frame at a time, and never calls `play()` — the frames have to match the
timeline exactly or the film tears. A clip that has not finished buffering
renders as a black frame rather than an error, which is worse than a still.
Switch it on, render one Reel, and *watch it* before trusting it to autopilot.

**Weight.** A still is ~300KB; a clip is several megabytes, and they are
committed to the repository like everything else here. Four per topic is the
default for that reason. Clips are served over the `/m/` route rather than
inlined, because eight base64 clips in one HTML document is tens of megabytes.

## Where to run it, and why it matters

This folder lives **inside the repository**, which is what the Docker image is
built from. So a container rebuild restores whatever git holds and discards
anything fetched into the running container.

Run the fetcher **locally**, then commit the images and `scenes.json` together:

```
python run.py fetch-scenes --topic nutrition --count 30
git add cadence/assets/scenes
git commit -m "Add 30 licensed nutrition photographs"
```

Fetching on the server works until the next deploy, and then silently does not.
If the repository ever gets too heavy for comfort, the fix is a mounted volume
for this folder and a fetch step on deploy — not committing less.

## scenes.json

```json
{
  "images": [
    {
      "file": "nutrition_pexels_1640777.jpg",
      "topic": "nutrition",
      "licence": "Pexels Licence",
      "source": "pexels",
      "source_id": "1640777",
      "source_url": "https://www.pexels.com/photo/...",
      "photographer": "Example Name",
      "query": "healthy breakfast bowl overhead",
      "fetched_at": 1764800000
    }
  ]
}
```

| field | required | why |
|---|---|---|
| `file` | yes | filename in this folder |
| `topic` | yes | which pool it joins |
| `licence` | **yes** | no licence, no use |
| `kind` | no | `image` (default) or `video` |
| `source`, `source_id` | for fetched | dedupes repeat runs |
| `source_url`, `photographer` | no | credit costs nothing and belongs on record |

Clips live in the same `"images"` list, with `"kind": "video"`. Hand-added
files are fine either way. Write the entry yourself, licence included.
