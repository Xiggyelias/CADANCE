"""Shared drawing, sound and encoding for the Pick One games."""
from __future__ import annotations

import ctypes
import math
import os
import pathlib
import subprocess
import wave
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
S = 2                                      # everything is drawn at 2x, then reduced
HOLD = 1.4                                 # seconds to pick before the start
RATE = 44100
NAMES = ["RED", "YELLOW", "BLUE", "GREEN", "PINK"]
COLOURS = [(255, 74, 74), (255, 212, 58), (64, 146, 255), (56, 222, 140), (255, 128, 222)]
INK, WHITE, MUTED = (15, 15, 22), (255, 255, 255), (190, 198, 225)


@lru_cache(None)
def font(size: int) -> ImageFont.FreeTypeFont:
    for name in ("seguibl.ttf", "ariblk.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise SystemExit("No bold font found")


def mix(a, b, k: float):
    return tuple(int(x + (y - x) * k) for x, y in zip(a, b))


class Canvas:
    def __init__(self, bg):
        self.bg = bg
        self.im = Image.new("RGB", (W * S, H * S), bg)
        self.d = ImageDraw.Draw(self.im)
        self.glow = Image.new("RGB", (W // 4, H // 4))
        self.g = ImageDraw.Draw(self.glow)

    def circle(self, x, y, r, fill=None, outline=None, width=0):
        self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill, outline, int(width * S))

    def line(self, x0, y0, x1, y1, width, fill):
        self.d.line([x0 * S, y0 * S, x1 * S, y1 * S], fill, int(width * S))
        for x, y in ((x0, y0), (x1, y1)):
            self.circle(x, y, width / 2, fill)

    def rect(self, x0, y0, x1, y1, r, fill, outline=None, width=0):
        self.d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], r * S, fill, outline, int(width * S))

    def ring(self, cx, cy, r, a0, a1, width, fill):
        """Arc from a0 to a1 radians with round ends."""
        q = r + width / 2
        self.d.arc([(cx - q) * S, (cy - q) * S, (cx + q) * S, (cy + q) * S], math.degrees(a0), math.degrees(a1), fill,
                   int(width * S))
        for a in (a0, a1):
            self.circle(cx + r * math.cos(a), cy + r * math.sin(a), width / 2, fill)
        q = r / 4
        self.g.arc([cx / 4 - q, cy / 4 - q, cx / 4 + q, cy / 4 + q], math.degrees(a0), math.degrees(a1), mix((0, 0, 0), fill, .3), 3)

    def text(self, x, y, s, size, fill, anchor="mm"):
        self.d.text((x * S, y * S), s, font=font(size * S), fill=fill, anchor=anchor)

    def fit(self, x, y, s, size, fill, width=960):
        """Largest size at or below `size` that stays inside `width`."""
        while size > 30 and font(size * S).getlength(s) > width * S:
            size -= 4
        self.text(x, y, s, size, fill)

    def halo(self, x, y, r, col, k=.55):
        self.g.ellipse([(x - r) / 4, (y - r) / 4, (x + r) / 4, (y + r) / 4], fill=mix((0, 0, 0), col, k))

    def trail(self, points, r, col):
        """Fading tail, oldest point first."""
        n = len(points) + 1
        for i, (x, y) in enumerate(points, 1):
            self.circle(x, y, r * (.3 + .55 * i / n), mix(self.bg, col, .42 * i / n))

    def ball(self, x, y, r, col, vx=0.0, vy=0.0, blink=False):
        """One of the five regulars: a coloured ball whose eyes follow its motion."""
        self.halo(x, y, r * 1.25, col)
        self.circle(x, y, r, col, WHITE, max(2, r * .09))
        s = math.hypot(vx, vy)
        ux, uy = (vx / s, vy / s) if s > 1e-6 else (0, 0)
        for side in (-1, 1):
            ex, ey = x + side * r * .33 + ux * r * .14, y - r * .08 + uy * r * .14
            if blink:
                self.line(ex - r * .17, ey, ex + r * .17, ey, r * .1, INK)
            else:
                self.circle(ex, ey, r * .27, WHITE)
                self.circle(ex + ux * r * .11, ey + uy * r * .11, r * .14, INK)

    def sprite(self, x, y, im):
        self.im.paste(im, (int(x * S - im.width / 2), int(y * S - im.height / 2)), im)

    def title(self, big, small, col=WHITE):
        self.fit(W / 2, 275, big, 124, col)
        self.fit(W / 2, 392, small, 54, MUTED if col == WHITE else WHITE)

    def chips(self, lit, tags=None, out=()):
        """Scoreboard for the five regulars."""
        for i, name in enumerate(NAMES):
            x, dead = 172 + i * 184, i in out
            on = i in lit and not dead
            fill = COLOURS[i] if on else (32, 35, 52)
            self.rect(x - 84, 1432, x + 84, 1502, 20, fill)
            self.text(x, 1466, name, 30, INK if on else (mix((32, 35, 52), COLOURS[i], .3) if dead else COLOURS[i]))
            if tags:
                self.text(x, 1532, tags[i], 32, (96, 102, 128) if dead else WHITE)

    def finish(self):
        halo = self.glow.filter(ImageFilter.GaussianBlur(7)).resize((W, H), Image.BILINEAR)
        return ImageChops.add(self.im.reduce(S), halo)


def movement(frames, idx, i):
    """Position and per-frame velocity of body i."""
    a, b = frames[max(idx - 1, 0)][0][i], frames[idx][0][i]
    return b[0], b[1], b[0] - a[0], b[1] - a[1]


def hop(f, i):
    """Height of ball i during the opening wave, so the Reel never opens on a still picture."""
    t = f - (i % 5) * 3
    return 34 * math.sin(math.pi * (t % 15) / 12) if 0 <= t < 27 and t % 15 < 12 else 0


def clock(race, f):
    """(frame index into the race, still holding?, frames since the end or -1)."""
    hold = int(HOLD * FPS)
    n = len(race["frames"])
    return min(max(f - hold, 0), n - 1), f < hold, f - hold - n if f - hold >= n else -1


def total_frames(race):
    return int(HOLD * FPS) + len(race["frames"]) + int(race["outro"] * FPS)


def container_mb(root="/sys/fs/cgroup"):
    """Memory left under a container's own limit, which /proc/meminfo does not show. None when there is no limit."""
    try:
        root = pathlib.Path(root)
        limit = root.joinpath("memory.max").read_text().strip()
        if limit == "max":
            return None
        cache = next((int(x.split()[1]) for x in root.joinpath("memory.stat").read_text().splitlines() if x.startswith("inactive_file ")), 0)
        return max(0, int(limit) - int(root.joinpath("memory.current").read_text()) + cache) // 1048576
    except (OSError, ValueError):
        return None


def free_mb():
    """Memory available right now, or None when the system will not say."""
    try:
        if os.name == "nt":
            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(f"v{k}", ctypes.c_ulonglong) for k in range(7)]
            s = Status(size=ctypes.sizeof(Status))
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s))
            return s.v1 // 1048576
        lines = pathlib.Path("/proc/meminfo").read_text().splitlines()
        host = next(int(x.split()[1]) // 1024 for x in lines if x.startswith("MemAvailable"))
        room = container_mb()
        return host if room is None else min(host, room)
    except (OSError, AttributeError, StopIteration):
        return None


def safe_workers(most=4, each_mb=450):
    """How many renders can run side by side without starving the computer."""
    free = free_mb()
    return 2 if free is None else max(1, min(most, (os.cpu_count() or 2) // 2, free // each_mb))


def encode_part(job):
    """Render frames [start, stop) of one Reel into its own silent segment."""
    draw, race, start, stop, path = job
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "1", "-pix_fmt", "yuv420p", path]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for f in range(start, stop):
            proc.stdin.write(draw(race, f).tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError(f"ffmpeg failed on {path}")
    return path


SCALES = {"ring": (261.6, 329.6, 392.0, 523.3, 659.3), "flags": (220.0, 261.6, 329.6, 392.0, 440.0),
          "tiles": (293.7, 349.2, 440.0, 523.3, 587.3), "drop": (246.9, 293.7, 370.0, 440.0, 493.9)}


def soundtrack(race, path: pathlib.Path, tune=True):
    """With `tune`, bounces are notes over a quiet kick and bass, all synthesised here. Without it there are
    only short effects with no melody, so the Reel can sit under a song from Instagram without clashing.

    race["sounds"] holds (seconds from the start, kind, pitch step), kind being "hit", "up" (progress),
    "out" (elimination), "whack", "boom" or "warp" (obstacles).
    """
    seconds = total_frames(race) / FPS
    out = np.zeros(int(seconds * RATE) + 2 * RATE)
    scale = SCALES[race["game"]]

    def note(at, freq, gain, decay, bend=0.0):
        n = int(min(decay * 6, 1.4) * RATE)
        x = np.arange(n) / RATE
        phase = 2 * np.pi * freq * (x + bend * x * x / 2)
        tone = np.sin(phase) + .33 * np.sin(2 * phase) + .1 * np.sin(4 * phase)
        s = int(at * RATE)
        out[s:s + n] += (tone * np.exp(-x / decay) * np.minimum(1, x * 500) * gain)[:max(0, len(out) - s)]

    hiss = np.random.default_rng(race["seed"])

    def noise(at, gain, decay, smooth=1):
        n = int(decay * 6 * RATE)
        x = np.convolve(hiss.standard_normal(n), np.ones(smooth) / math.sqrt(smooth), "same") * np.exp(-np.arange(n) / RATE / decay)
        s = int(at * RATE)
        out[s:s + n] += (x * gain)[:max(0, len(out) - s)]

    end = HOLD + len(race["frames"]) / FPS
    beat, at, k = 60 / 118, 0.0, 0
    while tune and at < end:
        x = np.arange(int(.22 * RATE)) / RATE
        s = int(at * RATE)
        if at >= HOLD - .02:
            out[s:s + len(x)] += np.sin(2 * np.pi * (48 * x + 9 * (1 - np.exp(-x * 30)) / 3)) * np.exp(-x * 17) * .34
            note(at + beat / 2, scale[(k // 4) % 3] / 4, .17, .1)
        else:
            note(at, scale[0], .28, .06)
        at, k = at + beat, k + 1
    last = {}
    for t, kind, step in race["sounds"]:
        t += HOLD
        if t - last.get(kind, -1) < {"hit": .055, "whack": .12}.get(kind, 0):
            continue
        last[kind] = t
        if kind == "whack":
            noise(t, .16, .025, 6)
            note(t, 170, .34, .05, bend=-3)
        elif kind == "boom":
            noise(t, .5, .16, 40)
            note(t, 62, .95, .26, bend=-1.2)
        elif kind == "warp":
            note(t, 330, .3, .13, bend=5 if step else -2.5)
        elif not tune:
            if kind == "hit":
                note(t, 820 + 60 * (step % 5), .12, .012)
                noise(t, .03, .006)
            elif kind == "up":
                note(t, 1320, .3, .06)
                note(t + .07, 1760, .3, .1)
            else:
                note(t, 150, .5, .1, bend=-3)
        elif kind == "hit":
            note(t, scale[step % 5], .15, .08)
        elif kind == "up":
            note(t, scale[step % 5] * 2, .36, .18)
        elif kind == "out":
            note(t, scale[2] * 1.5, .34, .2, bend=-2.2)
    if tune:
        for i in range(4):
            note(end + i * .08, scale[(0, 1, 2, 4)[i]] * 2, .34, .32)
    else:
        noise(end, .35, .2, 12)
        note(end, 70, .8, .2, bend=-1)
    out = np.tanh(out[:int(seconds * RATE)] * 1.15)
    out *= .84 / max(np.abs(out).max(), 1e-6)
    out[-int(.12 * RATE):] *= np.linspace(1, 0, int(.12 * RATE))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((out * 32767).astype("<i2").tobytes())


def song_version(final: pathlib.Path):
    """The copy to publish when a song from Instagram plays over it."""
    return final.with_name(f"{final.stem}.song.mp4")


def join(parts, race, final: pathlib.Path):
    """Concatenate the segments, add both soundtracks, and remove the working files."""
    listing, wav, draft = final.with_suffix(".txt"), final.with_suffix(".wav"), final.with_suffix(".draft.mp4")
    listing.write_text("".join(f"file '{pathlib.Path(p).name}'\n" for p in parts), encoding="utf-8")
    for target, tune in ((song_version(final), False), (final, True)):   # the main file last: its name means "finished"
        soundtrack(race, wav, tune)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-i", str(wav), "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(draft)], check=True)
        draft.replace(target)
    for p in [*parts, listing, wav]:
        pathlib.Path(p).unlink()
