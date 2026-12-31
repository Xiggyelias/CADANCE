"""PICK ONE: a fully code-generated prediction Reel (prototype).

Five numbered balls are trapped inside rotating rings. The viewer picks one, then
watches to see which escapes first. Everything on screen and in the soundtrack is
computed here: no stock footage, no AI images, no licensed music, no API calls.

    python prototypes/pick_one/make_reel.py --episode 1

An episode number is a deterministic seed range. The script simulates many races,
keeps the closest one of a watchable length, and renders that.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import random
import subprocess
import wave
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
CX, CY = 540, 950
RINGS = [150, 245, 340, 435]
GAPS = [0.80, 0.56, 0.42, 0.34]            # radians
SPINS = [0.9, -0.7, 0.6, -0.5]             # radians / second
BALL_R, STROKE, SPEED = 25, 10, 520.0
SUB = 8                                    # physics steps per frame
HOLD = 1.5                                 # time to pick before the release
OUTRO = 1.9
NAMES = ["RED", "YELLOW", "BLUE", "GREEN", "PINK"]
COLOURS = [(255, 82, 82), (255, 209, 60), (72, 160, 255), (60, 220, 140), (255, 130, 220)]
BG = (13, 14, 22)
RATE = 44100


def gap_centre(ring: int, t: float, phase: list[float]) -> float:
    return phase[ring] + SPINS[ring] * t


def in_gap(ring: int, angle: float, t: float, phase: list[float]) -> bool:
    d = (angle - gap_centre(ring, t, phase) + math.pi) % (2 * math.pi) - math.pi
    clearance = (BALL_R * 0.8) / RINGS[ring]
    return abs(d) < GAPS[ring] / 2 - clearance * 0.55


def simulate(seed: int, limit_s: float = 17.0) -> dict | None:
    """Run one race. Returns None when nobody escapes inside the limit."""
    rng = random.Random(seed)
    phase = [rng.uniform(0, 2 * math.pi) for _ in RINGS]
    n = len(NAMES)
    pos, vel = [], []
    spin0 = rng.uniform(0, 2 * math.pi)
    for i in range(n):
        a = spin0 + i * 2 * math.pi / n
        pos.append([70 * math.cos(a), 70 * math.sin(a)])
        b = rng.uniform(0, 2 * math.pi)
        vel.append([SPEED * math.cos(b), SPEED * math.sin(b)])
    level = [0] * n                        # rings already cleared
    dt = 1.0 / (FPS * SUB)
    frames = [([tuple(p) for p in pos], tuple(level))]
    hits: list[tuple[float, int]] = []
    changes, leader, best = 0, None, 0
    for step in range(int(limit_s * FPS * SUB)):
        t = HOLD + step * dt
        for i in range(n):
            p, v = pos[i], vel[i]
            p[0] += v[0] * dt
            p[1] += v[1] * dt
            r = math.hypot(p[0], p[1]) or 1e-6
            nx, ny = p[0] / r, p[1] / r
            out = v[0] * nx + v[1] * ny
            ang = math.atan2(p[1], p[0])
            k = level[i]
            if r + BALL_R + STROKE / 2 > RINGS[k] and out > 0:
                if in_gap(k, ang, t, phase):
                    if r > RINGS[k]:
                        level[i] = k + 1
                        hits.append((t, 10 + k))
                        if k + 1 > best:
                            best = k + 1
                            changes += int(leader is not None and leader != i)
                            leader = i
                        if k + 1 == len(RINGS):
                            frames.append(([tuple(q) for q in pos], tuple(level)))
                            rest = sorted(level, reverse=True)
                            return dict(seed=seed, phase=phase, frames=frames, hits=hits, winner=i,
                                        length=t - HOLD, changes=changes, chasers=rest[1] + rest[2])
                else:
                    v[0] -= 2 * out * nx
                    v[1] -= 2 * out * ny
                    hits.append((t, k))
            elif k and r - BALL_R - STROKE / 2 < RINGS[k - 1] and out < 0:
                # Cleared rings act as solid from outside, so progress is never lost.
                v[0] -= 2 * out * nx
                v[1] -= 2 * out * ny
                hits.append((t, k - 1))
        for i in range(n):
            for j in range(i + 1, n):
                dx, dy = pos[j][0] - pos[i][0], pos[j][1] - pos[i][1]
                d = math.hypot(dx, dy)
                if 0 < d < 2 * BALL_R and level[i] == level[j]:
                    ux, uy = dx / d, dy / d
                    rel = (vel[i][0] - vel[j][0]) * ux + (vel[i][1] - vel[j][1]) * uy
                    if rel > 0:
                        for body, sign in ((i, -1), (j, 1)):
                            vel[body][0] += sign * rel * ux
                            vel[body][1] += sign * rel * uy
                            s = math.hypot(*vel[body]) or 1.0
                            vel[body][0] *= SPEED / s
                            vel[body][1] *= SPEED / s
        if (step + 1) % SUB == 0:
            frames.append(([tuple(p) for p in pos], tuple(level)))
    return None


def score(race: dict) -> float:
    """Closest finish wins; prefer lead changes and roughly 11 seconds of race."""
    return race["chasers"] * 2 + race["changes"] * 1.5 - abs(race["length"] - 11) * 0.8


def try_seed(seed: int) -> tuple[float, int] | None:
    race = simulate(seed)
    if race is None or not 8 <= race["length"] <= 15:
        return None
    return score(race), seed


def font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("seguibl.ttf", "ariblk.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise SystemExit("No bold font found")


def draw_frame(race: dict, f: int) -> bytes:
    hold_f = int(HOLD * FPS)
    frames = race["frames"]
    idx = min(max(f - hold_f, 0), len(frames) - 1)
    ended = f - hold_f >= len(frames)
    t = f / FPS
    ring_t = HOLD + (len(frames) - 1) / FPS if ended else t
    balls, levels = frames[idx]
    img = Image.new("RGB", (W, H), BG)
    glow = Image.new("RGB", (W // 4, H // 4), (0, 0, 0))
    gd, d = ImageDraw.Draw(glow), ImageDraw.Draw(img)
    lead = max(range(len(balls)), key=lambda i: levels[i])
    lit = COLOURS[race["winner"]] if ended else (COLOURS[lead] if levels[lead] else (120, 130, 170))
    for k, radius in enumerate(RINGS):
        c = gap_centre(k, ring_t, race["phase"])
        a0 = math.degrees(c + GAPS[k] / 2)
        a1 = a0 + 360 - math.degrees(GAPS[k])
        col = lit if any(lv > k for lv in levels) else (92, 100, 138)
        half = STROKE / 2
        d.arc((CX - radius - half, CY - radius - half, CX + radius + half, CY + radius + half), a0, a1, col, STROKE)
        q = radius / 4
        gd.arc((CX / 4 - q, CY / 4 - q, CX / 4 + q, CY / 4 + q), a0, a1, tuple(v // 2 for v in col), 3)
    for i, (x, y) in enumerate(balls):
        for back in range(12, 0, -1):
            if idx - back >= 0 and not ended:
                px, py = frames[idx - back][0][i]
                fade = 1 - back / 13
                rr = BALL_R * (0.35 + 0.5 * fade)
                col = tuple(int(b + (c - b) * fade * 0.45) for c, b in zip(COLOURS[i], BG))
                d.ellipse((CX + px - rr, CY + py - rr, CX + px + rr, CY + py + rr), fill=col)
        gx, gy = (CX + x) / 4, (CY + y) / 4
        gd.ellipse((gx - 9, gy - 9, gx + 9, gy + 9), fill=COLOURS[i])
    big = glow.filter(ImageFilter.GaussianBlur(7)).resize((W, H), Image.BILINEAR)
    img = Image.fromarray(np.clip(np.asarray(img, np.int16) + np.asarray(big, np.int16) * 6 // 10, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    num = font(30)
    for i, (x, y) in enumerate(balls):
        r = BALL_R + (22 * min(1, (f - hold_f - len(frames)) / 8) if ended and i == race["winner"] else 0)
        d.ellipse((CX + x - r, CY + y - r, CX + x + r, CY + y + r), fill=COLOURS[i], outline=(255, 255, 255), width=3)
        d.text((CX + x, CY + y), str(i + 1), font=num, fill=(15, 15, 22), anchor="mm")
    if ended:
        win = race["winner"]
        d.text((CX, 285), f"{NAMES[win]} ESCAPED", font=font(96), fill=COLOURS[win], anchor="mm")
        d.text((CX, 395), "Did you call it?", font=font(58), fill=(255, 255, 255), anchor="mm")
    else:
        d.text((CX, 285), "PICK ONE", font=font(128), fill=(255, 255, 255), anchor="mm")
        d.text((CX, 400), "Which ball escapes first?", font=font(54), fill=(190, 198, 225), anchor="mm")
    label = font(40)
    for i in range(len(NAMES)):
        x = 180 + i * 180
        on = levels[i] == max(levels) and levels[i] > 0
        d.rounded_rectangle((x - 78, 1435, x + 78, 1515), 22, fill=COLOURS[i] if on else (32, 35, 52))
        d.text((x, 1474), f"{i + 1}", font=label, fill=(15, 15, 22) if on else COLOURS[i], anchor="mm")
        for k in range(len(RINGS)):
            cx = x - 48 + k * 32
            d.ellipse((cx - 8, 1532, cx + 8, 1548), fill=COLOURS[i] if levels[i] > k else (44, 48, 70))
    return img.tobytes()


def render_part(job: tuple[int, int, int, str]) -> str:
    seed, start, stop, path = job
    race = simulate(seed)
    assert race is not None
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "2", "-pix_fmt", "yuv420p", path]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        assert proc.stdin is not None
        for f in range(start, stop):
            proc.stdin.write(draw_frame(race, f))
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError(f"ffmpeg failed on {path}")
    return path


def soundtrack(race: dict, seconds: float, path: pathlib.Path) -> None:
    """Every bounce is a note; each ring has its own pitch, so progress is audible."""
    out = np.zeros(int(seconds * RATE) + RATE, np.float64)

    def note(at: float, freq: float, gain: float, decay: float) -> None:
        n = int(min(decay * 6, 1.2) * RATE)
        x = np.arange(n) / RATE
        tone = np.sin(2 * np.pi * freq * x) + 0.35 * np.sin(4 * np.pi * freq * x) + 0.12 * np.sin(8 * np.pi * freq * x)
        s = int(at * RATE)
        chunk = (tone * np.exp(-x / decay) * np.minimum(1, x * 400) * gain)[: max(0, len(out) - s)]
        out[s:s + len(chunk)] += chunk

    scale = [261.63, 329.63, 392.0, 523.25]
    for beat in range(3):
        note(beat * HOLD / 3, 196.0, 0.35, 0.07)
    last = -1.0
    for at, kind in race["hits"]:
        if kind >= 10:
            note(at, scale[kind - 10] * 2, 0.5, 0.2)
        elif at - last > 0.045:
            note(at, scale[kind], 0.22, 0.09)
            last = at
    end = HOLD + race["length"]
    for i, freq in enumerate((523.25, 659.25, 783.99, 1046.5)):
        note(end + i * 0.07, freq, 0.4, 0.3)
    out = np.tanh(out[: int(seconds * RATE)])
    out *= 0.85 / max(np.abs(out).max(), 1e-6)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((out * 32767).astype("<i2").tobytes())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", type=int, default=1)
    ap.add_argument("--tries", type=int, default=160)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="output/pick_one")
    a = ap.parse_args()
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    first = a.episode * 100_000
    with ProcessPoolExecutor(a.workers) as pool:
        found = [r for r in pool.map(try_seed, range(first, first + a.tries), chunksize=8) if r]
        if not found:
            raise SystemExit("No watchable race found; raise --tries")
        seed = max(found)[1]
        race = simulate(seed)
        assert race is not None
        total = int(HOLD * FPS) + len(race["frames"]) + int(OUTRO * FPS)
        cuts = [total * i // a.workers for i in range(a.workers + 1)]
        stem = f"episode_{a.episode:03d}"
        jobs = [(seed, cuts[i], cuts[i + 1], str(out / f"{stem}.part{i}.mp4")) for i in range(a.workers)]
        parts = list(pool.map(render_part, jobs))
    listing, wav, final = out / f"{stem}.txt", out / f"{stem}.wav", out / f"{stem}.mp4"
    listing.write_text("".join(f"file '{pathlib.Path(p).name}'\n" for p in parts), encoding="utf-8")
    soundtrack(race, total / FPS, wav)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(wav),
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(final)], check=True)
    for p in [*parts, listing, wav]:
        pathlib.Path(p).unlink()
    print(json.dumps(dict(file=str(final), seed=seed, winner=NAMES[race["winner"]], race_s=round(race["length"], 2),
                          total_s=round(total / FPS, 2), lead_changes=race["changes"], watchable=f"{len(found)}/{a.tries}")))


if __name__ == "__main__":
    main()
