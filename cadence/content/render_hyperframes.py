"""HyperFrames Full-Bleed Narrative Storytelling Reels & GIF Renderer.

Drives smooth edge-to-edge 9:16 visual storytelling matched frame-for-frame
to spoken AI narration (`WordBoundary` pause cues):
  - Opens on full-bleed contextual scene photography (`0a`)
  - Cuts onto the bottle close-up (`0b`) on the exact second narration mentions
    the glaze/detail, drawing perspective paper ink right onto the bottle label
  - Cuts cleanly at the speech pause onto the afternoon turn (`1`), drawing a
    frameless drift wave live as focus slips
  - Cuts to savory sunlit clarity (`2`) and closes with a 3D hardcover book
    swinging smoothly open (`3`), fading out bottom captions to avoid duplication
"""
from __future__ import annotations

import html as _html
import json
import os
import pathlib
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.parse
from typing import Any

import httpx

from ..config import settings
from ..db import log_event
from .anim_worlds import (
    TOPIC_PALETTES,
    build_story_scenes,
    pick_visual_palette,
    scene_broll_files,
)
from .brand import Brand

CREATIVE_ARCHETYPES = (
    "story_cinema",
    "paper_journal",
    "split_story",
    "blueprint_editorial",
    "kinetic_hook",
    "checklist_card",
    "myth_vs_truth",
    "data_pulse",
    "book_spotlight",
)

_ARCH_FAMILY: dict[str, str] = {
    "story_cinema": "story_cinema",
    "book_spotlight": "story_cinema",
    "data_pulse": "data_pulse",
    "kinetic_hook": "kinetic_poster",
    "checklist_card": "kinetic_poster",
    "blueprint_editorial": "paper_journal",
    "paper_journal": "paper_journal",
    "myth_vs_truth": "split_story",
    "split_story": "split_story",
}

SLIDE_S = 2.4
GIF_LOOP_SLIDE_S = 1.9
MAX_REEL_S = 16.5

# The longest the opening card will be held for the sake of reading it. Past
# this a hook is too long to be a hook, and the answer is a shorter line
# rather than a slower film.
READ_FLOOR_MAX_S = 5.0


class HyperFramesUnavailable(RuntimeError):
    """Raised when HyperFrames cannot take the job. Always caught by pipeline."""


def enabled() -> bool:
    cfg = settings()
    mode = cfg.hyperframes_mode.lower()
    if mode == "off":
        return False
    rb = cfg.render_backend.lower()
    if rb == "builtin":
        return False
    if rb == "hyperframes":
        return True
    if rb == "auto":
        return bool(cfg.hyperframes_url.strip()) or local_available()
    return False


def choose_archetype(
    slides: list[dict[str, Any]],
    *,
    hook_style: str = "plain",
    topic: str = "general",
    prefer_gif_loop: bool = False,
    seed: int | None = None,
) -> str:
    """Rotate genuinely distinct visual worlds (Cinema, Journal, Split, Poster, Spotlight)."""
    if prefer_gif_loop and len(slides) <= 3:
        return "book_spotlight" if any(s.get("type") == "cta" for s in slides) else "kinetic_hook"

    kinds = {str(s.get("label", "")).lower() for s in slides}
    stypes = {str(s.get("type", "")).lower() for s in slides}
    rot = int(seed) if seed is not None else 0

    if hook_style == "anticipation":
        return ("kinetic_hook", "data_pulse", "paper_journal")[rot % 3]
    if hook_style in ("myth", "contrast", "false_belief", "pattern_break") or "myth" in kinds:
        return ("myth_vs_truth", "story_cinema", "data_pulse")[rot % 3]
    if hook_style == "number" or "by the numbers" in kinds or any(
        re.search(r"\b\d+%|\b\d+\s?(?:days?|weeks?|mins?|hours?|pages?)", str(s.get("text", "")), re.I)
        for s in slides
    ):
        return ("checklist_card", "data_pulse")[rot % 2]
    if hook_style == "question":
        return ("kinetic_hook", "paper_journal", "story_cinema")[rot % 3]
    if hook_style in ("specificity", "time_anchor"):
        return ("story_cinema", "data_pulse", "paper_journal")[rot % 3]
    if hook_style == "identity":
        return ("story_cinema", "split_story", "kinetic_hook")[rot % 3]

    # Spread remaining Reels cleanly across all 5 distinct visual worlds
    pool = ("story_cinema", "paper_journal", "split_story", "kinetic_hook", "data_pulse")
    if seed is not None:
        return pool[rot % len(pool)]
    if "cta" in stypes and any(s.get("product") for s in slides):
        rng = random.Random(seed)
        return rng.choice(("book_spotlight", "checklist_card", "split_story", "data_pulse"))
    if len(slides) >= 4:
        return "paper_journal"
    return "story_cinema"


_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/Applications/Google Chrome.app/MacOS/Google Chrome",
)


def detect_browser_path() -> str:
    cfg = settings()
    if cfg.hyperframes_browser_path and pathlib.Path(cfg.hyperframes_browser_path).exists():
        return cfg.hyperframes_browser_path
    env_p = os.environ.get("HYPERFRAMES_BROWSER_PATH", "")
    if env_p and pathlib.Path(env_p).exists():
        return env_p
    for cand in _CHROME_CANDIDATES:
        if pathlib.Path(cand).exists():
            return cand
    return ""


def resolve_local_cli() -> list[str] | None:
    """Find a locally runnable HyperFrames CLI command, or None."""
    direct = shutil.which("hyperframes")
    if direct:
        return [direct]

    node = shutil.which("node")
    if node:
        roots: list[pathlib.Path] = []
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            roots.append(pathlib.Path(local_app) / "npm-cache" / "_npx")
        home = pathlib.Path.home()
        roots.append(home / ".npm" / "_npx")
        for r in roots:
            if not r.exists():
                continue
            for mjs in r.glob("*/node_modules/hyperframes/bin/hyperframes.mjs"):
                return [node, str(mjs)]
    return None


def local_available() -> bool:
    return bool(resolve_local_cli() and detect_browser_path())


_DANGLING_TAIL = frozenset({
    "a", "an", "and", "or", "but", "the", "to", "for", "of", "in", "on", "with",
    "when", "where", "while", "before", "after", "that", "which", "as", "by",
    "if", "your", "my", "our", "their", "its", "his", "her", "this", "these",
    "those", "is", "are", "was", "were", "can", "will", "could", "should",
    "would", "from", "into", "about", "so", "than", "unless", "until", "because",
    "without", "beyond", "against", "through",
    # Kept in step with story._DANGLING_TAIL, which has the note about why.
    "at", "per", "via", "upon", "around", "toward", "towards", "during",
    "within", "across", "among", "between", "onto", "despite", "including",
    "besides", "behind", "below", "above", "beneath", "under", "over", "near",
    "since", "whether", "whereas", "though",
})


def clean_phrase(text: str, max_words: int = 12) -> str:
    """Trim copy cleanly into complete prose without awkward word clips."""
    t = re.sub(r"\s+", " ", (text or "").replace("…", "...")).strip()
    if not t:
        return ""
    words = t.replace("...", "").split()
    if len(words) > max_words:
        words = words[:max_words]
        while len(words) > 3 and words[-1].lower().strip(",;:-") in _DANGLING_TAIL:
            words.pop()
        out = " ".join(words).rstrip(",;:-—")
        if not out.endswith((".", "!", "?")):
            out += "."
        return out
    while len(words) > 3 and words[-1].lower().strip(",;:-.") in _DANGLING_TAIL:
        words.pop()
    return " ".join(words).rstrip(",;:-—")


_clean_phrase = clean_phrase


def _scene_durations(
    slides: list[dict[str, Any]],
    *,
    gif_compact: bool = False,
    voice_durs: list[float] | None = None,
) -> list[float]:
    # Body copy is skimmed at roughly 4.2 words a second. The opening card is
    # not skimmed - it is 84px type that a stranger reads cold, at about 2.6
    # words a second, while deciding whether to stay. Sizing scene 0 on the
    # skim rate and then capping it at 3.8s gave a ten-word hook 3.2 seconds
    # of screen for a 4.4 second read, so the strongest openings - the ones
    # that run two clauses and turn - were cut off mid-sentence. That is the
    # "rushed" feeling: not the cutting, the reading.
    def _read_floor(text: str) -> float:
        n = max(1, len(str(text or "").split()))
        return min(READ_FLOOR_MAX_S, 0.6 + n / 2.6)

    if not gif_compact and voice_durs and len(voice_durs) == len(slides):
        # No read floor here, and it must stay that way. The voiceover is
        # synthesized before this runs - these durations come back off an audio
        # file that already exists - so the visual timeline is derived from the
        # voice, not the other way round. Stretching scene 0 to its reading
        # time would hold the opening card past its own narration and slide
        # every later scene's visuals behind its words. Nor is a floor needed:
        # a spoken hook takes about as long to say as an unspoken one takes to
        # read, so the card is already on screen for the length of the line.
        return [round(max(2.4, float(d)), 2) for d in voice_durs]

    durs: list[float] = []
    for i, s in enumerate(slides):
        words = max(1, len((str(s.get("text", "")) + " " + str(s.get("support", ""))).split()))
        if gif_compact:
            d = max(1.8, min(2.3, 1.0 + words * 0.08))
        else:
            base = 2.3 if i == 0 else 2.2
            d = max(base, min(3.8, 1.7 + words / 4.2))
            if i == 0:
                d = max(d, _read_floor(s.get("text", "")))
        durs.append(round(d, 2))
    cap = 8.8 if gif_compact else MAX_REEL_S
    total = sum(durs)
    if total > cap and total > 0:
        scale = cap / total
        durs = [round(max(2.0, d * scale), 2) for d in durs]
    return durs


def resolve_visual_cues(
    durs: list[float],
    word_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Derive exact visual cut & illustration timestamps synchronized to spoken pauses."""
    d0 = float(durs[0]) if len(durs) > 0 else 5.0
    d1 = float(durs[1]) if len(durs) > 1 else 6.0
    d2 = float(durs[2]) if len(durs) > 2 else 6.0
    s1 = round(d0, 3)
    s2 = round(s1 + d1, 3)
    s3 = round(s2 + d2, 3)

    t_turn = round(s1 + d1 * 0.50, 3)
    t_shift2 = round(s2 + d2 * 0.34, 3)

    words = list(word_events or [])
    sc1_words = [w for w in words if int(w.get("scene") or 0) == 1]
    if len(sc1_words) >= 2:
        best_gap = 0.0
        best_t = t_turn
        for a, b in zip(sc1_words, sc1_words[1:]):
            gap = float(b["start"]) - float(a["end"])
            if gap > best_gap:
                best_gap = gap
                best_t = float(a["end"]) + min(0.32, gap * 0.45)
        if best_gap >= 0.24:
            t_turn = round(max(s1 + 0.6, min(s2 - 0.8, best_t)), 3)

    sc2_words = [w for w in words if int(w.get("scene") or 0) == 2]
    if len(sc2_words) >= 2:
        best_gap = 0.0
        best_t = t_shift2
        for a, b in zip(sc2_words, sc2_words[1:]):
            gap = float(b["start"]) - float(a["end"])
            if gap > best_gap:
                best_gap = gap
                best_t = float(a["end"]) + min(0.25, gap * 0.45)
        if best_gap >= 0.24:
            t_shift2 = round(max(s2 + 0.5, min(s3 - 1.2, best_t)), 3)

    return {
        "s1": s1,
        "tTurn": t_turn,
        "s2": s2,
        "tShift2": t_shift2,
        "s3": s3,
        "cut_times": [0.02, s1, t_turn, s2, s3],
    }


def _group_karaoke_phrases(
    word_events: list[dict[str, Any]],
    group_size: int = 5,
    max_chars: int = 34,
) -> list[dict[str, Any]]:
    """Group WordBoundary timestamps into readable clauses.

    This used to emit one-to-three word bursts at 84px in the dead centre of
    the frame. That is the house style of every auto-generated Reel on the
    platform, and it costs twice: a viewer recognises it in well under a
    second and keeps scrolling, and the text that is left is not a sentence,
    it is a stutter - "staples", "ready", "page" - which carries no meaning on
    its own and so gives nobody a reason to stay for the next word.

    Grouping to a clause means the caption says something. It also means it
    changes about twice a second instead of five times, which is what stops
    the film feeling frantic.

    Covers every scene continuously from t=0.0 through the closing CTA, bridges
    tiny inter-word silences so text never blinks blank between beats, and keeps
    Phrase 0 punchy (>= 2 short words) so Frame 0 always reads cleanly.
    """
    cleaned = [w for w in (word_events or []) if str(w.get("text") or "").strip()]
    if not cleaned:
        return []

    phrases: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for w in cleaned:
        tok = str(w.get("text") or "").strip()
        prev = cur[-1] if cur else None
        gap = (float(w.get("start") or 0.0) - float(prev.get("end") or 0.0)) if prev else 0.0
        same_scene = (w.get("scene") == prev.get("scene")) if prev else True
        cur_txt = " ".join(str(x.get("text") or "").strip() for x in cur)
        cand_len = (len(cur_txt) + 1 + len(tok)) if cur else len(tok)

        # Keep opening Frame 0 readable: never isolate a 1-word starter <= 5 chars
        force_pair_first = (not phrases and len(cur) == 1 and len(cur_txt) <= 5 and gap < 0.45)

        if cur and not force_pair_first and (
            not same_scene
            or gap > 0.24
            or (len(cur) >= group_size and not (len(cur) < 3 and cand_len <= 12))
            or cand_len > max_chars
            or str(prev.get("text") or "").strip().endswith((".", "!", "?"))
        ):
            phrases.append({
                "start": float(cur[0].get("start") or 0.0),
                "end": float(cur[-1].get("end") or 0.0) + 0.12,
                "words": [{"t": str(x["text"]).strip(), "s": float(x["start"]), "e": float(x["end"])} for x in cur],
            })
            cur = []
        cur.append(w)

    if cur:
        phrases.append({
            "start": float(cur[0].get("start") or 0.0),
            "end": float(cur[-1].get("end") or 0.0) + 0.35,
            "words": [{"t": str(x["text"]).strip(), "s": float(x["start"]), "e": float(x["end"])} for x in cur],
        })

    if not phrases:
        return []

    # Anchor Frame 0 cleanly and bridge sub-0.65s inter-burst gaps to eliminate flicker
    phrases[0]["start"] = 0.0
    for idx in range(len(phrases) - 1):
        nxt_s = float(phrases[idx + 1]["start"])
        cur_e = float(phrases[idx]["end"])
        if nxt_s > cur_e and (nxt_s - cur_e) <= 0.65:
            phrases[idx]["end"] = round(nxt_s, 3)
        elif phrases[idx]["end"] > nxt_s:
            phrases[idx]["end"] = round(nxt_s, 3)
    return phrases


def _fallback_phrases_from_slides(
    slides: list[dict[str, Any]],
    durs: list[float],
) -> list[dict[str, Any]]:
    """Synthesize evenly timed 1-2 word editorial bursts when no TTS timing is supplied."""
    phrases: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, (s, dur) in enumerate(zip(slides, durs)):
        kind = str(s.get("type") or "").lower()
        kw = str(s.get("keyword") or "").strip().upper()
        raw = str(s.get("text") or "").strip()
        if kind == "cta" and kw:
            raw = f"Comment {kw} for the guide."
        tokens = [t for t in raw.split() if t]
        if not tokens:
            cursor += dur
            continue

        chunks: list[list[str]] = []
        cur: list[str] = []
        for tok in tokens:
            cur_s = " ".join(cur)
            if cur and (len(cur) >= 2 or len(cur_s) + 1 + len(tok) > 14):
                chunks.append(cur)
                cur = []
            cur.append(tok)
        if cur:
            chunks.append(cur)

        step_s = max(0.28, dur / max(1, len(chunks)))
        for ci, chunk in enumerate(chunks):
            st = round(cursor + ci * step_s, 3)
            en = round(cursor + (ci + 1) * step_s, 3)
            phrases.append({
                "start": st,
                "end": en,
                "words": [{"t": wd, "s": st, "e": en} for wd in chunk],
            })
        cursor += dur
    if phrases:
        phrases[0]["start"] = 0.0
        phrases[-1]["end"] = round(max(float(phrases[-1]["end"]), sum(durs) + 0.5), 3)
    return phrases


def _resolve_editorial_cuts(
    total_s: float,
    num_cuts: int = 8,
    phrases: list[dict[str, Any]] | None = None,
) -> list[float]:
    """Return *num_cuts* brisk photo-cut timestamps aligned cleanly to phrase beats."""
    cuts = [0.0]
    if num_cuts <= 1:
        return cuts
    phrase_starts = [float(p.get("start") or 0.0) for p in (phrases or []) if p.get("start") is not None]
    step = total_s / num_cuts
    for i in range(1, num_cuts):
        target = i * step
        best = target
        if phrase_starts:
            near = min(phrase_starts, key=lambda ps: abs(ps - target))
            if abs(near - target) <= step * 0.42 and near > cuts[-1] + 0.45 and near < total_s - 0.55:
                best = near
        cuts.append(round(best, 3))
    return cuts


# ── Unified DgIS-YrAkxf Editorial Multi-Cut Engine ───────────────────────────
_TIMELINE_ENGINE_JS = r"""
(function(){
  "use strict";
  function clamp01(v){ return v < 0 ? 0 : (v > 1 ? 1 : v); }
  function easeOutCubic(x){ return 1 - Math.pow(1 - clamp01(x), 3); }
  function seg(t, a, b){
    if (b <= a) return t >= a ? 1 : 0;
    return clamp01((t - a) / (b - a));
  }

  var stage = document.getElementById("stage");
  var family = stage.getAttribute("data-family") || "story_cinema";
  var totalDur = parseFloat(stage.getAttribute("data-duration") || "15") || 15;
  var cuts = [0];
  try {
    var rawM = stage.getAttribute("data-cuts");
    if (rawM) cuts = JSON.parse(rawM);
  } catch(_) {}
  if (!cuts.length) cuts = [0];

  var bgLayers = [];
  for (var bi = 0; bi < 12; bi++){
    var el = document.getElementById("bg-cut-" + bi);
    if (el) bgLayers.push(el);
  }
  var scenes = Array.prototype.slice.call(document.querySelectorAll(".scene"));
  var voDock = document.getElementById("vo-karaoke");
  var hookEl = document.getElementById("hook-card");
  var hookUntil = hookEl ? (parseFloat(hookEl.getAttribute("data-hook-until") || "0") || 0) : 0;
  var ctaEl = document.getElementById("cta-pill");
  var ctaFrom = ctaEl ? (parseFloat(ctaEl.getAttribute("data-cta-from") || "0") || 0) : 0;

  var phrases = [];
  var rawPhrases = document.getElementById("vo-phrases-data");
  if (rawPhrases) {
    try { phrases = JSON.parse(rawPhrases.textContent || "[]"); } catch(_) { phrases = []; }
  }

  var phaseOffset = (family === "kinetic_poster" || family === "data_pulse") ? 1 : 0;

  function renderEditorialCuts(gt){
    var n = bgLayers.length;
    if (!n) return;
    var activeIdx = 0;
    for (var i = 0; i < cuts.length && i < n; i++){
      if (gt >= cuts[i] - 0.01) activeIdx = i;
    }

    var XFADE = 0.07;
    for (var k = 0; k < n; k++){
      var layer = bgLayers[k];
      var kStart = cuts[k] !== undefined ? cuts[k] : (k * (totalDur / n));
      var kEnd = (k + 1 < cuts.length) ? cuts[k + 1] : totalDur;
      var inWin = (gt >= kStart - 0.02) && (gt <= kEnd + XFADE);
      if (!inWin && k !== activeIdx) {
        layer.style.opacity = "0";
        layer.style.zIndex = "1";
        continue;
      }

      var alpha = 1;
      if (k > 0) {
        alpha = easeOutCubic(seg(gt, kStart, kStart + XFADE));
      }
      if (k < n - 1 && gt > kEnd) {
        alpha = Math.min(alpha, 1 - easeOutCubic(seg(gt, kEnd, kEnd + XFADE)));
      }

      var p = seg(gt, kStart, Math.max(kStart + 0.4, kEnd));
      var mode = (k + phaseOffset) % 4;
      var scale = (mode % 2 === 0) ? (1.02 + 0.07 * p) : (1.09 - 0.06 * p);
      var tx = (mode === 0) ? (-10 * p) : (mode === 1) ? (10 * p) : (mode === 2) ? (8 - 14 * p) : (-8 + 14 * p);
      var ty = (mode % 2 === 0) ? (-8 * p) : (6 - 12 * p);

      // A clip layer is seeked, never played: the renderer drives time itself,
      // so a video running on its own clock desynchronises from the cut.
      var vid = layer.querySelector("video[data-clip]");
      if (vid) {
        var want = Math.max(0, gt - kStart);
        var vdur = Number(vid.duration);
        if (isFinite(vdur) && vdur > 0.1) want = want % vdur;
        if (Math.abs((Number(vid.currentTime) || 0) - want) > 0.03) {
          try { vid.currentTime = want; } catch (e) {}
        }
        if (!vid.paused) { try { vid.pause(); } catch (e) {} }
      }

      layer.style.opacity = clamp01(alpha).toFixed(4);
      layer.style.zIndex = String(10 + k + (k === activeIdx ? 10 : 0));
      layer.style.transform = "translate3d(" + tx.toFixed(1) + "px," + ty.toFixed(1) + "px,0) scale(" + scale.toFixed(4) + ")";
    }
  }

  function renderCaptions(gt){
    // The hook card owns the opening beat. Letting a caption burst render
    // underneath it is what put two words of voiceover on the cover frame.
    if (voDock && hookUntil > 0 && gt < hookUntil) {
      voDock.style.opacity = "0";
      return;
    }
    if (!voDock || !phrases.length) {
      if (voDock) voDock.style.opacity = "0";
      return;
    }
    var active = null;
    for (var i = 0; i < phrases.length; i++){
      if (gt >= phrases[i].start - 0.02 && gt <= phrases[i].end) {
        active = phrases[i];
        break;
      }
    }
    if (!active && gt >= phrases[phrases.length - 1].start) {
      active = phrases[phrases.length - 1];
    }
    if (!active) {
      voDock.style.opacity = "0";
      return;
    }

    var ws = active.words || [];
    var parts = [];
    for (var j = 0; j < ws.length; j++){
      var wd = String(ws[j].t || "").trim();
      if (wd) parts.push(wd);
    }
    var txt = parts.join(" ");
    var maxLenWord = parts.reduce(function(m, w){ return Math.max(m, w.length); }, 0);
    if (txt.length > 30 || maxLenWord >= 13) voDock.classList.add("vo-compact");
    else voDock.classList.remove("vo-compact");

    voDock.style.opacity = "1";
    voDock.textContent = txt;
  }

  function renderAt(t){
    var gt = ((t % totalDur) + totalDur) % totalDur;
    if (t >= totalDur) gt = totalDur;

    renderEditorialCuts(gt);
    for (var i = 0; i < scenes.length; i++){
      var sc = scenes[i];
      var sStart = parseFloat(sc.getAttribute("data-start") || "0");
      var sDur = parseFloat(sc.getAttribute("data-duration") || "4");
      var active = (gt >= sStart - 0.01 && gt <= sStart + sDur + 0.01);
      sc.style.opacity = active ? "1" : "0";
    }
    if (hookEl) {
      var fade = 0.3;
      var hv = (gt <= hookUntil - fade) ? 1
             : (gt >= hookUntil) ? 0
             : 1 - (gt - (hookUntil - fade)) / fade;
      hookEl.style.opacity = clamp01(hv).toFixed(3);
    }
    if (ctaEl) {
      // The call to action lives outside the <section> tracks, so it is this
      // function's job to time it. Fades in over the closing scene and stays.
      var cfade = 0.35;
      var cv = (gt <= ctaFrom) ? 0 : (gt - ctaFrom) / cfade;
      ctaEl.style.opacity = clamp01(cv).toFixed(3);
    }
    renderCaptions(gt);
  }

  var tl = {
    _t: 0,
    seek: function(t){ this._t = t; renderAt(t); },
    pause: function(){},
    duration: function(){ return totalDur; }
  };
  renderAt(0);
  window.__timelines = window.__timelines || {};
  window.__timelines[stage.getAttribute("data-composition-id")] = tl;

  // The renderer calls this after every seek and waits on it before it
  // captures the frame. HyperFrames' own runtime defines it; a hand-written
  // composition like this one has to define it itself, and until now did not
  // - so the seek-settle step did nothing and the capture landed while the
  // clip layers were still seeking. A seeking <video> has no current frame,
  // which is exactly why every cut past the opening one came out black while
  // the source clips measured bright on disk. Setting currentTime drops
  // readyState from 4 to 1 and raises .seeking; we wait for that to unwind,
  // then give the compositor two frames to actually paint it.
  window.__hfWaitForSeekCompletion = function(barrier){
    var opts = barrier || {};
    if (opts.videoFrames === false) return Promise.resolve();
    var timeoutMs = Number(opts.timeoutMs);
    if (!isFinite(timeoutMs) || timeoutMs <= 0) timeoutMs = 2000;
    var vids = Array.prototype.slice.call(
      document.querySelectorAll("video[data-clip]"));
    return Promise.all(vids.map(function(v){
      return new Promise(function(resolve){
        var done = false, timer = 0;
        function finish(){
          if (done) return;
          done = true;
          v.removeEventListener("seeked", finish);
          v.removeEventListener("error", finish);
          v.removeEventListener("loadeddata", finish);
          v.removeEventListener("canplay", finish);
          if (timer) clearTimeout(timer);
          resolve();
        }
        // Already parked on a decoded frame: nothing to wait for.
        if (!v.seeking && v.readyState >= 2) { resolve(); return; }
        // A clip that never decodes must not hang the whole render. The
        // still underneath it covers that case, so a timeout is a soft loss.
        timer = setTimeout(finish, timeoutMs);
        v.addEventListener("seeked", finish);
        v.addEventListener("error", finish);
        // Mid-render the browser can drop a clip's decoded data entirely,
        // which leaves it with nothing loaded and no seek outstanding - so
        // "seeked" would never arrive. Wait for the data instead, and nudge
        // a source that has gone idle back into loading.
        if (v.readyState < 2) {
          v.addEventListener("loadeddata", finish);
          v.addEventListener("canplay", finish);
          if (v.networkState === 0 || v.networkState === 3) {
            try { v.load(); } catch (e) {}
          }
        }
      });
    })).then(function(){
      return new Promise(function(r){
        if (typeof requestAnimationFrame !== "function") { r(); return; }
        requestAnimationFrame(function(){ requestAnimationFrame(r); });
      });
    });
  };
})();
"""


def build_composition(
    slides: list[dict[str, Any]],
    brand: Brand,
    topic: str,
    *,
    archetype: str = "",
    hook_style: str = "plain",
    fps: int = 24,
    gif_compact: bool = False,
    blog_url: str = "",
    voiceover_plan: Any | None = None,
    visual_seed: str = "",
) -> str:
    """Build unified DgIS-YrAkxf style full-bleed multi-cut HyperFrames composition."""
    seed_key = visual_seed or f"{topic}:{slides[0].get('text', '') if slides else ''}"
    pal = pick_visual_palette(topic, seed_key=seed_key)
    arch = archetype if archetype in CREATIVE_ARCHETYPES else choose_archetype(
        slides, hook_style=hook_style, topic=topic, prefer_gif_loop=gif_compact,
    )
    family = _ARCH_FAMILY.get(arch, "story_cinema")

    trimmed = list(slides[:3]) + ([slides[-1]] if len(slides) > 3 and slides[-1].get("type") == "cta" else [])
    if not trimmed:
        trimmed = slides

    vo_durs: list[float] | None = None
    vo_words: list[dict[str, Any]] = []
    if voiceover_plan is not None:
        if isinstance(voiceover_plan, dict) and voiceover_plan.get("ok"):
            vo_durs = voiceover_plan.get("scene_durations")
            vo_words = list(voiceover_plan.get("word_events") or [])
        elif getattr(voiceover_plan, "ok", False):
            vo_durs = getattr(voiceover_plan, "scene_durations", None)
            vo_words = list(getattr(voiceover_plan, "word_events", []) or [])

    durs = _scene_durations(trimmed, gif_compact=gif_compact, voice_durs=vo_durs)
    cues = resolve_visual_cues(durs, vo_words)
    cues_attr = _html.escape(json.dumps({k: cues[k] for k in ("s1", "tTurn", "s2", "tShift2", "s3")}), quote=True)
    total_s = round(max(4.0, sum(durs)), 2)

    phrases = _group_karaoke_phrases(vo_words) if vo_words else _fallback_phrases_from_slides(trimmed, durs)
    # Roughly one cut every two and a half seconds, rather than a flat eight.
    # Eight cuts across a thirteen second Reel is a new picture every 1.6s,
    # which never lets a shot mean anything - the viewer is shown a kitchen, a
    # desk and a gym before the first sentence finishes, so none of them
    # register and the film reads as stock footage shuffled to a timer. At
    # this spacing a shot is on screen long enough to be looked at.
    num_cuts = max(3, min(6, round(total_s / 2.5)))
    media_cuts = _resolve_editorial_cuts(total_s, num_cuts=num_cuts, phrases=phrases)
    cuts_attr = _html.escape(json.dumps(media_cuts), quote=True)
    phrases_json = _html.escape(json.dumps(phrases), quote=False)

    media_html, sections_html = build_story_scenes(
        family, topic=topic, pal=pal, slides=trimmed, durs=durs, num_cuts=num_cuts,
        blog_url=blog_url or getattr(brand, "blog_url", ""),
        visual_seed=visual_seed,
    )

    comp_id = f"cadence-{arch}"

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Cadence Editorial Reel — {comp_id}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{
    width: 1080px; height: 1920px; overflow: hidden;
    background: #0D0F12; color: #FFFFFF;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  #stage {{ position: relative; width: 1080px; height: 1920px; overflow: hidden; background: #0D0F12; }}

  .bg-wrap {{
    position: absolute; inset: 0; opacity: 0; pointer-events: none; overflow: hidden;
    will-change: transform, opacity;
  }}
  #bg-cut-0 {{ opacity: 1; z-index: 10; }}
  .bg-img {{
    width: 100%; height: 100%; object-fit: cover; display: block;
    filter: brightness(0.97) contrast(1.04) saturate(1.06);
  }}
  .editorial-scrim {{
    position: absolute; inset: 0; pointer-events: none;
    background: radial-gradient(ellipse 78% 28% at 50% 50%, rgba(0,0,0,0.34) 0%, rgba(0,0,0,0.12) 60%, rgba(0,0,0,0.00) 100%);
  }}

  .scene {{ position: absolute; inset: 0; opacity: 0; z-index: 20; pointer-events: none; }}

  /* Spoken captions, sitting in the lower third like a caption and not like a
     billboard. The old rule put 84px/800-weight text through the middle of
     every frame, which buried the footage behind the words and announced the
     Reel as machine-made before it had said anything. Down here the picture
     is the picture and the words support it, which is the arrangement every
     piece of film that people actually watch has used. */
  #vo-karaoke {{
    position: absolute;
    left: 96px; right: 96px; bottom: 430px;
    text-align: center; z-index: 65; pointer-events: none;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    font-size: 56px; font-weight: 700; line-height: 1.22; letter-spacing: -0.015em;
    color: #FFFFFF;
    /* One close shadow to hold it off bright footage, not three stacked
       glows. The triple shadow was doing the job a scrim should do. */
    text-shadow: 0 2px 10px rgba(0,0,0,0.70), 0 1px 3px rgba(0,0,0,0.85);
    opacity: 1;
    word-wrap: break-word;
  }}
  #vo-karaoke.vo-compact {{ font-size: 48px; line-height: 1.24; }}

  /* The opening hook. It owns frame 0 on its own: renderCaptions holds the
     karaoke dark until data-hook-until, so the hook and the word bursts never
     share the same pixels. Same optical weight as the captions, so the film
     still reads as one typographic system. */
  .story-hook {{
    position: absolute;
    left: 72px; right: 72px; top: 50%;
    transform: translateY(-50%);
    text-align: center; z-index: 68; pointer-events: none;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    font-size: 88px; font-weight: 800; line-height: 1.04; letter-spacing: -0.035em;
    color: #FFFFFF;
    text-shadow: 0 4px 22px rgba(0,0,0,0.78), 0 1px 5px rgba(0,0,0,0.94), 0 0 42px rgba(0,0,0,0.44);
    word-wrap: break-word;
  }}
  /* A clip has to fill the frame exactly as the still it replaces does. */
  /* A clip and the still it falls back to occupy the same box rather than
     stacking down the page, the clip on top. .bg-img is a plain block in the
     photograph-only case, so the positioning lives on these two classes. */
  .bg-still-under {{ position: absolute; inset: 0; z-index: 1; }}
  .bg-clip {{
    position: absolute; inset: 0; z-index: 2;
    object-fit: cover; width: 100%; height: 100%; display: block;
  }}

  .story-hook.hook-md {{ font-size: 72px; letter-spacing: -0.03em; }}
  .story-hook.hook-sm {{ font-size: 60px; letter-spacing: -0.025em; line-height: 1.08; }}
  .story-hook.hook-xs {{ font-size: 52px; letter-spacing: -0.02em; line-height: 1.12; }}
  .story-hook .hook-line {{ display: block; }}
  .story-hook .hook-line + .hook-line {{ opacity: 0.93; }}

  /* The closing call to action. The rewrite kept _cta_footer_html and the
     keyword that feeds it but dropped both the call site and this style, so
     Reels went out with no prompt to comment — which is what the whole
     comment-to-DM funnel waits on. Bottom-anchored, clear of the centred
     captions, and readable over bright photography without a slab. */
  .story-cta-pill {{
    /* Hidden until renderAt fades it in at the closing scene - it is no longer
       inside a <section>, so nothing else controls when it appears. */
    opacity: 0;
    position: absolute; left: 90px; right: 90px; bottom: 210px;
    z-index: 70; pointer-events: none; text-align: center;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    font-size: 44px; font-weight: 650; letter-spacing: -0.01em; line-height: 1.25;
    color: #FFFFFF;
    padding: 22px 34px; border-radius: 999px;
    background: rgba(12,10,8,0.58);
    border: 1px solid rgba(255,255,255,0.22);
    backdrop-filter: blur(7px);
    text-shadow: 0 2px 10px rgba(0,0,0,0.65);
  }}
  .story-cta-pill strong {{ font-weight: 800; }}
  /* The book the keyword leads to. Two thirds the size of the ask above it
     and a little way off white, so it reads as a label on the offer rather
     than a second call to action competing with the first. */
  .story-cta-book {{
    margin-top: 6px;
    font-size: 29px; font-weight: 600; letter-spacing: 0.01em;
    color: rgba(255,255,255,0.80);
  }}
</style>
</head>
<body>
  <div id="stage" data-composition-id="{comp_id}" data-topic="{_html.escape(topic)}"
       data-family="{family}" data-cues="{cues_attr}" data-cuts="{cuts_attr}"
       data-start="0" data-duration="{total_s:.2f}"
       data-width="1080" data-height="1920" data-fps="{int(fps)}">
    {media_html}
    {sections_html}
    <div id="vo-karaoke" data-layout-ignore></div>
    <script id="vo-phrases-data" type="application/json">{phrases_json}</script>
  </div>
  <script>{_TIMELINE_ENGINE_JS}</script>
</body>
</html>"""


def _render_via_sidecar(html: str, name: str, *, fmt: str, fps: int,
                        gif_loop: int = 0, timeout_s: float = 900.0) -> str:
    url = settings().hyperframes_url.rstrip("/")
    if not url:
        raise HyperFramesUnavailable("HYPERFRAMES_URL is not set")

    try:
        with httpx.Client(timeout=timeout_s) as c:
            r = c.post(
                f"{url}/render",
                json={"html": html, "name": name, "format": fmt, "fps": fps, "gifLoop": gif_loop},
            )
            r.raise_for_status()
    except Exception as exc:
        raise HyperFramesUnavailable(f"HyperFrames sidecar failed: {exc}") from exc

    try:
        out = r.json()["output"]
    except (ValueError, KeyError) as exc:
        raise HyperFramesUnavailable("sidecar returned no output path") from exc
    return str(out)


def _render_via_local_cli(html: str, name: str, *, fmt: str, fps: int,
                          gif_loop: int = 0, timeout_s: float = 420.0) -> str:
    cli = resolve_local_cli()
    browser = detect_browser_path()
    if not cli or not browser:
        raise HyperFramesUnavailable("local HyperFrames CLI or Chrome/Edge binary not found")

    out_dir = settings().media_path
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9_-]", "", name or f"hf_{int(time.time())}")[:60] or "cadence_hf"
    out_file = out_dir / f"{safe}.{fmt}"

    with tempfile.TemporaryDirectory(prefix="cadence-hf-", ignore_cleanup_errors=True) as tmp:
        work = pathlib.Path(tmp)
        (work / "index.html").write_text(html, encoding="utf-8")

        # Stage every clip the composition asks for beside the page it is
        # asked from. HyperFrames serves this directory, so `clips/x.mp4` is
        # same-origin and loads; an absolute file:// URL from the same served
        # page does not, and fails without raising anything we could see.
        staged = 0
        for ref in sorted(set(re.findall(
                r'src="clips/([^"]+)"', html))):
            name_only = urllib.parse.unquote(ref)
            source = settings().media_path / name_only
            if not source.exists():
                continue
            target = work / "clips" / name_only
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(source, target)
                staged += 1
            except OSError:
                continue
        if staged:
            log_event(f"staged {staged} clip(s) for the renderer",
                      scope="render", level="debug")

        # Set CADENCE_RENDER_DEBUG_DIR to keep a copy of exactly what the
        # renderer was handed. The work directory is a temp tree that goes
        # away on return, which makes a bad frame impossible to chase.
        debug_dir = os.environ.get("CADENCE_RENDER_DEBUG_DIR", "").strip()
        if debug_dir:
            try:
                dbg = pathlib.Path(debug_dir) / safe
                shutil.rmtree(dbg, ignore_errors=True)
                shutil.copytree(work, dbg)
            except OSError:
                pass

        args = [
            *cli, "render", str(work),
            "--output", str(out_file),
            "--format", fmt,
            "--fps", str(fps),
            "--workers", "1",
            "--low-memory-mode",
            "--no-browser-gpu",
            "--quiet",
        ]
        if fmt == "gif":
            args += ["--gif-loop", str(gif_loop)]

        env = {
            **os.environ,
            "HYPERFRAMES_BROWSER_PATH": browser,
            "PUPPETEER_EXECUTABLE_PATH": browser,
            "HYPERFRAMES_TELEMETRY": "0",
        }
        try:
            proc = subprocess.run(
                args, cwd=str(work), env=env,
                capture_output=True, text=True, timeout=timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise HyperFramesUnavailable("local HyperFrames CLI timed out") from exc

        if proc.returncode != 0 or not out_file.exists():
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-8:]
            raise HyperFramesUnavailable("local HyperFrames render failed: " + " | ".join(tail))

    return str(out_file)


def render(
    slides: list[dict[str, Any]],
    brand: Brand,
    topic: str,
    *,
    name: str = "",
    timeout_s: float = 900.0,
    output_format: str = "mp4",
    archetype: str = "",
    hook_style: str = "plain",
    fps: int | None = None,
    gif_loop: int = 0,
    voiceover_plan: Any | None = None,
) -> str:
    """Render via sidecar or local HyperFrames CLI. Raises HyperFramesUnavailable on failure."""
    fmt = "gif" if str(output_format).lower() == "gif" else "mp4"
    effective_fps = fps or (15 if fmt == "gif" else 24)
    composition = build_composition(
        slides, brand, topic,
        archetype=archetype, hook_style=hook_style,
        fps=effective_fps, gif_compact=(fmt == "gif"),
        blog_url=getattr(brand, "blog_url", ""),
        voiceover_plan=voiceover_plan,
        visual_seed=name,
    )

    mode = settings().hyperframes_mode.lower()
    has_sidecar = bool(settings().hyperframes_url.strip())

    if mode == "off":
        raise HyperFramesUnavailable("CADENCE_HYPERFRAMES_MODE=off")

    out = ""
    if mode in ("sidecar", "auto") and has_sidecar:
        try:
            out = _render_via_sidecar(
                composition, name, fmt=fmt, fps=effective_fps,
                gif_loop=gif_loop, timeout_s=timeout_s,
            )
        except HyperFramesUnavailable:
            if mode == "sidecar" or not local_available():
                raise
    if not out:
        if mode in ("local", "auto") and local_available():
            out = _render_via_local_cli(
                composition, name, fmt=fmt, fps=effective_fps,
                gif_loop=gif_loop, timeout_s=min(timeout_s, 420.0),
            )
        else:
            raise HyperFramesUnavailable("neither HYPERFRAMES_URL nor local CLI+Chrome available")

    log_event(
        f"hyperframes rendered {name} ({fmt})",
        scope="render", backend="hyperframes", format=fmt,
        archetype=archetype or choose_archetype(slides, hook_style=hook_style, topic=topic),
    )
    return out


def health() -> dict[str, Any]:
    url = settings().hyperframes_url.rstrip("/")
    loc = local_available()
    info: dict[str, Any] = {
        "configured": bool(url or loc),
        "local_cli": bool(resolve_local_cli()),
        "browser": detect_browser_path(),
        "local_ready": loc,
    }
    if not url:
        info["reachable"] = loc
        return info
    try:
        with httpx.Client(timeout=5.0) as c:
            r = c.get(f"{url}/health")
        return {**info, "reachable": r.status_code == 200 or loc, "sidecar": r.json()}
    except Exception as exc:
        return {**info, "reachable": loc, "error": str(exc)[:120]}
