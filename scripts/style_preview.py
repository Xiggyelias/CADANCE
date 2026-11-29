#!/usr/bin/env python3
"""Render every palette and layout as comparison sheets.

    python scripts/style_preview.py [--out DIR]

Builds two contact sheets from the same real content, so the only thing
changing between tiles is the thing being compared:

    palettes.jpg  — every palette, across the four slide types
    layouts.jpg   — every layout, in your current palette

Pick what you like, then set it in the dashboard (Settings → Look) or with:

    python run.py style --palette ink --layout centered
"""
from __future__ import annotations

import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

from PIL import Image, ImageDraw  # noqa: E402

from cadence.content import render_image as ri  # noqa: E402
from cadence.content.brand import PALETTES, Brand, load_font  # noqa: E402

LAYOUTS = ("editorial", "centered", "framed")

# One real example per slide type, short enough to read at thumbnail size.
SAMPLE = {
    "cover": {
        "text": "The nighttime skincare mistake almost everyone makes",
        "kicker": "skincare",
        "support": "One habit undoes the rest of your routine.",
    },
    "body": {
        "text": "Apply moisturiser to damp skin, not dry.",
        "support": "A humectant needs water to hold onto.",
        "index": 2,
    },
    "quote": {"text": "If it stings, that is not it working."},
    "cta": {"text": "Want the full routine?", "keyword": "RESET"},
}

THUMB_W = 250
GAP = 16
LABEL_W = 108
HEADER_H = 72      # room for the sheet title above the column labels


def render_set(brand: Brand, topic: str = "skincare") -> list[Image.Image]:
    """One image per slide type, at full size."""
    return [
        ri.render_cover(SAMPLE["cover"]["text"], brand, topic,
                        kicker=SAMPLE["cover"]["kicker"],
                        subtitle=SAMPLE["cover"]["support"], page=(1, 5)),
        ri.render_body(SAMPLE["body"]["text"], brand, topic,
                       index=SAMPLE["body"]["index"],
                       support=SAMPLE["body"]["support"], page=(2, 5)),
        ri.render_quote(SAMPLE["quote"]["text"], brand, topic, page=(3, 5)),
        ri.render_cta(brand, topic, headline=SAMPLE["cta"]["text"],
                      keyword=SAMPLE["cta"]["keyword"], page=(5, 5)),
    ]


def contact_sheet(rows: list[tuple[str, list[Image.Image]]], title: str,
                  column_titles: list[str]) -> Image.Image:
    thumb_h = int(THUMB_W * 1350 / 1080)
    cols = max(len(imgs) for _, imgs in rows)
    width = LABEL_W + cols * THUMB_W + (cols + 1) * GAP
    height = HEADER_H + len(rows) * (thumb_h + GAP) + GAP + 24

    sheet = Image.new("RGB", (width, height), (10, 11, 13))
    draw = ImageDraw.Draw(sheet)

    draw.text((GAP, 14), title, font=load_font(20, "bold"), fill=(231, 233, 236))
    cfont = load_font(14, "semibold")
    for c, name in enumerate(column_titles[:cols]):
        x = LABEL_W + GAP + c * (THUMB_W + GAP)
        draw.text((x, HEADER_H - 20), name.upper(), font=cfont, fill=(123, 130, 140))

    lfont = load_font(17, "bold")
    sfont = load_font(12, "regular")
    for r, (label, imgs) in enumerate(rows):
        y = HEADER_H + r * (thumb_h + GAP)
        draw.text((GAP, y + thumb_h // 2 - 16), label, font=lfont,
                  fill=(231, 233, 236))
        pal = PALETTES.get(label)
        if pal:
            draw.rectangle((GAP, y + thumb_h // 2 + 8, GAP + 46,
                            y + thumb_h // 2 + 20), fill=pal.accent)
            draw.text((GAP + 54, y + thumb_h // 2 + 7), "accent", font=sfont,
                      fill=(123, 130, 140))
        for c, im in enumerate(imgs):
            x = LABEL_W + GAP + c * (THUMB_W + GAP)
            thumb = im.resize((THUMB_W, thumb_h), Image.LANCZOS)
            sheet.paste(thumb, (x, y))
            thumb.close()
            im.close()

    draw.text((GAP, height - 20),
              "Same content throughout — only the style changes.",
              font=sfont, fill=(91, 97, 108))
    return sheet


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "previews"))
    ap.add_argument("--handle", default="balancebodyblueprint")
    args = ap.parse_args()

    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cols = ["cover", "body slide", "quote", "call to action"]

    print("Rendering palettes…")
    rows = []
    for name in PALETTES:
        brand = Brand(name="Balance Body Blueprint", handle=args.handle,
                      palette=name, layout="editorial")
        rows.append((name, render_set(brand)))
        print(f"  {name}")
    sheet = contact_sheet(rows, "PALETTES  ·  editorial layout", cols)
    p1 = out / "palettes.jpg"
    sheet.save(p1, "JPEG", quality=88, optimize=True)
    sheet.close()

    print("Rendering layouts…")
    rows = []
    for layout in LAYOUTS:
        brand = Brand(name="Balance Body Blueprint", handle=args.handle,
                      palette="sage", layout=layout)
        rows.append((layout, render_set(brand)))
        print(f"  {layout}")
    sheet = contact_sheet(rows, "LAYOUTS  ·  sage palette", cols)
    p2 = out / "layouts.jpg"
    sheet.save(p2, "JPEG", quality=88, optimize=True)
    sheet.close()

    print(f"\n  {p1}\n  {p2}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
