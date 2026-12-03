"""Give a carousel a soundtrack.

Why a carousel was silent, and why it is not a bug in our code so much as a
limit in Meta's: `audio_configuration`, the parameter that attaches a track
from Instagram's licensed catalogue, is accepted **only on a REELS
container**. Send it with a CAROUSEL and the API rejects the call outright
(error 515). There is no documented parameter that puts the catalogue's music
on a carousel, and there is no way to ask for one.

But a carousel's children may be VIDEO as well as IMAGE, and Instagram plays
whatever audio is inside the child that is on screen. So the route to a
carousel with sound is not an API parameter at all: render each slide as a
short clip with the music already inside it.

That decides the licensing too, and strictly. A baked-in track is a copy we
distribute, so it may only ever come from the local royalty-free library —
music we hold a licence to redistribute. Instagram's catalogue is licensed
for playback *through Instagram*, not for us to encode into a file, and the
`download_url` the Audio API hands back does not change that. This module
will not touch it, which is why it takes a bed path rather than an
AudioChoice: the caller has to have resolved a local, licensed file first.

The clips are cheap on purpose. One still, one audio segment, one encode per
slide — no per-frame compositing — because this runs beside everything else
on a small box, and a carousel that costs as much as a reel would simply stop
being planned.
"""
from __future__ import annotations

import pathlib
import subprocess
from dataclasses import dataclass

from ..config import settings
from ..db import log_event

# Long enough to read a slide, short enough that the file stays small and the
# viewer is not waiting on a clip they have already finished reading.
SLIDE_SECONDS = 5.0
FPS = 24

# Instagram re-encodes everything, so there is nothing to gain from a high
# bitrate here and a smaller file uploads faster on a thin connection.
CRF = 24


@dataclass
class ClipResult:
    files: list[str]
    bed_title: str = ""
    seconds_each: float = SLIDE_SECONDS
    motion: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return bool(self.files) and not self.error


def _ffmpeg() -> str:
    return settings().ffmpeg_bin


def _probe_duration(path: str) -> float:
    """How long the bed is, so each slide can take a different part of it."""
    try:
        out = subprocess.run(
            [_ffmpeg(), "-v", "error", "-i", path, "-f", "null", "-"],
            capture_output=True, text=True, timeout=30,
        )
        # ffmpeg prints the duration on stderr; parse it rather than requiring
        # ffprobe, which is not guaranteed to be installed beside ffmpeg.
        for line in (out.stderr or "").splitlines():
            if "Duration:" in line:
                stamp = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = stamp.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 0.0


def _clip(image: str, out_path: str, bed: str, start_s: float,
          seconds: float, motion: bool) -> bool:
    """One slide → one clip, with its slice of the bed under it."""
    vf = [f"scale=1080:1350:force_original_aspect_ratio=increase",
          "crop=1080:1350"]
    if motion:
        # A slow push in. Small on purpose: enough to stop the frame reading
        # as a screenshot, not enough to be noticed as an effect.
        frames = int(seconds * FPS)
        vf = ["scale=2160:2700:force_original_aspect_ratio=increase",
              "crop=2160:2700",
              f"zoompan=z='min(1+0.0009*on,1.09)':d={frames}"
              f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=1080x1350:fps={FPS}"]

    cmd = [
        _ffmpeg(), "-v", "error", "-y",
        "-loop", "1", "-framerate", str(FPS), "-i", image,
        "-ss", f"{max(0.0, start_s):.2f}", "-i", bed,
        "-t", f"{seconds:.2f}",
        "-vf", ",".join(vf),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(CRF),
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        # Instagram wants a moov atom it can read before the file is complete.
        "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        # The bed is longer than the slide; stop at -t rather than at its end.
        "-shortest",
        # A hard cut in and out of a music bed is audible and cheap to avoid.
        "-af", f"afade=t=in:st=0:d=0.35,afade=t=out:st={max(0.0, seconds - 0.5):.2f}:d=0.5",
        "-threads", str(max(1, settings().ffmpeg_threads)),
        out_path,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        if proc.returncode != 0:
            log_event(f"carousel clip failed: {(proc.stderr or b'').decode()[:200]}",
                      level="warn", scope="render")
            return False
    except Exception as exc:
        log_event(f"carousel clip failed: {exc}", level="warn", scope="render")
        return False
    return pathlib.Path(out_path).exists() and pathlib.Path(out_path).stat().st_size > 0


def render(images: list[str], *, bed_path: str, name: str,
           bed_title: str = "", seconds: float = SLIDE_SECONDS,
           motion: bool = True) -> ClipResult:
    """Turn rendered carousel slides into clips that carry the soundtrack.

    The bed advances across the slides rather than restarting on each one, so
    swiping through sounds like one piece of music instead of the same four
    bars five times.

    Returns the original images untouched if anything fails. A silent carousel
    is a worse post than a loud one; a carousel that does not publish at all
    is worse than both, so this never raises.
    """
    if not images:
        return ClipResult(files=[], error="no slides")
    if not bed_path or not pathlib.Path(bed_path).exists():
        return ClipResult(files=list(images),
                          error="no licensed local track available")

    out_dir = settings().media_path
    out_dir.mkdir(parents=True, exist_ok=True)

    bed_len = _probe_duration(bed_path)
    clips: list[str] = []

    for i, image in enumerate(images):
        if not pathlib.Path(image).exists():
            continue
        # Walk through the bed; wrap if the track is shorter than the deck.
        start = (i * seconds) % max(seconds, bed_len - seconds) if bed_len else 0.0
        target = str(out_dir / f"{name}_s{i + 1}.mp4")
        if not _clip(image, target, bed_path, start, seconds, motion):
            # One failure makes the carousel inconsistent — some slides with
            # sound, some without — so fall back wholesale rather than ship
            # something that looks broken on swipe.
            for made in clips:
                pathlib.Path(made).unlink(missing_ok=True)
            return ClipResult(files=list(images), error="clip encode failed")
        clips.append(target)

    if len(clips) < 2:
        for made in clips:
            pathlib.Path(made).unlink(missing_ok=True)
        return ClipResult(files=list(images), error="not enough clips")

    return ClipResult(files=clips, bed_title=bed_title,
                      seconds_each=seconds, motion=motion)
