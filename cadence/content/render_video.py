"""Reel rendering via ffmpeg.

Builds a vertical 1080×1920 video from rendered still frames, with a slow
Ken Burns push on each and cross-fades between them. One ffmpeg process, one
pass, `-threads 1` by default so it cannot starve a 1-vCPU box.

Why stills-plus-motion rather than generated video: a text Reel with
deliberate typography and a steady read rhythm holds attention as well as
stock footage for educational content, and it costs no GPU, no API and no
licence. It also keeps the whole system's dependency on ffmpeg, which is a
30 MB apt package, instead of a model runtime.

Duration policy: frame time is derived from reading speed (~2.1 words/sec plus
a beat), floored at 2.4 s and capped at 7 s. Total is capped at 90 s — Reels
longer than 3 minutes are not eligible to be recommended to non-followers, and
in practice 20-45 s outperforms anything longer for this kind of content.
"""
from __future__ import annotations

import functools
import json
import math
import pathlib
import random
import re
import shutil
import subprocess
import time

from ..config import settings
from ..db import log_event

W, H, FPS = 1080, 1920, 30
XFADE = 0.38
MIN_FRAME_S, MAX_FRAME_S = 2.2, 4.6
MAX_TOTAL_S = 90.0

# Length of the tail that fades back to the opening frame, making the loop
# point invisible. Replays are counted as watch time, and watch time is one of
# the three signals Instagram ranks Reels on — a clean loop is close to free
# retention.
LOOP_TAIL_S = 0.9

# Slack when pacing a Reel to a specific sound. The cross-fade chain lands a
# few hundred milliseconds long, and overshooting the track means Instagram
# loops the audio for a fraction of a second — the exact seam we are avoiding.
FIT_MARGIN_S = 0.6

# Instagram normalises playback to roughly -14 LUFS. Normalising on our side
# means a quiet royalty-free track and a loud one land at the same perceived
# level instead of one of them being inaudible on a phone speaker.
TARGET_LUFS = -14.0
TRUE_PEAK = -1.5

# `fadeblack` is deliberately absent: a dip to black mid-Reel reads as "this is
# over" and viewers swipe. Every transition here keeps something on screen.
TRANSITIONS = ("fade", "smoothup", "wipeup", "dissolve", "slideup")


class RenderError(RuntimeError):
    pass


def ffmpeg_available() -> bool:
    return shutil.which(settings().ffmpeg_bin) is not None or pathlib.Path(
        settings().ffmpeg_bin
    ).exists()


def frame_duration(text: str) -> float:
    words = max(1, len(text.split()))
    secs = 0.95 + words / 2.1
    return max(MIN_FRAME_S, min(MAX_FRAME_S, secs))


def plan_durations(texts: list[str], target_s: float = 0.0) -> list[float]:
    """Frame timings from reading speed, optionally squeezed to fit a target.

    `target_s` exists for riding a short viral sound. The most viral audio on
    Instagram is often 10-20 seconds, and looping it under a longer Reel leaves
    an audible seam — so instead the deck is paced to the sound. Frames are
    floored at 1.6s, below which text genuinely cannot be read, so a very short
    track simply will not fit a long deck and the caller gets a longer Reel
    than it asked for.
    """
    durs = [frame_duration(t) for t in texts]
    total = sum(durs)

    cap = MAX_TOTAL_S
    if target_s and target_s > 0:
        cap = min(cap, target_s)

    if total > cap:
        scale = cap / total
        durs = [max(1.6, d * scale) for d in durs]
    return durs


def _out_path(prefix: str = "reel", ext: str = "mp4") -> pathlib.Path:
    stamp = f"{int(time.time())}{random.randint(1000, 9999)}"
    return settings().media_path / f"{prefix}_{stamp}.{ext}"


def _build_filter(n: int, durs: list[float], *, motion: bool = True) -> tuple[str, str]:
    """Return (filter_complex, final_label)."""
    parts: list[str] = []

    for i in range(n):
        d = durs[i]
        frames = max(2, int(d * FPS))
        # Alternate push-in / push-out so a long deck doesn't feel mechanical.
        if motion:
            if i % 2 == 0:
                z = f"min(1.0+0.0005*on,1.03)"
            else:
                z = f"max(1.03-0.0005*on,1.0)"
            chain = (
                f"[{i}:v]scale={W*2}:{H*2}:force_original_aspect_ratio=increase,"
                f"crop={W*2}:{H*2},"
                f"zoompan=z='{z}':d={frames}"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
                f"setsar=1,format=yuv420p[v{i}]"
            )
        else:
            chain = (
                f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                f"crop={W}:{H},setsar=1,fps={FPS},format=yuv420p[v{i}]"
            )
        parts.append(chain)

    if n == 1:
        return ";".join(parts), "v0"

    prev = "v0"
    elapsed = durs[0]
    for i in range(1, n):
        label = f"x{i}"
        offset = max(0.05, elapsed - XFADE)
        trans = TRANSITIONS[i % len(TRANSITIONS)]
        parts.append(
            f"[{prev}][v{i}]xfade=transition={trans}:duration={XFADE:.2f}"
            f":offset={offset:.3f}[{label}]"
        )
        elapsed = offset + XFADE + durs[i]
        prev = label

    return ";".join(parts), prev


def _probe_video_fps(path: str) -> tuple[str, int]:
    """Read stream frame rate so `xfade` inputs stay aligned across ffmpeg versions."""
    probe_bin = shutil.which("ffprobe")
    if probe_bin:
        try:
            r = subprocess.run(
                [probe_bin, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=avg_frame_rate,r_frame_rate",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=15,
            )
            for line in (r.stdout or "").splitlines():
                raw = line.strip()
                if "/" in raw:
                    num_s, den_s = raw.split("/", 1)
                    num, den = int(num_s), int(den_s)
                    if num > 0 and den > 0 and 5.0 <= (num / den) <= 120.0:
                        return f"{num}/{den}", max(num, num * 1000 // max(1, den))
                elif raw.isdigit() and 5 <= int(raw) <= 120:
                    val = int(raw)
                    return str(val), val * 1000
        except Exception:
            pass
    return "24", 24000


def close_loop(mp4_path: str, *, tail_s: float = LOOP_TAIL_S,
               crf: int = 20) -> str:
    """Cross-dissolve a finished Reel's tail back into its opening frames.

    The builtin renderers build this in, but a Reel produced by an external
    renderer ends wherever its last scene ends — usually on the call to
    action. That is a hard cut on replay, and replays are watch time, which is
    one of the three signals Instagram ranks Reels on. One extra pass is cheap
    insurance.

    Uses two independent demuxer inputs instead of single-input stream splitting
    so the opening clip finishes reading after `tail` seconds without buffering
    an entire decoded Reel in container RAM.
    """
    src = pathlib.Path(mp4_path)
    if not src.exists() or not ffmpeg_available():
        return mp4_path

    info = probe(str(src))
    duration = info.get("duration_s") or 0.0
    if duration < tail_s * 4:
        return mp4_path

    tail = min(tail_s, duration * 0.18)
    offset = max(0.05, duration - tail - 0.02)
    out = src.with_name(src.stem + "_loop.mp4")

    fc = (
        f"[0:v]setpts=PTS-STARTPTS,format=yuv420p[main];"
        f"[1:v]trim=0:{tail:.3f},setpts=PTS-STARTPTS,format=yuva420p,"
        f"fade=t=in:st=0:d={tail:.3f}:alpha=1,setpts=PTS+{offset:.3f}/TB[head];"
        f"[main][head]overlay=shortest=0:eof_action=pass,format=yuv420p[v]"
    )
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
        "-t", f"{tail + 0.15:.3f}", "-i", str(src),
        "-filter_complex", fc,
        "-map", "[v]", "-map", "0:a?",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-max_muxing_queue_size", "1024",
        "-c:a", "copy", "-threads", str(max(1, settings().ffmpeg_threads)),
        str(out),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        log_event("loop close timed out; keeping the hard-cut Reel",
                  level="warn", scope="render")
        return mp4_path

    if proc.returncode != 0 or not out.exists() or out.stat().st_size < 1000:
        err_lines = (proc.stderr or "").strip().splitlines()
        err_tail = (" | ".join(err_lines[:3]) if err_lines else "no stderr")[:220]
        out.unlink(missing_ok=True)
        log_event(
            f"loop close failed (rc={proc.returncode}: {err_tail}); keeping the hard-cut Reel",
            level="warn", scope="render",
        )
        return mp4_path

    src.unlink(missing_ok=True)
    out.rename(src)
    log_event(f"closed the loop on {src.name} ({tail:.2f}s dissolve)",
              scope="render")
    return str(src)


def render_kinetic_reel(
    slides: list[dict],
    brand,
    topic: str,
    *,
    audio_path: str | None = None,
    audio_volume: int = 70,
    crf: int = 23,
    loop: bool = True,
    target_duration_s: float = 0.0,
    scene_durations: list[float] | None = None,
    word_events: list[dict] | None = None,
    visual_seed: int | str = 0,
) -> str:
    """Render a Reel with animated typography.

    Every frame is drawn rather than one still per slide, so words can arrive
    on a stagger and elements can spring in. That costs frames but buys the
    thing a text Reel lives or dies on: motion the eye wants to follow.

    Loop dissolve happens in Pillow on the closing frames so the ffmpeg pass
    remains a straight linear H.264 encode compatible with every ffmpeg build.
    """
    from . import render_kinetic

    if not ffmpeg_available():
        raise RenderError(
            f"ffmpeg not found at {settings().ffmpeg_bin!r}. "
            "Install it (`apt install ffmpeg`) or set FFMPEG_BIN."
        )
    if not slides:
        raise RenderError("no slides to render")

    texts = [str(s.get("text", "")) for s in slides]
    if scene_durations and len(scene_durations) == len(slides) and all(float(d) > 0 for d in scene_durations):
        durs = [max(1.8, float(d)) for d in scene_durations]
        if loop:
            durs[-1] = durs[-1] + 0.55
    else:
        budget = target_duration_s - (LOOP_TAIL_S if loop else 0.0) - FIT_MARGIN_S \
            if target_duration_s > 0 else 0.0
        durs = plan_durations(texts, target_s=max(0.0, budget))

    tail_s = (0.55 if word_events else LOOP_TAIL_S) if loop else 0.0
    frame_dir, n_frames, total = render_kinetic.render_frames(
        slides, brand, topic, durs, word_events=word_events, loop_tail_s=tail_s,
        visual_seed=visual_seed,
    )

    out = _out_path()
    threads = max(1, settings().ffmpeg_threads)
    started = time.time()

    cmd = [settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
           "-start_number", "0",
           "-framerate", str(render_kinetic.FPS),
           "-i", str(frame_dir / "f%05d.jpg")]

    filt = (
        f"[0:v]fps={render_kinetic.FPS},setsar=1,"
        f"scale=in_range=full:out_range=limited,format=yuv420p[v]"
    )
    use_music = bool(audio_path and pathlib.Path(audio_path).exists())

    if use_music:
        cmd += ["-stream_loop", "-1", "-i", str(audio_path)]
        gain = max(0.01, min(1.0, audio_volume / 100.0))
        filt += (f";[1:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
                 f"volume={gain:.3f},afade=t=in:st=0:d=0.30,"
                 f"afade=t=out:st={max(0.0, total - 1.2):.3f}:d=1.20,"
                 f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11,"
                 f"aformat=sample_fmts=fltp:sample_rates=44100:"
                 f"channel_layouts=stereo[aout]")
        amap = "[aout]"
    else:
        cmd += ["-f", "lavfi", "-i",
                "anullsrc=channel_layout=stereo:sample_rate=44100"]
        amap = "1:a"

    cmd += [
        "-filter_complex", filt, "-map", "[v]", "-map", amap,
        "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-profile:v", "high", "-level", "4.1", "-pix_fmt", "yuv420p",
        "-g", str(render_kinetic.FPS * 2), "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-shortest", "-threads", str(threads),
        "-max_muxing_queue_size", "512", str(out),
    ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired as exc:
        render_kinetic.cleanup(frame_dir)
        raise RenderError("ffmpeg timed out after 15 minutes") from exc
    finally:
        pass

    if proc.returncode != 0 or not out.exists():
        tail_err = (proc.stderr or "").strip().splitlines()[-6:]
        render_kinetic.cleanup(frame_dir)
        raise RenderError("ffmpeg failed: " + " | ".join(tail_err))

    render_kinetic.cleanup(frame_dir)
    size_mb = out.stat().st_size / (1024 * 1024)
    if size_mb > 300:
        raise RenderError(f"rendered reel is {size_mb:.0f} MB; cap is 300 MB")

    log_event(
        f"rendered kinetic reel: {total:.1f}s, {n_frames} frames, "
        f"{size_mb:.1f} MB in {time.time()-started:.1f}s",
        scope="render", frames=n_frames, kinetic=True, music=use_music,
    )
    return str(out)


def render_reel(
    frame_paths: list[str],
    texts: list[str] | None = None,
    *,
    audio_path: str | None = None,
    audio_volume: int = 70,
    motion: bool = True,
    crf: int = 23,
    loop: bool = True,
    target_duration_s: float = 0.0,
) -> str:
    """Compose frames into a Reel-ready MP4. Returns the output path.

    `loop=True` appends a short fade back to the opening frame so the Reel
    restarts invisibly. Instagram counts replays as watch time, so a viewer who
    sits through two passes is worth double — and with text content they often
    do, because they missed a line the first time.

    `audio_path` mixes a LOCAL royalty-free file into the output. Leave it None
    when the track is coming from Instagram's Audio API, which attaches audio
    server-side at publish; mixing both would double it up.
    """
    if not frame_paths:
        raise RenderError("no frames to render")
    if not ffmpeg_available():
        raise RenderError(
            f"ffmpeg not found at {settings().ffmpeg_bin!r}. "
            "Install it (`apt install ffmpeg`) or set FFMPEG_BIN."
        )

    frames = [str(pathlib.Path(p)) for p in frame_paths]
    for f in frames:
        if not pathlib.Path(f).exists():
            raise RenderError(f"frame missing: {f}")

    texts = texts or [""] * len(frames)
    if len(texts) < len(frames):
        texts = texts + [""] * (len(frames) - len(texts))

    # Leave room for the loop tail inside the target, so a Reel paced to a
    # 15-second sound still ends at 15 seconds.
    budget = 0.0
    if target_duration_s > 0:
        budget = max(
            2.0,
            target_duration_s
            - (LOOP_TAIL_S if loop and len(frames) > 1 else 0.0)
            - FIT_MARGIN_S,
        )
    durs = plan_durations(texts[: len(frames)], target_s=budget)

    # The loop tail is the opening frame again, cross-faded in.
    if loop and len(frames) > 1:
        frames = frames + [frames[0]]
        durs = durs + [LOOP_TAIL_S]

    out = _out_path()
    threads = max(1, settings().ffmpeg_threads)

    cmd: list[str] = [settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    for path, d in zip(frames, durs):
        # +XFADE so each clip has material for the cross-fade to chew on.
        cmd += ["-loop", "1", "-t", f"{d + XFADE:.3f}", "-i", path]

    filt, final = _build_filter(len(frames), durs, motion=motion)
    total = sum(durs)

    use_music = bool(audio_path and pathlib.Path(audio_path).exists())
    audio_idx = len(frames)

    if use_music:
        # -stream_loop handles a track shorter than the Reel; atrim and -t cut
        # it back to length.
        cmd += ["-stream_loop", "-1", "-i", str(audio_path)]
        gain = max(0.01, min(1.0, audio_volume / 100.0))
        fade_out_at = max(0.0, total - 1.2)
        filt += (
            f";[{audio_idx}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            f"volume={gain:.3f},"
            f"afade=t=in:st=0:d=0.30,"
            f"afade=t=out:st={fade_out_at:.3f}:d=1.20,"
            f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
        )
        audio_map = "[aout]"
    else:
        # A silent AAC track. Instagram accepts silent Reels, but a missing
        # audio stream makes some downstream tooling (and Meta's own
        # transcoder, occasionally) unhappy.
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        audio_map = f"{audio_idx}:a"

    cmd += [
        "-filter_complex", filt,
        "-map", f"[{final}]",
        "-map", audio_map,
        "-t", f"{total:.3f}",
        "-c:v", "libx264",
        "-preset", "veryfast",     # 'slow' triples CPU for ~4% size on flat graphics
        "-crf", str(crf),
        "-profile:v", "high",
        "-level", "4.1",
        "-pix_fmt", "yuv420p",
        "-g", str(FPS * 2),
        "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-shortest",
        "-threads", str(threads),
        "-max_muxing_queue_size", "512",
        str(out),
    ]

    started = time.time()
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=900,
        )
    except subprocess.TimeoutExpired as exc:
        raise RenderError("ffmpeg timed out after 15 minutes") from exc

    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise RenderError("ffmpeg failed: " + " | ".join(tail))

    size_mb = out.stat().st_size / (1024 * 1024)
    if size_mb > 300:
        raise RenderError(f"rendered reel is {size_mb:.0f} MB; Instagram's cap is 300 MB")

    log_event(
        f"rendered reel: {total:.1f}s, {size_mb:.1f} MB in {time.time()-started:.1f}s"
        + (" [looped]" if loop else "") + (" [music]" if use_music else ""),
        scope="render",
        frames=len(frames),
        looped=loop,
        music=use_music,
    )
    return str(out)


def probe(path: str) -> dict[str, float]:
    """Read back duration and size. Used by the smoke test and the UI."""
    p = pathlib.Path(path)
    info = {"size_mb": round(p.stat().st_size / (1024 * 1024), 2) if p.exists() else 0.0,
            "duration_s": 0.0}
    probe_bin = shutil.which("ffprobe")
    if not probe_bin:
        return info
    try:
        r = subprocess.run(
            [probe_bin, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(p)],
            capture_output=True, text=True, timeout=30,
        )
        info["duration_s"] = round(float((r.stdout or "0").strip() or 0), 2)
    except Exception:
        pass
    return info


def cleanup_media(keep_days: int = 21) -> int:
    """Rendered media is the only thing that grows without bound. Published
    posts keep their files for the dashboard preview, then get swept."""
    cutoff = time.time() - keep_days * 86400
    removed = 0
    for path in settings().media_path.glob("*"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    if removed:
        log_event(f"swept {removed} old media files", scope="render")
    return removed


# ── GIF pipeline (blog embeds, previews, Meta GIF ads, IG MP4 wrapper) ──────
def mp4_to_gif(
    mp4_path: str,
    *,
    fps: int = 12,
    width: int = 540,
    max_seconds: float = 9.0,
    out_path: str | None = None,
) -> str:
    """Convert any rendered Reel MP4 into an infinite-loop palette-optimized GIF.

    Uses ffmpeg's 2-stage palettegen + paletteuse inside a single filtergraph
    (`split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse`)
    so gradients and typography stay crisp without blowing up file size.
    """
    src = pathlib.Path(mp4_path)
    if not src.exists():
        raise RenderError(f"source video missing: {mp4_path}")
    if not ffmpeg_available():
        raise RenderError("ffmpeg not found; cannot export GIF")

    out = pathlib.Path(out_path) if out_path else _out_path("reel", "gif")
    out.parent.mkdir(parents=True, exist_ok=True)
    threads = max(1, settings().ffmpeg_threads)

    vf = (
        f"fps={max(6, min(24, int(fps)))},"
        f"scale={int(width)}:-1:flags=lanczos,"
        "split[s0][s1];"
        "[s0]palettegen=max_colors=128:stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle"
    )
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-t", f"{max(1.0, float(max_seconds)):.2f}",
        "-i", str(src),
        "-vf", vf,
        "-loop", "0",
        "-threads", str(threads),
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise RenderError("ffmpeg GIF export failed: " + " | ".join(tail))

    log_event(
        f"exported looping GIF: {out.name} ({out.stat().st_size // 1024} KB)",
        scope="render", format="gif",
    )
    return str(out)


def render_gif(
    frame_paths: list[str],
    texts: list[str] | None = None,
    *,
    fps: int = 12,
    width: int = 540,
    loop: bool = True,
    max_duration_s: float = 9.0,
) -> str:
    """Render frames directly into an animated, infinite-loop GIF."""
    if not frame_paths:
        raise RenderError("no frames to render")
    if not ffmpeg_available():
        raise RenderError("ffmpeg not found")

    frames = [str(pathlib.Path(p)) for p in frame_paths]
    for f in frames:
        if not pathlib.Path(f).exists():
            raise RenderError(f"frame missing: {f}")

    texts = texts or [""] * len(frames)
    if len(texts) < len(frames):
        texts = texts + [""] * (len(frames) - len(texts))

    budget = max(3.0, float(max_duration_s) - (LOOP_TAIL_S if loop and len(frames) > 1 else 0.0))
    durs = plan_durations(texts[: len(frames)], target_s=budget)
    if loop and len(frames) > 1:
        frames = frames + [frames[0]]
        durs = durs + [LOOP_TAIL_S]

    out = _out_path("anim", "gif")
    threads = max(1, settings().ffmpeg_threads)
    cmd: list[str] = [settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    for path, d in zip(frames, durs):
        cmd += ["-loop", "1", "-t", f"{d + XFADE:.3f}", "-i", path]

    filt, final = _build_filter(len(frames), durs, motion=True)
    filt += (
        f";[{final}]fps={max(6, min(24, int(fps)))},"
        f"scale={int(width)}:-1:flags=lanczos,"
        "split[s0][s1];"
        "[s0]palettegen=max_colors=128:stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle[gifout]"
    )
    total = min(float(max_duration_s), sum(durs))
    cmd += [
        "-filter_complex", filt,
        "-map", "[gifout]",
        "-t", f"{total:.3f}",
        "-loop", "0",
        "-threads", str(threads),
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise RenderError("ffmpeg render_gif failed: " + " | ".join(tail))

    log_event(
        f"rendered animated GIF: {total:.1f}s ({out.stat().st_size // 1024} KB)",
        scope="render", format="gif", frames=len(frames),
    )
    return str(out)


def gif_to_mp4(
    gif_path: str,
    *,
    width: int = W,
    height: int = H,
    audio_path: str | None = None,
    audio_volume: int = 70,
    min_duration_s: float = 5.0,
) -> str:
    """Wrap an animated GIF into an IG-Reels & Meta-Ads-compliant H.264/AAC MP4.

    Instagram's Content Publishing API rejects `.gif` uploads for Reels and
    feed posts; Meta Reels Ads likewise require MP4/MOV video. Looping short
    GIFs up to `min_duration_s` (>= 3s IG minimum) ensures seamless delivery
    while preserving the GIF's exact creative motion.
    """
    src = pathlib.Path(gif_path)
    if not src.exists():
        raise RenderError(f"source GIF missing: {gif_path}")
    if not ffmpeg_available():
        raise RenderError("ffmpeg not found")

    dur = probe(str(src)).get("duration_s", 0.0) or 3.0
    total = max(float(min_duration_s), dur)
    out = _out_path("gifreel", "mp4")
    threads = max(1, settings().ffmpeg_threads)

    cmd: list[str] = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-stream_loop", "-1", "-i", str(src),
    ]
    use_music = bool(audio_path and pathlib.Path(audio_path).exists())
    if use_music:
        cmd += ["-stream_loop", "-1", "-i", str(audio_path)]
        gain = max(0.01, min(1.0, audio_volume / 100.0))
        fade_out_at = max(0.0, total - 1.0)
        afilter = (
            f"[1:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,"
            f"volume={gain:.3f},afade=t=in:st=0:d=0.25,"
            f"afade=t=out:st={fade_out_at:.3f}:d=1.0,"
            f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11,"
            "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
        )
        amap = "[aout]"
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        afilter = ""
        amap = "1:a"

    vfilter = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"fps={FPS},setsar=1,format=yuv420p[vout]"
    )
    filt = f"{vfilter};{afilter}" if afilter else vfilter

    cmd += [
        "-filter_complex", filt,
        "-map", "[vout]", "-map", amap,
        "-t", f"{total:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-profile:v", "high", "-level", "4.1", "-pix_fmt", "yuv420p",
        "-g", str(FPS * 2), "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-shortest", "-threads", str(threads),
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0 or not out.exists():
        tail = (proc.stderr or "").strip().splitlines()[-6:]
        raise RenderError("ffmpeg gif_to_mp4 failed: " + " | ".join(tail))

    log_event(
        f"wrapped GIF into IG-compliant Reel MP4 ({total:.1f}s)",
        scope="render", format="mp4", from_gif=src.name,
    )
    return str(out)


_EBUR128_M_RE = re.compile(r"t:\s*([\d.]+)\s+.*?M:\s*(-?[\d.]+)")


@functools.lru_cache(maxsize=64)
def _cached_music_offset(track_path: str, mtime_ns: int, dur_bucket: int) -> float:
    """Scan a track's 100ms EBU R128 loudness profile and pick its peak-energy window."""
    if not ffmpeg_available():
        return 0.0
    p = pathlib.Path(track_path)
    if not p.exists():
        return 0.0
    try:
        proc = subprocess.run(
            [settings().ffmpeg_bin, "-hide_banner", "-i", str(p), "-af", "ebur128", "-f", "null", "-"],
            capture_output=True, text=True, timeout=30,
        )
    except Exception:
        return 0.0

    raw_points: list[tuple[float, float]] = []
    for line in (proc.stderr or "").splitlines():
        m = _EBUR128_M_RE.search(line)
        if m:
            raw_points.append((float(m.group(1)), float(m.group(2))))
    if not raw_points:
        return 0.0

    total_secs = int(raw_points[-1][0]) + 1
    per_sec: list[float] = []
    for sec in range(total_secs):
        pts = [val for t, val in raw_points if sec <= t < sec + 1 and val > -120.0]
        per_sec.append((sum(pts) / len(pts)) if pts else -60.0)

    win = max(5, int(dur_bucket))
    if len(per_sec) <= win:
        # Track is shorter than video; skip any quiet intro tail before the beat enters
        for sec, lufs in enumerate(per_sec):
            if lufs > -36.0 and sec <= max(0, len(per_sec) - 5):
                return float(sec)
        return 0.0

    last_start = len(per_sec) - win
    best_idx = 0
    best_avg = -999.0
    for i in range(last_start + 1):
        avg = sum(per_sec[i : i + win]) / win
        if avg > best_avg:
            best_avg = avg
            best_idx = i
    return float(best_idx)


def best_music_offset(audio_path: str, duration_s: float = 25.0) -> float:
    """Return the offset (in seconds) of the highest-energy window matching *duration_s*."""
    p = pathlib.Path(str(audio_path or ""))
    if not p.exists():
        return 0.0
    try:
        mtime_ns = int(p.stat().st_mtime_ns)
    except OSError:
        mtime_ns = 0
    return _cached_music_offset(str(p.resolve()), mtime_ns, max(5, int(math.ceil(duration_s))))


def mux_audio(video_path: str, audio_path: str, *, volume: float = 0.55) -> str:
    """Mux a stereo ambient or licensed local audio track into an existing MP4."""
    vid = pathlib.Path(video_path)
    aud = pathlib.Path(audio_path)
    if not vid.exists() or not aud.exists() or not ffmpeg_available():
        return video_path
    dur = probe(str(vid)).get("duration_s", 0.0) or 12.0
    offset_s = best_music_offset(str(aud), dur)
    tmp = vid.with_suffix(".mux.mp4")
    threads = max(1, settings().ffmpeg_threads)
    fade_out_at = max(0.0, dur - 1.0)
    vol = max(0.05, min(1.5, float(volume)))
    afilter = (
        f"[1:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
        f"loudnorm=I=-15.0:TP=-1.5:LRA=9,"
        f"volume={vol:.3f},afade=t=in:st=0:d=0.35,"
        f"afade=t=out:st={fade_out_at:.3f}:d=1.0,"
        "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
    )
    in_args = ["-stream_loop", "-1", *(["-ss", f"{offset_s:.2f}"] if offset_s >= 0.5 else []), "-i", str(aud)]
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(vid),
        *in_args,
        "-filter_complex", afilter,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart", "-shortest", "-threads", str(threads),
        str(tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
        tmp.replace(vid)
    elif tmp.exists():
        tmp.unlink(missing_ok=True)
    return str(vid)


def _build_cut_sfx_wav(
    out_wav: pathlib.Path,
    duration_s: float,
    cut_times: list[float],
) -> pathlib.Path | None:
    """Synthesize subtle tactile film-cut swish + warm low tap cues at visual cuts."""
    import math
    import random as _rnd
    import struct
    import wave

    sr = 44100
    n_total = max(sr, int(duration_s * sr))
    buf = [0.0] * n_total
    rng = _rnd.Random(42)

    for idx, ct in enumerate(cut_times):
        if ct < 0 or ct >= duration_s - 0.15:
            continue
        c_i = int(ct * sr)
        # Soft sub-thud (95Hz -> 48Hz pitch envelope) + airy whoosh across ~140ms
        win = int(0.16 * sr)
        start = max(0, c_i - int(0.06 * sr))
        end = min(n_total, start + win)
        amp = 0.22 if idx == 0 else 0.17
        last_n = 0.0
        for s in range(start, end):
            u = (s - start) / max(1, win)
            env = math.sin(u * math.pi) * (1.0 - 0.45 * u)
            freq = 92.0 - 44.0 * u
            sub = math.sin(2.0 * math.pi * freq * (u * 0.16)) * 0.72
            # One-pole low-passed noise swish
            raw_n = rng.uniform(-1.0, 1.0)
            last_n = last_n * 0.86 + raw_n * 0.14
            buf[s] += amp * env * (sub + last_n * 0.55)

    try:
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            raw_frames = bytearray()
            for v in buf:
                clamped = max(-0.92, min(0.92, v))
                iv = int(clamped * 32767)
                raw_frames += struct.pack("<hh", iv, iv)
            wf.writeframes(bytes(raw_frames))
        return out_wav
    except Exception:
        return None


def mix_voiceover_and_music(
    video_path: str,
    voiceover_path: str,
    music_path: str | None = None,
    *,
    music_volume: float = 0.20,
    cut_times: list[float] | None = None,
) -> str:
    """Master AI voiceover + subtle cut SFX + sidechain-ducked background music onto an MP4.

    Applies broadcast vocal shaping on speech (`highpass=85`, `lowpass=11000`,
    presence compression), sidechain-ducks ambient music beneath active speech,
    fades the resolve tail out smoothly, and normalizes to Instagram's `-14 LUFS`.
    """
    vid = pathlib.Path(video_path)
    vo = pathlib.Path(voiceover_path)
    if not vid.exists() or not vo.exists() or not ffmpeg_available():
        return video_path

    dur = probe(str(vid)).get("duration_s", 0.0) or probe(str(vo)).get("duration_s", 0.0) or 14.0
    has_bgm = bool(music_path and pathlib.Path(music_path).exists())
    bgm_offset = best_music_offset(str(music_path), dur) if has_bgm else 0.0
    sfx_p: pathlib.Path | None = None
    if cut_times:
        sfx_p = _build_cut_sfx_wav(vid.with_suffix(".sfx.wav"), dur, list(cut_times))

    tmp = vid.with_suffix(".vomix.mp4")
    threads = max(1, settings().ffmpeg_threads)
    fade_out_at = max(0.0, dur - 0.85)
    bgm_vol = max(0.18, min(0.45, float(music_volume)))

    cmd = [settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y", "-i", str(vid), "-i", str(vo)]
    idx_bgm = None
    idx_sfx = None
    next_idx = 2
    if has_bgm:
        cmd += ["-stream_loop", "-1", *(["-ss", f"{bgm_offset:.2f}"] if bgm_offset >= 0.5 else []), "-i", str(music_path)]
        idx_bgm = next_idx
        next_idx += 1
    if sfx_p and sfx_p.exists():
        cmd += ["-i", str(sfx_p)]
        idx_sfx = next_idx
        next_idx += 1

    # Broadcast voice-clarity shaping + vocal pocket carve on BGM so upbeat
    # hip-hop/afrobeat grooves smoothly while narration stays warm and intelligible.
    vo_chain = (
        f"[1:a]aresample=44100,"
        f"highpass=f=82,lowpass=f=12500,"
        f"equalizer=f=165:t=q:w=1.1:g=1.4,"
        f"equalizer=f=240:t=q:w=1.2:g=-1.6,"
        f"equalizer=f=3000:t=q:w=1.2:g=2.2,"
        f"equalizer=f=7500:t=q:w=0.9:g=1.5,"
        f"acompressor=threshold=-17dB:ratio=2.4:attack=12:release=180:makeup=2.2,"
        f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
        f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
    )
    mix_inputs: list[str] = ["[vo_mix]"]
    parts: list[str] = []
    if idx_bgm is not None:
        parts.append(f"{vo_chain},asplit=2[vo_mix][vo_sc]")
        parts.append(
            f"[{idx_bgm}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"highpass=f=45,"
            f"equalizer=f=95:t=q:w=0.9:g=1.5,"
            f"equalizer=f=1200:t=q:w=1.0:g=-2.5,"
            f"loudnorm=I=-15.0:TP=-1.5:LRA=9,"
            f"volume={bgm_vol:.3f},afade=t=in:st=0:d=0.25,"
            f"afade=t=out:st={fade_out_at:.3f}:d=0.80,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[bgm]"
        )
        parts.append("[bgm][vo_sc]sidechaincompress=threshold=0.025:ratio=2.4:attack=30:release=320[bgm_ducked]")
        mix_inputs.append("[bgm_ducked]")
    else:
        parts.append(f"{vo_chain}[vo_mix]")

    if idx_sfx is not None:
        parts.append(
            f"[{idx_sfx}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[sfx]"
        )
        mix_inputs.append("[sfx]")

    if len(mix_inputs) > 1:
        parts.append(
            f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0,"
            f"loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[aout]"
        )
    else:
        parts.append(f"{mix_inputs[0]}loudnorm=I={TARGET_LUFS}:TP={TRUE_PEAK}:LRA=11[aout]")

    afilter = ";".join(parts)

    cmd += [
        "-filter_complex", afilter,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart", "-shortest", "-threads", str(threads),
        str(tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if sfx_p and sfx_p.exists():
        sfx_p.unlink(missing_ok=True)
    if proc.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
        tmp.replace(vid)
    elif tmp.exists():
        tmp.unlink(missing_ok=True)
    return str(vid)
