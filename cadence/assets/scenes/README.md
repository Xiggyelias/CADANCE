# Scene photographs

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

## Growing the pool

```
python run.py fetch-scenes                    # every topic, 12 each
python run.py fetch-scenes --topic nutrition --count 30
```

Needs a free key from [pexels.com/api](https://www.pexels.com/api/) in `.env`:

```
PEXELS_API_KEY=...
```

Portrait orientation only — the stage is 1080x1920 and a landscape crop throws
most of the frame away. Already-held source ids are skipped, so running it
again grows the pool rather than re-downloading it.

**How many are enough?** Eight cuts a Reel. Under about 24 images in a topic,
a regular viewer will start recognising photographs between posts. The seeded
shuffle varies the *order* every time; only volume varies the *content*.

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
| `source`, `source_id` | for fetched | dedupes repeat runs |
| `source_url`, `photographer` | no | credit costs nothing and belongs on record |

Hand-added images are fine. Write the entry yourself, licence included.
