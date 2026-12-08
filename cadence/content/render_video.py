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

import pathlib
import random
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


def mux_audio(video_path: str, audio_path: str, *, volume: float = 0.55) -> str:
    """Mux a stereo ambient or licensed local audio track into an existing MP4."""
    vid = pathlib.Path(video_path)
    aud = pathlib.Path(audio_path)
    if not vid.exists() or not aud.exists() or not ffmpeg_available():
        return video_path
    dur = probe(str(vid)).get("duration_s", 0.0) or 12.0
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
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(vid),
        "-stream_loop", "-1", "-i", str(aud),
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
    sfx_p: pathlib.Path | None = None
    if cut_times:
        sfx_p = _build_cut_sfx_wav(vid.with_suffix(".sfx.wav"), dur, list(cut_times))

    tmp = vid.with_suffix(".vomix.mp4")
    threads = max(1, settings().ffmpeg_threads)
    fade_out_at = max(0.0, dur - 0.85)
    bgm_vol = max(0.14, min(0.45, float(music_volume)))

    cmd = [settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y", "-i", str(vid), "-i", str(vo)]
    idx_bgm = None
    idx_sfx = None
    next_idx = 2
    if has_bgm:
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]
        idx_bgm = next_idx
        next_idx += 1
    if sfx_p and sfx_p.exists():
        cmd += ["-i", str(sfx_p)]
        idx_sfx = next_idx
        next_idx += 1

    vo_chain = (
        f"[1:a]aresample=44100,"
        f"highpass=f=85,lowpass=f=11000,"
        f"acompressor=threshold=-16dB:ratio=2.8:attack=15:release=220:makeup=2,"
        f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
        f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
    )
    mix_inputs: list[str] = ["[vo_mix]"]
    parts: list[str] = []
    if idx_bgm is not None:
        parts.append(f"{vo_chain},asplit=2[vo_mix][vo_sc]")
        parts.append(
            f"[{idx_bgm}:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"loudnorm=I=-15.0:TP=-1.5:LRA=9,"
            f"volume={bgm_vol:.3f},afade=t=in:st=0:d=0.25,"
            f"afade=t=out:st={fade_out_at:.3f}:d=0.80,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[bgm]"
        )
        # Deeper, slower-releasing duck now that the bed has a real level.
        # Ratio 3 against a bed already faded to a whisper did nothing you
        # could hear; against an audible bed it has to actually carve a hole
        # for the voice. The slower release lets the music come back up
        # between phrases rather than pumping on every syllable, which is the
        # difference between a mix and a machine riding a fader.
        parts.append(
            "[bgm][vo_sc]sidechaincompress="
            "threshold=0.016:ratio=9:attack=18:release=420:makeup=1[bgm_ducked]")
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


# ── render proxies: clips a browser can actually seek ───────────────────────
# Cuts land every two and a half to three seconds, so seven covers the
# longest one a Reel can produce with margin. Past the end the composition
# wraps with a modulo, which would show the clip restarting mid-cut.
PROXY_MAX_S = 7.0
# Full phone resolution. These were briefly 720x1280 while the later cuts
# were rendering black and decode pressure looked like the cause; the real
# fault was the renderer capturing mid-seek (see __hfWaitForSeekCompletion
# in render_hyperframes), and shrinking them only made it worse. Every frame
# of an all-intra proxy is a keyframe, so these files are large for their
# length - that is the point, it is what makes them seekable.
PROXY_W, PROXY_H = 1080, 1920


def make_seek_proxy(src: str | pathlib.Path, dst_dir: str | pathlib.Path) -> str:
    """Return an all-intra, phone-shaped copy of *src*, building it if needed.

    Stock clips arrive as 1080p landscape H.264 at four or five megabits with
    keyframes seconds apart. The composition seeks a clip rather than playing
    it - the renderer owns the clock - and seeking into a file like that means
    fetching the previous keyframe and decoding forward to the wanted frame,
    every frame. The decode never finishes before the capture, so the layer
    paints black and the finished Reel is a caption over nothing. That is not
    a buffering race to be waited out; it is the wrong file.

    An all-intra proxy (`-g 1`) has a keyframe at every frame, so a seek is a
    single decode and lands immediately. Cropped to 9:16 here too, so the
    browser is not also rescaling 1920x1080 on every paint.
    """
    src_p, out_dir = pathlib.Path(src), pathlib.Path(dst_dir)
    if not src_p.exists() or not ffmpeg_available():
        return ""
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{src_p.stem}.proxy.mp4"
    if dst.exists() and dst.stat().st_size > 1000 and dst.stat().st_mtime >= src_p.stat().st_mtime:
        return str(dst)

    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-t", f"{PROXY_MAX_S:.2f}", "-i", str(src_p),
        "-vf", (f"scale={PROXY_W}:{PROXY_H}:force_original_aspect_ratio=increase,"
                f"crop={PROXY_W}:{PROXY_H},fps=24"),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "27",
        "-g", "1", "-keyint_min", "1", "-sc_threshold", "0",
        "-pix_fmt", "yuv420p", "-an",
        "-threads", str(max(1, settings().ffmpeg_threads)), str(dst),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0 or not dst.exists() or dst.stat().st_size < 1000:
        dst.unlink(missing_ok=True)
        return ""
    return str(dst)


# Below this the footage is too dark to read a caption against, let alone to
# stop a thumb. Stock libraries are full of moody low-key clips that look
# considered in a grid of thumbnails and arrive as a muddy rectangle on a
# phone at arm's length. The stills the system draws from sit around 78-87,
# and render_image already lifts a dark photograph to a floor rather than
# shipping it; a clip cannot be lifted without washing out, so it is simply
# passed over and the photograph takes that cut instead.
CLIP_LUMA_FLOOR = 42.0


def clip_mean_luma(path: str | pathlib.Path) -> float:
    """Mean brightness of a clip, 0-255, or -1.0 when it cannot be measured.

    Cached in a sidecar beside the proxy: this shells out to ffmpeg, and a
    Reel asks about the same handful of clips over and over.
    """
    p = pathlib.Path(path)
    if not p.exists() or not ffmpeg_available():
        return -1.0
    side = p.with_suffix(p.suffix + ".luma")
    try:
        if side.exists() and side.stat().st_mtime >= p.stat().st_mtime:
            return float(side.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        pass

    # A handful of 32x32 greyscale frames spread across the clip: enough to
    # tell dim footage from a merely dark opening shot, and nearly free.
    cmd = [
        settings().ffmpeg_bin, "-hide_banner", "-loglevel", "error",
        "-i", str(p),
        "-vf", "fps=2,scale=32:32,format=gray",
        "-frames:v", "12", "-f", "rawvideo", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return -1.0
    raw = proc.stdout or b""
    if proc.returncode != 0 or not raw:
        return -1.0
    value = sum(raw) / len(raw)
    try:
        side.write_text(f"{value:.2f}", encoding="utf-8")
    except OSError:
        pass
    return value
