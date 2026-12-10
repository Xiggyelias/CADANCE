"""Neural AI voiceover generator with real word-boundary synchronization.

Inspired by ClipForge's speech-first composition model:
  - Compelling per-chapter narration synthesized beat-by-beat so visuals cut
    at the exact moment the narrator finishes a thought
  - Real WordBoundary timestamps from Microsoft Edge Neural TTS (`edge-tts`),
    driving live synced word-highlight subtitles with zero ASR drift
  - Supports `[pause]` breath markers rendered as natural 280 ms pauses while
    stripping markers cleanly from visible subtitles
  - Optional OpenAI `/audio/speech` support when configured, with automatic
    fallback to free Edge Neural voices and disk SHA-256 caching
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Any

from ..config import settings
from ..db import log_event

PAUSE_RE = re.compile(r"\[pause\]", re.I)

# Flagship multilingual neural storytellers chosen for warm chest tone,
# authentic conversational flow, and zero metallic synth artifacting.
TOPIC_VOICES: dict[str, str] = {
    "skincare":    "en-US-AvaMultilingualNeural",
    "weight_loss": "en-US-AvaMultilingualNeural",
    "nutrition":   "en-US-EmmaMultilingualNeural",
    "fitness":     "en-US-BrianMultilingualNeural",
    "energy":      "en-US-AndrewMultilingualNeural",
    "wellbeing":   "en-US-AndrewMultilingualNeural",
    "general":     "en-US-AndrewMultilingualNeural",
}

_VOICE_FALLBACKS: dict[str, str] = {
    "en-US-AvaMultilingualNeural": "en-US-AvaNeural",
    "en-US-EmmaMultilingualNeural": "en-US-EmmaNeural",
    "en-US-BrianMultilingualNeural": "en-US-BrianNeural",
    "en-US-AndrewMultilingualNeural": "en-US-AndrewNeural",
}

# Natural pace. Every beat used to be pushed 7-10% faster than the voice's own
# speed, which is what made a finished Reel feel hurried: the words arrived
# before the idea in them had anywhere to go. Edge's neural voices already read
# at about 150 words a minute, which is faster than anybody explains something
# out loud, so there was nothing left to gain by pushing and a lot to lose.
DEFAULT_RATE = "+0%"

# Breath inside a beat, between phrases split on [pause].
PAUSE_GAP_S = 0.20

# A silent beat before the first word. Long enough to read a hook, short enough
# that nobody feels the film stall.
LEAD_IN_S = 0.8

# The pause between one idea finishing and the next starting. This was 0.10s --
# a tenth of a second, which is not a pause at all, it is a join. An instruction
# about somebody's sleep or their blood sugar needs a moment to be absorbed
# before the next claim arrives, and that moment is the whole difference between
# a film that teaches and one that recites.
BEAT_GAP_S = 0.48

# After the call to action. A quarter-second gave the viewer no time to act on
# "comment BLUEPRINT" before the loop restarted and the hook spoke over it.
END_TAIL_S = 0.95

# Scene by scene: a little lift to open, then easing off through the substance so
# the turn and the payoff land, then an unhurried invitation. The body beats sit
# slightly *under* natural pace on purpose -- they carry the part a viewer is
# meant to remember, and nothing about them is improved by speed.
_BEAT_PROSODY: tuple[tuple[str, str], ...] = (
    ("+1%", "+0Hz"),
    ("-1%", "-1Hz"),
    ("+0%", "+1Hz"),
    ("-1%", "+0Hz"),
)


@dataclass
class VoiceoverPlan:
    """Complete voiceover timeline returned to HyperFrames + FFmpeg mixer."""
    ok: bool = False
    audio_path: str = ""
    voice: str = ""
    provider: str = ""
    total_duration_s: float = 0.0
    scene_durations: list[float] = field(default_factory=list)
    word_events: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def strip_pause_marks(text: str) -> str:
    return re.sub(r"\s{2,}", " ", PAUSE_RE.sub("", text or "")).strip()


def enabled() -> bool:
    cfg = settings()
    return bool(getattr(cfg, "voiceover_enabled", True)) and str(
        getattr(cfg, "voiceover_provider", "auto")
    ).lower() != "off"


def health() -> dict[str, Any]:
    """Report voiceover configuration and available TTS engines without network calls."""
    import importlib.util

    cfg = settings()
    has_edge = importlib.util.find_spec("edge_tts") is not None
    has_openai = bool(str(getattr(cfg, "openai_api_key", "") or "").strip())
    prov = str(getattr(cfg, "voiceover_provider", "auto") or "auto").lower()
    active = enabled() and (
        (prov == "edge" and has_edge)
        or (prov == "openai" and has_openai)
        or (prov == "auto" and (has_edge or has_openai))
    )
    return {
        "enabled": enabled(),
        "provider": prov,
        "ready": active,
        "edge_tts": has_edge,
        "openai_tts": has_openai,
        "default_voice": pick_voice("general"),
    }


def pick_voice(topic: str = "general") -> str:
    cfg = settings()
    explicit = str(getattr(cfg, "voiceover_voice", "") or "").strip()
    if explicit:
        return explicit
    return TOPIC_VOICES.get(topic, TOPIC_VOICES["general"])


def _cache_dir() -> pathlib.Path:
    p = settings().media_path / ".tts_cache"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _ffprobe_duration(path: pathlib.Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not path.exists():
        return 0.0
    try:
        out = subprocess.check_output(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            text=True, timeout=15,
        )
        return max(0.0, float(out.strip() or 0.0))
    except Exception:
        return 0.0


def _synthesize_edge_chunk(
    text: str, *, voice: str, rate: str = DEFAULT_RATE, pitch: str = "+0Hz"
) -> tuple[pathlib.Path, list[dict[str, Any]], float]:
    """Synthesize one continuous spoken phrase cleanly via Edge Neural TTS + disk cache."""
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if not clean:
        raise ValueError("empty speech chunk")

    key = hashlib.sha256(
        json.dumps({"p": "edge", "v": voice, "r": rate, "pi": pitch, "t": clean}, sort_keys=True).encode()
    ).hexdigest()[:24]
    cdir = _cache_dir()
    mp3_p = cdir / f"{key}.mp3"
    meta_p = cdir / f"{key}.json"

    if mp3_p.exists() and mp3_p.stat().st_size > 200 and meta_p.exists():
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            dur = float(meta.get("duration") or 0) or _ffprobe_duration(mp3_p)
            if dur > 0.05:
                return mp3_p, list(meta.get("words") or []), dur
        except Exception:
            pass

    import edge_tts  # type: ignore

    async def _run() -> tuple[bytes, list[dict[str, Any]]]:
        comm = edge_tts.Communicate(clean, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
        buf = bytearray()
        words: list[dict[str, Any]] = []
        async for ch in comm.stream():
            if ch["type"] == "audio":
                buf.extend(ch["data"])
            elif ch["type"] == "WordBoundary":
                st = round(ch["offset"] / 1e7, 4)
                du = round(ch["duration"] / 1e7, 4)
                words.append({"text": str(ch["text"]), "start": st, "end": round(st + du, 4)})
        if not buf:
            raise RuntimeError("Edge TTS returned empty audio")
        return bytes(buf), words

    last_exc: Exception | None = None
    for _attempt in range(2):
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop and loop.is_running():
                # Run cleanly in isolated thread if invoked inside FastAPI async event loop
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    audio_bytes, words = ex.submit(lambda: asyncio.run(_run())).result(timeout=45)
            else:
                audio_bytes, words = asyncio.run(_run())
            mp3_p.write_bytes(audio_bytes)
            dur = _ffprobe_duration(mp3_p)
            if dur <= 0.05 and words:
                dur = float(words[-1]["end"]) + 0.15
            meta_p.write_text(
                json.dumps({"duration": dur, "words": words}, ensure_ascii=False),
                encoding="utf-8",
            )
            return mp3_p, words, dur
        except Exception as exc:
            last_exc = exc

    fb_voice = _VOICE_FALLBACKS.get(voice)
    if fb_voice and fb_voice != voice:
        return _synthesize_edge_chunk(text, voice=fb_voice, rate=rate, pitch=pitch)
    raise RuntimeError(f"Edge TTS failed: {last_exc}")


def _synthesize_openai_chunk(
    text: str, *, voice: str = "onyx", model: str = "tts-1"
) -> tuple[pathlib.Path, list[dict[str, Any]], float]:
    """Optional paid OpenAI TTS chunk when OPENAI_API_KEY & provider=openai are active."""
    import httpx

    cfg = settings()
    api_key = cfg.openai_api_key.strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not configured")
    clean = strip_pause_marks(text)
    key = hashlib.sha256(
        json.dumps({"p": "openai", "m": model, "v": voice, "t": clean}, sort_keys=True).encode()
    ).hexdigest()[:24]
    cdir = _cache_dir()
    mp3_p = cdir / f"{key}.mp3"
    meta_p = cdir / f"{key}.json"
    if mp3_p.exists() and meta_p.exists():
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        return mp3_p, list(meta.get("words") or []), float(meta["duration"])

    base = cfg.openai_base_url.rstrip("/")
    r = httpx.post(
        f"{base}/audio/speech",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"model": model, "voice": voice, "input": clean, "response_format": "mp3"},
        timeout=30.0,
    )
    r.raise_for_status()
    mp3_p.write_bytes(r.content)
    dur = _ffprobe_duration(mp3_p) or max(1.0, len(clean.split()) / 2.8)
    # Uniform word timing estimate when provider does not emit WordBoundary
    raw_words = clean.split()
    step = dur / max(1, len(raw_words))
    words = [
        {"text": w.strip(".,!?;:\"'—"), "start": round(i * step, 3), "end": round((i + 0.9) * step, 3)}
        for i, w in enumerate(raw_words)
    ]
    meta_p.write_text(json.dumps({"duration": dur, "words": words}), encoding="utf-8")
    return mp3_p, words, dur


def _synth_phrase(
    text: str, *, voice: str, provider: str, rate: str = DEFAULT_RATE, pitch: str = "+0Hz"
) -> tuple[pathlib.Path, list[dict[str, Any]], float]:
    if provider == "openai" and settings().openai_api_key.strip():
        try:
            return _synthesize_openai_chunk(text)
        except Exception:
            pass
    try:
        return _synthesize_edge_chunk(text, voice=voice, rate=rate, pitch=pitch)
    except Exception:
        return _synthesize_edge_chunk(text, voice=voice, rate=DEFAULT_RATE, pitch="+0Hz")


def synthesize_reel_voiceover(
    slides: list[dict[str, Any]],
    *,
    topic: str = "general",
    name: str = "reel",
    voice: str = "",
) -> VoiceoverPlan:
    """Synthesize compelling per-beat voiceover and stitch exact timeline gaps.

    Visual scene transitions in HyperFrames lock straight onto `scene_durations`,
    so the narrator always finishes each beat cleanly without cutoffs or rush.
    """
    if not enabled() or not slides:
        return VoiceoverPlan(ok=False)

    ffmpeg = settings().ffmpeg_bin
    if not (shutil.which(ffmpeg) or pathlib.Path(ffmpeg).exists()):
        return VoiceoverPlan(ok=False)

    provider = str(getattr(settings(), "voiceover_provider", "auto") or "auto").lower()
    chosen_voice = voice or pick_voice(topic)
    # Narrate every beat. Taking slides[:3] plus the CTA left the two beats that
    # introduce the book unspoken, and returned four scene durations for a
    # six-beat story -- which the renderer could not match, so it fell back to
    # its own pacing and the Reel came out at 22s instead of 60s.
    trimmed = [s for s in slides if s.get("type") != "cta"]
    cta_slides = [s for s in slides if s.get("type") == "cta"]
    trimmed = trimmed + cta_slides[-1:] if cta_slides else trimmed
    if not trimmed:
        trimmed = list(slides)

    # Synthesize each scene's sub-segments (split on `[pause]`) + measure timeline.
    # The voice used to begin on frame 0, so the Reel started talking before the
    # viewer had seen anything — it read as rushed, and the hook had no moment to
    # land before words competed with it. A short silent beat first costs well
    # under a second of a 15-second film and buys the opening frame.
    timeline_cursor = LEAD_IN_S
    segments_for_ffmpeg: list[tuple[pathlib.Path | None, float]] = [(None, LEAD_IN_S)]
    scene_durations: list[float] = []
    word_events: list[dict[str, Any]] = []

    try:
        for s_idx, slide in enumerate(trimmed):
            raw_value = slide.get("voiceover") if "voiceover" in slide else slide.get("text")
            raw_vo = str(raw_value or "").strip()
            if not raw_vo:
                # Fallback minimal silence so visual scene timing stays aligned
                scene_dur = 2.4
                segments_for_ffmpeg.append((None, scene_dur))
                # Scene 0 owns the lead-in, or the visual timeline runs short of
                # the audio by exactly that beat.
                scene_durations.append(scene_dur + (LEAD_IN_S if s_idx == 0 else 0.0))
                timeline_cursor += scene_dur
                continue

            parts = [p.strip() for p in PAUSE_RE.split(raw_vo) if p.strip()]
            scene_start = 0.0 if s_idx == 0 else timeline_cursor
            s_rate, s_pitch = _BEAT_PROSODY[min(s_idx, len(_BEAT_PROSODY) - 1)]
            for p_idx, phrase in enumerate(parts):
                p_pitch = s_pitch
                mp3_p, words, dur = _synth_phrase(
                    phrase, voice=chosen_voice, provider=provider, rate=s_rate, pitch=p_pitch,
                )
                segments_for_ffmpeg.append((mp3_p, dur))
                for w in words:
                    word_events.append({
                        "text": w["text"],
                        "start": round(timeline_cursor + float(w["start"]), 3),
                        "end": round(timeline_cursor + float(w["end"]), 3),
                        "scene": s_idx,
                    })
                timeline_cursor += dur
                if p_idx < len(parts) - 1:
                    segments_for_ffmpeg.append((None, PAUSE_GAP_S))
                    timeline_cursor += PAUSE_GAP_S

            # Tail breath between scenes or warm musical finish at the end
            gap = END_TAIL_S if s_idx == len(trimmed) - 1 else BEAT_GAP_S
            segments_for_ffmpeg.append((None, gap))
            timeline_cursor += gap

            # Enforce compact readable floor per beat
            actual_dur = round(timeline_cursor - scene_start, 3)
            if actual_dur < 1.9:
                pad = round(1.9 - actual_dur, 3)
                segments_for_ffmpeg.append((None, pad))
                timeline_cursor += pad
                actual_dur = 1.9
            scene_durations.append(actual_dur)

        # Stitch speech clips + exact silence pads via FFmpeg into one clean stereo WAV
        safe = re.sub(r"[^a-zA-Z0-9_-]", "", name or "reel")[:50] or "reel"
        out_wav = settings().media_path / f"{safe}_voice.wav"
        cmd: list[str] = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        f_parts: list[str] = []
        idx_map: list[str] = []

        for idx, (seg_path, seg_dur) in enumerate(segments_for_ffmpeg):
            if seg_path is not None:
                cmd += ["-i", str(seg_path)]
                f_parts.append(
                    f"[{idx}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
                )
            else:
                cmd += [
                    "-f", "lavfi", "-t", f"{seg_dur:.3f}",
                    "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                ]
                f_parts.append(
                    f"[{idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a{idx}]"
                )
            idx_map.append(f"[a{idx}]")

        concat_str = "".join(idx_map) + f"concat=n={len(idx_map)}:v=0:a=1[vo]"
        f_parts.append(concat_str)
        cmd += ["-filter_complex", ";".join(f_parts), "-map", "[vo]", str(out_wav)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if proc.returncode != 0 or not out_wav.exists():
            raise RuntimeError((proc.stderr or "")[-200:])

        real_total = _ffprobe_duration(out_wav) or round(sum(scene_durations), 3)
        # Absorb tiny codec framing delta into final scene duration so audio/video match cleanly
        if scene_durations and abs(real_total - sum(scene_durations)) > 0.02:
            delta = round(real_total - sum(scene_durations), 3)
            scene_durations[-1] = max(2.2, round(scene_durations[-1] + delta, 3))

        log_event(
            f"synthesized AI voiceover ({chosen_voice}, {real_total:.2f}s, {len(word_events)} words)",
            scope="render", voice=chosen_voice,
        )
        return VoiceoverPlan(
            ok=True,
            audio_path=str(out_wav),
            voice=chosen_voice,
            provider=("openai" if provider == "openai" else "edge"),
            total_duration_s=round(real_total, 3),
            scene_durations=scene_durations,
            word_events=word_events,
        )
    except Exception as exc:
        log_event(f"voiceover unavailable, continuing without speech: {exc}", level="warn", scope="render")
        return VoiceoverPlan(ok=False)
