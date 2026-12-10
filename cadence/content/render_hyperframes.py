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
# Only the no-voiceover fallback path is capped here; with narration the scene
# lengths come from the spoken audio. A Reddit-style story runs ~90s and may
# run longer; this ceiling only stops a runaway.
MAX_REEL_S = 130.0
# Concurrent <video> elements a headless Chrome render paints reliably.
MAX_VIDEO_CUTS = 12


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
    if not gif_compact and voice_durs and len(voice_durs) == len(slides):
        return [round(max(2.4, float(d)), 2) for d in voice_durs]

    durs: list[float] = []
    for i, s in enumerate(slides):
        # Pace on what is spoken, falling back to the on-screen line. These were
        # the same length when a beat was one tip card; in a story beat the
        # narration is a paragraph and the on-screen line is a few words, so
        # pacing on the caption alone produced a 13-second "60-second" Reel.
        spoken = str(s.get("voiceover") or "").replace("[pause]", " ").strip()
        copy = (str(s.get("text", "")) + " " + str(s.get("support", ""))).strip()
        words = max(1, len((spoken or copy).split()))
        if gif_compact:
            d = max(1.8, min(2.3, 1.0 + words * 0.08))
        else:
            base = 2.3 if i == 0 else 2.2
            # A story beat runs to 40 words now. The old 3.8s ceiling was built
            # for one-line tip cards and silently crushes a narrated paragraph.
            d = max(base, min(14.0, 1.7 + words / 2.6))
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
    group_size: int = 2,
    max_chars: int = 14,
) -> list[dict[str, Any]]:
    """Group WordBoundary timestamps into DgIS-YrAkxf style 1-3 word centered bursts.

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

    # Anchor Frame 0 cleanly and bridge scene-boundary pauses up to 1.45s so captions never drop out mid-story
    phrases[0]["start"] = 0.0
    for idx in range(len(phrases) - 1):
        nxt_s = float(phrases[idx + 1]["start"])
        cur_e = float(phrases[idx]["end"])
        if nxt_s > cur_e and (nxt_s - cur_e) <= 1.45:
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


# ── Unified DgIS-YrAkxf Editorial Multi-Cut + Video Engine ───────────────────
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
  var mainKw = (stage.getAttribute("data-keyword") || "").trim().toUpperCase();
  var cuts = [0];
  try {
    var rawM = stage.getAttribute("data-cuts");
    if (rawM) cuts = JSON.parse(rawM);
  } catch(_) {}
  if (!cuts.length) cuts = [0];

  // Collect every cut layer the composition emitted. This used to stop at a
  // hardcoded 12, which matched the old eight-cut Reels. A story Reel builds
  // about twenty, so layers 12 and up were never collected and never driven:
  // they kept their CSS opacity of 0, activeIdx could not climb past the last
  // collected layer, and the picture froze there for the rest of the film --
  // from roughly 45s of an 83-second Reel.
  var bgLayers = [];
  for (var bi = 0; ; bi++){
    var el = document.getElementById("bg-cut-" + bi);
    if (!el) break;
    bgLayers.push(el);
  }
  var scenes = Array.prototype.slice.call(document.querySelectorAll(".scene"));
  var voDock = document.getElementById("vo-karaoke");
  var hookEl = document.getElementById("hook-card");
  var hookUntil = hookEl ? (parseFloat(hookEl.getAttribute("data-hook-until") || "0") || 0) : 0;
  var cutFxEl = document.getElementById("cut-fx");
  var ctaEl = document.getElementById("cta-pill");
  var ctaStart = 0;
  if (ctaEl && ctaEl.parentElement) {
    ctaStart = parseFloat(ctaEl.parentElement.getAttribute("data-start") || "0") || 0;
  }

  var phrases = [];
  var rawPhrases = document.getElementById("vo-phrases-data");
  if (rawPhrases) {
    try { phrases = JSON.parse(rawPhrases.textContent || "[]"); } catch(_) { phrases = []; }
  }

  var phaseOffset = (family === "kinetic_poster" || family === "data_pulse") ? 1 : 0;
  var HI_WORDS = {
    STOP:1, NEVER:1, REAL:1, SECRET:1, FIX:1, DROP:1, SHIFT:1, RESET:1,
    GUIDE:1, COMMENT:1, BOOK:1, HABIT:1, SLEEP:1, ENERGY:1, SKIN:1,
    PROTEIN:1, WATER:1, MORNING:1, TRUTH:1, MYTH:1, PROOF:1
  };
  var lastPhraseKey = "";

  function isAccentWord(tok){
    var clean = String(tok || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (!clean) return false;
    if (/^\d+/.test(clean)) return true;
    if (mainKw && clean === mainKw) return true;
    return !!HI_WORDS[clean];
  }

  function renderEditorialCuts(gt){
    var n = bgLayers.length;
    if (!n) return;
    var activeIdx = 0;
    for (var i = 0; i < cuts.length && i < n; i++){
      if (gt >= cuts[i] - 0.01) activeIdx = i;
    }

    var XFADE = 0.08;
    for (var k = 0; k < n; k++){
      var layer = bgLayers[k];
      var isVideo = layer.tagName === "VIDEO";
      var kStart = cuts[k] !== undefined ? cuts[k] : (k * (totalDur / n));
      var kEnd = (k + 1 < cuts.length) ? cuts[k + 1] : totalDur;
      var inWin = (gt >= kStart - 0.02) && (gt <= kEnd + XFADE);
      if (!inWin && k !== activeIdx) {
        layer.style.opacity = "0";
        layer.style.zIndex = "2";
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
      var scale = isVideo
        ? (mode % 2 === 0 ? (1.01 + 0.04 * p) : (1.05 - 0.03 * p))
        : (mode % 2 === 0 ? (1.02 + 0.07 * p) : (1.09 - 0.06 * p));
      var tx = isVideo
        ? ((mode % 2 === 0 ? -5 : 5) * p)
        : ((mode === 0) ? (-10 * p) : (mode === 1) ? (10 * p) : (mode === 2) ? (8 - 14 * p) : (-8 + 14 * p));
      var ty = isVideo
        ? ((mode % 2 === 0 ? -4 : 4) * p)
        : ((mode % 2 === 0) ? (-8 * p) : (6 - 12 * p));

      layer.style.opacity = clamp01(alpha).toFixed(4);
      // Only the active cut and its crossfade neighbours are ever on screen
      // together, so stack them relative to the active one inside a tight band.
      // This used to be the absolute cut index (10 + k + 10), which stayed
      // under .scene's z-index of 30 only while a Reel had eight cuts. At
      // twenty it reached 39, so the background painted over the scene layer --
      // and the CTA pill with the book and cover lives in that layer. The last
      // cut never fades out by design, so it covered the purchase frame for
      // the whole close of the Reel.
      var rel = k - activeIdx;
      if (rel < -2) rel = -2; else if (rel > 2) rel = 2;
      layer.style.zIndex = String(12 + rel + (k === activeIdx ? 5 : 0));
      layer.style.transform = "translate3d(" + tx.toFixed(1) + "px," + ty.toFixed(1) + "px,0) scale(" + scale.toFixed(4) + ")";
    }

    if (cutFxEl) {
      var fxOp = 0;
      var fxBg = "transparent";
      for (var m = 1; m < cuts.length; m++){
        var cT = cuts[m];
        var dt = gt - cT;
        if (dt >= 0 && dt <= 0.16) {
          var env = dt < 0.04 ? (dt / 0.04) : (1 - (dt - 0.04) / 0.12);
          if (m % 2 === 1) {
            var sweep = Math.round(dt * 600);
            fxOp = 0.24 * clamp01(env);
            fxBg = "linear-gradient(108deg, rgba(255,244,214,0) " + Math.max(0, sweep - 24) + "%, rgba(255,244,214,0.65) " + sweep + "%, rgba(255,244,214,0) " + Math.min(100, sweep + 24) + "%)";
          } else {
            fxOp = 0.22 * clamp01(env);
            fxBg = "rgba(10,12,16,1)";
          }
          break;
        }
      }
      cutFxEl.style.opacity = clamp01(fxOp).toFixed(3);
      cutFxEl.style.background = fxBg;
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
    var key = active.start + ":" + txt;
    if (key !== lastPhraseKey) {
      lastPhraseKey = key;
      var maxLenWord = parts.reduce(function(m, w){ return Math.max(m, w.length); }, 0);
      if (txt.length > 13 || maxLenWord >= 10) voDock.classList.add("vo-compact");
      else voDock.classList.remove("vo-compact");

      voDock.textContent = "";
      for (var pIdx = 0; pIdx < parts.length; pIdx++){
        if (pIdx > 0) voDock.appendChild(document.createTextNode(" "));
        var tok = parts[pIdx];
        if (isAccentWord(tok)) {
          var sp = document.createElement("span");
          sp.className = "kw-hi";
          sp.textContent = tok;
          voDock.appendChild(sp);
        } else {
          voDock.appendChild(document.createTextNode(tok));
        }
      }
    }

    var popT = seg(gt, active.start, active.start + 0.08);
    var popScale = 1.07 - 0.07 * easeOutCubic(popT);
    voDock.style.opacity = "1";
    voDock.style.transform = "translateY(-50%) scale(" + popScale.toFixed(4) + ")";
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
      var fade = 0.28;
      var hv = (gt <= hookUntil - fade) ? 1
             : (gt >= hookUntil) ? 0
             : 1 - (gt - (hookUntil - fade)) / fade;
      var hIn = easeOutCubic(seg(gt, 0, 0.24));
      var hScale = 1.035 - 0.035 * hIn;
      var hLift = (gt > hookUntil - fade) ? (-14 * seg(gt, hookUntil - fade, hookUntil)) : 0;
      hookEl.style.opacity = clamp01(hv).toFixed(3);
      hookEl.style.transform = "translate3d(0, calc(-50% + " + hLift.toFixed(1) + "px), 0) scale(" + hScale.toFixed(4) + ")";
    }
    if (ctaEl) {
      var cProg = easeOutCubic(seg(gt, ctaStart, ctaStart + 0.34));
      var cY = 26 * (1 - cProg);
      ctaEl.style.opacity = clamp01(cProg).toFixed(3);
      ctaEl.style.transform = "translate3d(0, " + cY.toFixed(1) + "px, 0)";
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
})();
"""


_TOPIC_GRADES: dict[str, tuple[str, str]] = {
    "nutrition":   ("brightness(1.02) contrast(1.04) saturate(1.12)", "brightness(1.01) contrast(1.04) saturate(1.10)"),
    "skincare":    ("brightness(1.03) contrast(1.03) saturate(1.10)", "brightness(1.02) contrast(1.03) saturate(1.08)"),
    "wellbeing":   ("brightness(1.01) contrast(1.04) saturate(1.08) sepia(0.03)", "brightness(1.00) contrast(1.04) saturate(1.07) sepia(0.03)"),
    "fitness":     ("brightness(0.99) contrast(1.10) saturate(1.09)", "brightness(0.98) contrast(1.09) saturate(1.08)"),
    "energy":      ("brightness(1.00) contrast(1.09) saturate(1.10)", "brightness(0.99) contrast(1.08) saturate(1.09)"),
    "weight_loss": ("brightness(1.01) contrast(1.05) saturate(1.09) sepia(0.03)", "brightness(1.00) contrast(1.05) saturate(1.08)"),
    "general":     ("brightness(1.00) contrast(1.05) saturate(1.08)", "brightness(0.99) contrast(1.05) saturate(1.07)"),
}


def inspect_rendered_frames(video_path: str) -> dict[str, Any]:
    """Quick OpenMontage-style visual QA check for blank/black/flat rendered frames."""
    p = pathlib.Path(str(video_path or ""))
    if not p.exists() or p.stat().st_size < 4096:
        return {"ok": False, "issues": ["missing_or_empty_output"]}
    ff_bin = shutil.which(settings().ffmpeg_bin) or settings().ffmpeg_bin
    if not ff_bin or (not shutil.which(ff_bin) and not pathlib.Path(ff_bin).exists()):
        return {"ok": True, "issues": []}

    issues: list[str] = []
    metrics: dict[str, float] = {}
    for label, ts in (("start", "0.25"), ("mid", "3.0")):
        tmp_jpg = p.with_suffix(f".qa_{label}.jpg")
        try:
            proc = subprocess.run(
                [ff_bin, "-hide_banner", "-loglevel", "error", "-y", "-ss", ts, "-i", str(p), "-frames:v", "1", str(tmp_jpg)],
                capture_output=True, text=True, timeout=12,
            )
            if proc.returncode == 0 and tmp_jpg.exists():
                from PIL import Image, ImageStat
                with Image.open(tmp_jpg) as im:
                    st = ImageStat.Stat(im.convert("L"))
                    mean_l = round(float(st.mean[0]), 1)
                    std_l = round(float(st.stddev[0]), 1)
                    metrics[f"{label}_luma"] = mean_l
                    metrics[f"{label}_std"] = std_l
                    if label == "start" and mean_l < 22.0:
                        issues.append(f"dark_opening_frame({mean_l})")
                    if std_l < 5.0:
                        issues.append(f"flat_or_solid_{label}_frame({std_l})")
        except Exception:
            pass
        finally:
            tmp_jpg.unlink(missing_ok=True)
    return {"ok": len(issues) == 0, "issues": issues, **metrics}


def _refresh_cta_product(slides: list[dict[str, Any]], brand: Brand) -> list[dict[str, Any]]:
    """Re-resolve the closing slide's product against the live catalog.

    A slide stores a *snapshot* of the product taken when the story was
    written, so a post queued before the catalog learned the storefront's
    cover art carries no `cover_path` and renders a text-only CTA however
    well the compositing works. Match on the product URL, which is stable,
    and fill in what the catalog now knows without overwriting the copy the
    story was written around.
    """
    if not slides or not getattr(brand, "products", None):
        return slides
    cta = slides[-1]
    if not isinstance(cta, dict) or cta.get("type") != "cta":
        return slides
    prod = cta.get("product")
    if not isinstance(prod, dict) or not prod.get("url"):
        return slides
    live = next(
        (p for p in brand.products
         if str(p.get("url") or "") == str(prod.get("url") or "")),
        None,
    )
    if not live:
        return slides
    merged = {**prod}
    for key in ("cover_path", "image", "price"):
        if live.get(key) and not merged.get(key):
            merged[key] = live[key]
    if merged == prod:
        return slides
    return [*slides[:-1], {**cta, "product": merged}]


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
    video_clips: list[dict[str, Any]] | None = None,
) -> str:
    """Build unified DgIS-YrAkxf style full-bleed multi-cut Coverr+Photo HyperFrames composition."""
    slides = _refresh_cta_product(slides, brand)
    seed_key = visual_seed or f"{topic}:{slides[0].get('text', '') if slides else ''}"
    topic_key = str(topic or "general").strip().lower()
    grade_vid, grade_img = _TOPIC_GRADES.get(topic_key, _TOPIC_GRADES["general"])
    pal = pick_visual_palette(topic, seed_key=seed_key)
    arch = archetype if archetype in CREATIVE_ARCHETYPES else choose_archetype(
        slides, hook_style=hook_style, topic=topic, prefer_gif_loop=gif_compact,
    )
    family = _ARCH_FAMILY.get(arch, "story_cinema")

    # Keep every beat. This used to take the first three slides plus the CTA,
    # which silently dropped the two beats that introduce the book and say what
    # it gives you -- the whole point of a sales story.
    trimmed = [s for s in slides if s.get("type") != "cta"]
    cta_slides = [s for s in slides if s.get("type") == "cta"]
    trimmed = trimmed + cta_slides[-1:] if cta_slides else trimmed
    if not trimmed:
        trimmed = list(slides)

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
    # One cut roughly every 4.2s, so a 60s story is not eight long holds.
    media_cut_n = max(8, min(18, int(round(total_s / 4.2))))
    media_cuts = _resolve_editorial_cuts(total_s, num_cuts=media_cut_n, phrases=phrases)
    cuts_attr = _html.escape(json.dumps(media_cuts), quote=True)
    # NOT html-escaped: an entity inside <script type="application/json"> is
    # never decoded by the browser, so escaping "&" here put a literal
    # "&amp; Meal Prep" on screen. Only "<" needs neutralising, to keep the
    # payload from closing the script element early.
    phrases_json = json.dumps(phrases).replace("<", "\\u003c")

    cta_kw = ""
    for s in reversed(trimmed):
        if str(s.get("keyword") or "").strip():
            cta_kw = str(s["keyword"]).strip().upper()
            break

    media_html, sections_html = build_story_scenes(
        family, topic=topic, pal=pal, slides=trimmed, durs=durs,
        blog_url=blog_url or getattr(brand, "blog_url", ""),
        visual_seed=visual_seed,
        video_clips=video_clips,
        cut_times=media_cuts,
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

  .bg-wrap-base {{ position: absolute; inset: 0; z-index: 1; pointer-events: none; overflow: hidden; }}
  .bg-wrap {{
    position: absolute; inset: 0; opacity: 0; pointer-events: none; overflow: hidden;
    will-change: transform, opacity;
  }}
  video.bg-video {{
    position: absolute; left: 0; top: 0; width: 1080px; height: 1920px;
    object-fit: cover; display: block; opacity: 0; z-index: 2; pointer-events: none;
    filter: {grade_vid};
    will-change: transform, opacity;
  }}
  #bg-cut-0 {{ opacity: 1; z-index: 10; }}
  .bg-img {{
    width: 100%; height: 100%; object-fit: cover; display: block;
    filter: {grade_img};
  }}
  .editorial-scrim {{
    position: absolute; inset: 0; z-index: 22; pointer-events: none;
    background: radial-gradient(ellipse 80% 30% at 50% 50%, rgba(0,0,0,0.34) 0%, rgba(0,0,0,0.12) 60%, rgba(0,0,0,0.00) 100%);
  }}
  #cut-fx {{
    position: absolute; inset: 0; z-index: 25; opacity: 0; pointer-events: none;
  }}

  .scene {{ position: absolute; inset: 0; opacity: 0; z-index: 30; pointer-events: none; }}

  /* Centered 1-3 Word Bold White Kinetic Captions (DgIS-YrAkxf Style Pattern) */
  #vo-karaoke {{
    position: absolute;
    left: 72px; right: 72px; top: 50%;
    transform: translateY(-50%);
    text-align: center; z-index: 65; pointer-events: none;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    font-size: 84px; font-weight: 800; line-height: 1.06; letter-spacing: -0.03em;
    color: #FFFFFF;
    text-shadow: 0 4px 22px rgba(0,0,0,0.78), 0 1px 5px rgba(0,0,0,0.94), 0 0 42px rgba(0,0,0,0.44);
    opacity: 1;
    word-wrap: break-word;
  }}
  #vo-karaoke.vo-compact {{ font-size: 68px; line-height: 1.08; }}
  #vo-karaoke .kw-hi {{
    color: #FFD86B;
    text-shadow: 0 4px 24px rgba(0,0,0,0.85), 0 0 28px rgba(255,216,107,0.35);
  }}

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
  .story-hook.hook-md {{ font-size: 72px; letter-spacing: -0.03em; }}
  .story-hook.hook-sm {{ font-size: 60px; letter-spacing: -0.025em; line-height: 1.08; }}
  .story-hook.hook-xs {{ font-size: 52px; letter-spacing: -0.02em; line-height: 1.12; }}
  .story-hook .hook-line {{ display: block; }}
  .story-hook .hook-line + .hook-line {{ opacity: 0.96; }}
  .story-hook .hook-accent {{
    font-family: "Playfair Display", Georgia, serif;
    font-style: italic;
    color: #FFD86B;
    font-weight: 700;
  }}

  /* Closing CTA + Book Funnel Pill */
  .story-cta-pill {{
    position: absolute; left: 82px; right: 82px; bottom: 205px;
    z-index: 70; pointer-events: none; text-align: center;
    font-family: "Inter", "Segoe UI", Arial, sans-serif;
    font-size: 40px; font-weight: 650; letter-spacing: -0.01em; line-height: 1.28;
    color: #FFFFFF;
    padding: 22px 34px; border-radius: 36px;
    background: rgba(12,10,8,0.66);
    border: 1px solid rgba(255,216,107,0.34);
    backdrop-filter: blur(8px);
    text-shadow: 0 2px 10px rgba(0,0,0,0.65);
  }}
  .story-cta-pill strong {{ font-weight: 800; color: #FFD86B; }}
  .story-cta-pill .cta-book-name {{
    display: block; font-size: 30px; font-weight: 600; color: rgba(255,255,255,0.88);
    margin-top: 4px;
  }}
  /* Real book cover on the closing frame: it rises and settles beside the
     keyword line, so the Reel presents the book instead of only naming it. */
  .story-cta-pill.has-cover {{
    display: flex; align-items: center; gap: 26px; text-align: left;
  }}
  .story-cta-pill.has-cover .cta-copy {{ flex: 1; }}
  .story-cta-pill.has-cover .cta-book-name {{ margin-top: 0; margin-bottom: 6px; }}
  .story-cta-pill .cta-book-cover {{
    width: 190px; height: 190px; flex: 0 0 190px;
    object-fit: cover; border-radius: 18px;
    border: 1px solid rgba(255,216,107,0.42);
    box-shadow: 0 18px 44px rgba(0,0,0,0.55);
    animation: ctaCoverIn 820ms cubic-bezier(0.16, 0.84, 0.24, 1) both;
  }}
  @keyframes ctaCoverIn {{
    from {{ opacity: 0; transform: translateY(42px) scale(0.92) rotate(-3deg); }}
    to   {{ opacity: 1; transform: translateY(0) scale(1) rotate(0deg); }}
  }}
</style>
</head>
<body>
  <div id="stage" data-composition-id="{comp_id}" data-topic="{_html.escape(topic)}"
       data-family="{family}" data-keyword="{_html.escape(cta_kw)}" data-cues="{cues_attr}" data-cuts="{cuts_attr}"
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


def _stage_referenced_clips(html: str, work: pathlib.Path) -> None:
    """Copy locally referenced clips and book covers into the render work dir."""
    refs = set(re.findall(r"assets/clips/([A-Za-z0-9_.-]+\.mp4)", html or ""))
    if refs:
        try:
            from cadence.content import video_library

            dest_dir = work / "assets" / "clips"
            dest_dir.mkdir(parents=True, exist_ok=True)
            for fname in refs:
                src = video_library.resolve_clip_path(fname)
                if src is not None and src.exists():
                    shutil.copy2(src, dest_dir / fname)
        except Exception:
            pass

    # Real book cover art for the closing frame. Staged the same way as the
    # clips so the headless browser loads it from disk, never over the network.
    covers = set(re.findall(r"assets/covers/([A-Za-z0-9_.-]+\.jpg)", html or ""))
    if covers:
        try:
            cov_dir = work / "assets" / "covers"
            cov_dir.mkdir(parents=True, exist_ok=True)
            src_dir = settings().media_path / "covers"
            for fname in covers:
                src = src_dir / pathlib.Path(fname).name
                if src.exists():
                    shutil.copy2(src, cov_dir / fname)
        except Exception:
            pass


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
        _stage_referenced_clips(html, work)
        (work / "index.html").write_text(html, encoding="utf-8")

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
    seed_key = name or f"{topic}:{slides[0].get('text', '') if slides else ''}"
    v_clips: list[dict[str, Any]] | None = None
    try:
        from cadence.content import video_library
        story_queries = [str(s.get("visual_query") or "").strip() for s in slides if s.get("visual_query")]
        # Footage has to cover the CUTS, not the beats. A 90-second story is
        # cut roughly every four seconds, so seven clips left two thirds of the
        # cuts falling back on the same few stills and the Reel visibly looped.
        spoken_words = sum(
            len(str(s.get("voiceover") or "").replace("[pause]", " ").split())
            for s in slides
        )
        est_s = max(20.0, spoken_words / 2.6)
        # Headless Chrome will not decode an unlimited number of concurrent
        # <video> elements. At 18 the later ones silently never paint and the
        # fallback still shows through for most of an 83-second Reel; even 16
        # degraded over the closing cuts. Twelve renders reliably, and the
        # remaining cuts fall to the eight distinct scene stills, so the
        # footage still changes roughly every four seconds.
        want_clips = max(4, min(MAX_VIDEO_CUTS, len(slides), int(round(est_s / 4.2))))
        v_clips = video_library.clips_for_story(
            topic, count=want_clips, seed_key=seed_key,
            queries=story_queries or None, auto_fetch=True,
        )
    except Exception:
        v_clips = None

    # Write the placement down so the next Reel knows this footage has aired.
    # Without this the ledger stays empty and selection has nothing to rank on.
    if v_clips:
        try:
            from cadence.content import asset_ledger

            post_id = 0
            pid = re.search(r"(\d+)", str(name or ""))
            if pid:
                post_id = int(pid.group(1))
            # A re-render replaces this post's visuals, so drop the previous
            # placements first. Without this a retried render counts the same
            # footage twice and wrongly benches clips that only aired once.
            if post_id:
                asset_ledger.release_post(post_id)
            for idx, clip in enumerate(v_clips):
                fname = str(clip.get("file") or "")
                if not fname:
                    continue
                path = video_library.resolve_clip_path(fname)
                asset_ledger.record_use(
                    fname, kind="clip", post_id=post_id,
                    provider=str(clip.get("source") or ""),
                    topic=str(clip.get("topic") or topic),
                    query=(story_queries[idx] if idx < len(story_queries)
                           else str(clip.get("query") or "")),
                    scene_idx=idx, path=str(path) if path else None,
                )
        except Exception as exc:
            log_event(f"asset ledger update skipped for {name}: {exc}",
                      level="warn", scope="assets")

    composition = build_composition(
        slides, brand, topic,
        archetype=archetype, hook_style=hook_style,
        fps=effective_fps, gif_compact=(fmt == "gif"),
        blog_url=getattr(brand, "blog_url", ""),
        voiceover_plan=voiceover_plan,
        visual_seed=name,
        video_clips=v_clips,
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
                gif_loop=gif_loop,
                timeout_s=min(timeout_s, settings().hyperframes_timeout_s),
            )
        else:
            raise HyperFramesUnavailable("neither HYPERFRAMES_URL nor local CLI+Chrome available")

    if fmt == "mp4" and out:
        qa = inspect_rendered_frames(out)
        if not qa.get("ok"):
            log_event(
                f"hyperframes visual QA flagged {name}: {qa.get('issues')}",
                level="warn", scope="render", backend="hyperframes",
            )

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
