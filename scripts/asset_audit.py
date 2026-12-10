#!/usr/bin/env python
"""Register every cached visual in the asset ledger and report duplication.

Run it after adding a provider key, or any time you want to know how much
genuinely distinct footage the Reel pipeline has to draw on:

    python scripts/asset_audit.py            # register + report
    python scripts/asset_audit.py --report   # report only

"Distinct" is measured perceptually, not by filename: two clips fetched from
different providers that show the same stock scene count once.
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from cadence.content import asset_ledger, video_library  # noqa: E402
from cadence.db import init_db, q  # noqa: E402


def register_all() -> int:
    lib = video_library.load_library()
    done = 0
    for row in lib:
        fname = str(row.get("file") or "")
        if not fname:
            continue
        path = video_library.resolve_clip_path(fname)
        asset_ledger.register(
            fname, kind="clip",
            provider=str(row.get("source") or ""),
            topic=str(row.get("topic") or "general"),
            query=str(row.get("query") or ""),
            path=str(path) if path else None,
        )
        done += 1
    return done


def report() -> None:
    lib = video_library.load_library()
    by_topic: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for row in lib:
        by_topic[str(row.get("topic") or "?")] = by_topic.get(str(row.get("topic") or "?"), 0) + 1
        by_source[str(row.get("source") or "?")] = by_source.get(str(row.get("source") or "?"), 0) + 1

    print(f"cached clips: {len(lib)}")
    print("  by provider:", ", ".join(f"{k}={v}" for k, v in sorted(by_source.items())))
    print("  by topic   :", ", ".join(f"{k}={v}" for k, v in sorted(by_topic.items())))

    hashed = asset_ledger.known_hashes("clip")
    print(f"\nperceptually hashed: {len(hashed)} / {len(lib)}")

    # Visually distinct groups.
    groups: list[list[str]] = []
    for key, ph in hashed:
        for g in groups:
            if asset_ledger.hamming(ph, dict(hashed)[g[0]]) <= asset_ledger.PHASH_NEAR_DISTANCE:
                g.append(key)
                break
        else:
            groups.append([key])
    dupes = [g for g in groups if len(g) > 1]
    print(f"visually distinct clips: {len(groups)}")
    if dupes:
        print(f"near-duplicate groups: {len(dupes)}")
        for g in dupes:
            print("   ", " == ".join(g))
    else:
        print("near-duplicate groups: none")

    st = asset_ledger.stats()
    clip = st.get("clip") or {}
    print(f"\nledger: {clip.get('assets', 0)} assets, {clip.get('placements', 0)} placements, "
          f"{clip.get('unused', 0)} never used, max reuse {clip.get('max_reuse', 0)}, "
          f"avg reuse {clip.get('avg_reuse', 0)}")

    rows = q("""SELECT asset_key, use_count, topic FROM asset_usage
                 WHERE kind='clip' ORDER BY use_count DESC, asset_key LIMIT 8""")
    if rows and int(rows[0]["use_count"] or 0) > 0:
        print("\nmost-aired footage:")
        for r in rows:
            print(f"   {int(r['use_count']):3}x  {r['topic']:12} {r['asset_key']}")

    # The arithmetic the operator actually needs.
    print("\npool health per topic (4 scenes per Reel):")
    for topic in sorted(by_topic):
        n = len(video_library.topic_clips(topic))
        verdict = "starved" if n < 8 else ("thin" if n < 16 else "ok")
        print(f"   {topic:12} {n:3} clips -> {verdict}")


def warm(target: int = 12) -> None:
    """Grow every topic pool up to *target* clips using all configured providers.

    A Reel spends four scenes, so a pool under roughly eight clips repeats
    visibly however good the selection logic is. Warming ahead of time means a
    render never has to choose between waiting on an API and reusing footage.
    """
    from cadence.config import settings

    key = str(settings().coverr_api_key or "").strip()
    topics = sorted(set(list(video_library.TOPIC_VIDEO_QUERIES.keys())
                        + list(video_library.pool_sizes().keys())))
    for topic in topics:
        have = len(video_library.topic_clips(topic))
        if have >= target:
            print(f"  {topic:12} {have:3} clips -> already warm")
            continue
        need = target - have
        try:
            pool = video_library._grow_pool(topic, need=need, coverr_key=key)
        except Exception as exc:
            print(f"  {topic:12} {have:3} clips -> fetch failed: {exc}")
            continue
        gained = len(pool) - have
        print(f"  {topic:12} {have:3} -> {len(pool):3} clips (+{gained})")
    register_all()


if __name__ == "__main__":
    init_db()
    if "--warm" in sys.argv:
        idx = sys.argv.index("--warm")
        tgt = int(sys.argv[idx + 1]) if len(sys.argv) > idx + 1 and sys.argv[idx + 1].isdigit() else 12
        print(f"warming every topic pool to {tgt} clips\n")
        warm(tgt)
        print()
    elif "--report" not in sys.argv:
        n = register_all()
        print(f"registered {n} clip(s) in the ledger\n")
    report()
