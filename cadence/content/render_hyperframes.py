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
MAX_REEL_S = 16.5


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
        words = max(1, len((str(s.get("text", "")) + " " + str(s.get("support", ""))).split()))
        if gif_compact:
            d = max(1.8, min(2.3, 1.0 + words * 0.08))
        else:
            base = 2.3 if i == 0 else 2.2
            d = max(base, min(3.8, 1.7 + words / 4.2))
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


def _group_karaoke_phrases(word_events: list[dict[str, Any]], group_size: int = 4) -> list[dict[str, Any]]:
    """Group WordBoundary timestamps into calm spoken subtitle phrases across beats.

    Beat 0 displays the opening hook in 58px hero typography already, so skip only
    Beat 0's initial phrase before its first pause (preventing top/bottom duplication
    on Frame 0) while captioning every conversational bridge and Beat 1–3 point.
    """
    if not word_events:
        return []
    phrases: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for w in word_events:
        prev = cur[-1] if cur else None
        gap = (float(w["start"]) - float(prev["end"])) if prev else 0.0
        same_scene = (w.get("scene") == prev.get("scene")) if prev else True
        if cur and (len(cur) >= group_size or not same_scene or gap > 0.20):
            phrases.append({
                "start": float(cur[0]["start"]),
                "end": float(cur[-1]["end"]) + 0.14,
                "scene": int(cur[0].get("scene") or 0),
                "words": [{"t": str(x["text"]), "s": float(x["start"]), "e": float(x["end"])} for x in cur],
            })
            cur = []
        cur.append(w)
    if cur:
        phrases.append({
            "start": float(cur[0]["start"]),
            "end": float(cur[-1]["end"]) + 0.20,
            "scene": int(cur[0].get("scene") or 0),
            "words": [{"t": str(x["text"]), "s": float(x["start"]), "e": float(x["end"])} for x in cur],
        })
    # Drop the single first phrase on Beat 0 if Scene 0 has a visible hero headline echo,
    # and suppress Beat 3 phrases so captions stay off the Book + CTA scene.
    filtered: list[dict[str, Any]] = []
    for i, p in enumerate(phrases):
        sc_idx = int(p.get("scene") or 0)
        if i == 0 and len(phrases) > 1 and sc_idx == 0:
            continue
        if sc_idx >= 3:
            continue
        p.pop("scene", None)
        filtered.append(p)
    return filtered


# ── Unified Word-Synced Storytelling Engine ──────────────────────────────────
_TIMELINE_ENGINE_JS = r"""
(function(){
  "use strict";
  function clamp01(v){ return v < 0 ? 0 : (v > 1 ? 1 : v); }
  function easeOutExpo(x){ return x >= 1 ? 1 : 1 - Math.pow(2, -10 * clamp01(x)); }
  function easeOutQuart(x){ return 1 - Math.pow(1 - clamp01(x), 4); }
  function easeOutBack(x){
    var c1 = 1.70158, c3 = c1 + 1, u = clamp01(x);
    return 1 + c3 * Math.pow(u - 1, 3) + c1 * Math.pow(u - 1, 2);
  }
  function easeInOutCubic(x){
    var u = clamp01(x);
    return u < 0.5 ? 4*u*u*u : 1 - Math.pow(-2*u+2, 3)/2;
  }
  function seg(t, a, b){
    if (b <= a) return t >= a ? 1 : 0;
    return clamp01((t - a) / (b - a));
  }

  var stage = document.getElementById("stage");
  var family = stage.getAttribute("data-family") || "story_cinema";
  var totalDur = parseFloat(stage.getAttribute("data-duration") || "20") || 20;
  var cues = { s1: 5.7, tTurn: 8.9, s2: 12.2, tShift2: 14.0, s3: 18.2 };
  try {
    var rawC = stage.getAttribute("data-cues");
    if (rawC) cues = JSON.parse(rawC);
  } catch(_) {}

  var scenes = Array.prototype.slice.call(document.querySelectorAll(".scene"));
  var progBar = document.getElementById("story-bar-fill");
  var voDock = document.getElementById("vo-karaoke");
  var grainLayer = document.getElementById("grain-tex");

  var phrases = [];
  var rawPhrases = document.getElementById("vo-phrases-data");
  if (rawPhrases) {
    try { phrases = JSON.parse(rawPhrases.textContent || "[]"); } catch(_) { phrases = []; }
  }

  function renderCaptions(gt){
    if (!voDock || !phrases.length || gt >= cues.s3 - 0.08) {
      if (voDock) voDock.style.opacity = "0";
      return;
    }
    var active = null;
    for (var i = 0; i < phrases.length; i++){
      if (gt >= phrases[i].start - 0.04 && gt <= phrases[i].end) {
        active = phrases[i];
        break;
      }
    }
    if (!active) {
      voDock.style.opacity = "0";
      return;
    }
    voDock.style.opacity = "1";
    var html = "";
    var ws = active.words || [];
    for (var j = 0; j < ws.length; j++){
      var wd = ws[j];
      var wt = String(wd.t || "").replace(/&/g, "&amp;").replace(/</g, "&lt;");
      var cls = (gt >= wd.s && gt <= wd.e + 0.08) ? "kw on" : (gt > wd.e ? "kw done" : "kw");
      html += '<span class="' + cls + '">' + wt + '</span> ';
    }
    voDock.innerHTML = html.trim();
  }

  function setLayer(el, alpha, scale, tx, ty){
    if (!el) return;
    el.style.opacity = clamp01(alpha).toFixed(4);
    el.style.transform = "translate3d(" + (tx || 0).toFixed(1) + "px," + (ty || 0).toFixed(1) + "px,0) scale(" + (scale || 1).toFixed(4) + ")";
  }

  function renderFullBleedMedia(gt){
    var bg0a = document.getElementById("bg-cut-0a");
    var bg0b = document.getElementById("bg-cut-0b");
    var bg1  = document.getElementById("bg-cut-1");
    var bg2  = document.getElementById("bg-cut-2");
    var bg3  = document.getElementById("bg-cut-3");

    var cut0b = easeOutExpo(seg(gt, cues.s1 - 0.05, cues.s1 + 0.11));
    var cut1  = easeOutExpo(seg(gt, cues.tTurn - 0.05, cues.tTurn + 0.11));
    var cut2  = easeOutExpo(seg(gt, cues.s2 - 0.05, cues.s2 + 0.11));
    var cut3  = easeOutExpo(seg(gt, cues.s3 - 0.05, cues.s3 + 0.11));

    var p0a = seg(gt, 0, cues.s1);
    var p0b = seg(gt, cues.s1, cues.tTurn);
    var p1  = seg(gt, cues.tTurn, cues.s2);
    var p2  = seg(gt, cues.s2, cues.s3);
    var p3  = seg(gt, cues.s3, totalDur);

    setLayer(bg0a, 1 - cut0b, 1.02 + 0.12 * p0a, -cut0b * 34 - 14 * p0a, -10 * p0a);
    setLayer(bg0b, cut0b * (1 - cut1), 1.11 - 0.08 * p0b, (1 - cut0b) * 34 - cut1 * 34 + 10 * p0b, 8 * (1 - p0b));
    setLayer(bg1,  cut1 * (1 - cut2),  1.01 + 0.11 * p1, (1 - cut1) * 34 - cut2 * 34 - 12 * p1, -12 * p1);
    setLayer(bg2,  cut2 * (1 - cut3),  1.10 - 0.07 * p2, (1 - cut2) * 34 - cut3 * 34 + 12 * p2, 8 * p2);
    setLayer(bg3,  cut3,               1.03 + 0.08 * p3, (1 - cut3) * 34, -8 * p3);

    // Bottle ink & pen oval draw timed straight to Scene 1A ("glossy dressing on top")
    var lbl = document.getElementById("bottle-label-ink");
    if (lbl) {
      lbl.style.opacity = easeOutExpo(seg(gt, cues.s1 + 0.10, cues.s1 + 0.40)).toFixed(3);
    }
    var hi = document.getElementById("bl-hi");
    if (hi) {
      hi.style.transform = "scaleX(" + easeInOutCubic(seg(gt, cues.s1 + 0.65, cues.tTurn - 0.35)).toFixed(4) + ")";
    }
    var oval = document.getElementById("pen-oval");
    if (oval) {
      oval.style.strokeDashoffset = (520 * (1 - easeInOutCubic(seg(gt, cues.s1 + 0.25, cues.tTurn - 0.30)))).toFixed(1);
    }
  }

  function renderSplitMedia(gt){
    var splitTop = document.getElementById("split-top");
    var splitBot = document.getElementById("split-bot");
    var splitRule = document.getElementById("split-rule");
    var spTop0a = document.getElementById("sp-top-0a");
    var spTop2  = document.getElementById("sp-top-2");
    var spTop3  = document.getElementById("sp-top-3");
    var spBot0b = document.getElementById("sp-bot-0b");
    var spBot1  = document.getElementById("sp-bot-1");

    var pSplit = easeInOutCubic(seg(gt, cues.s1 - 0.14, cues.s1 + 0.24));
    var pDesk  = easeInOutCubic(seg(gt, cues.tTurn - 0.12, cues.tTurn + 0.22));
    var pFull  = easeInOutCubic(seg(gt, cues.s2 - 0.16, cues.s2 + 0.26));
    var pClose = easeInOutCubic(seg(gt, cues.s3 - 0.16, cues.s3 + 0.26));

    // Full-bleed edge-to-edge 1080x1920 transition: 100% hero -> 50/50 split at y=900 -> full shift
    var splitAmt = pSplit * (1 - pFull);
    var topH = 1920 - 1020 * splitAmt;
    var botH = 1020 * splitAmt;
    if (splitTop) splitTop.style.height = topH.toFixed(1) + "px";
    if (splitBot) {
      splitBot.style.height = botH.toFixed(1) + "px";
      splitBot.style.opacity = splitAmt.toFixed(3);
    }
    if (splitRule) {
      splitRule.style.top = (topH - 1).toFixed(1) + "px";
      splitRule.style.opacity = splitAmt.toFixed(3);
    }
    if (spTop0a) spTop0a.style.transform = "scale(" + (1.02 + 0.06 * seg(gt, 0, cues.s2)).toFixed(4) + ")";
    if (spTop2)  spTop2.style.opacity = clamp01(pFull * (1 - pClose)).toFixed(3);
    if (spTop3)  spTop3.style.opacity = clamp01(pClose).toFixed(3);
    if (spBot0b) spBot0b.style.opacity = clamp01(1 - pDesk).toFixed(3);
    if (spBot1)  spBot1.style.opacity = clamp01(pDesk).toFixed(3);
  }

  function renderBeatDetail(sc, idx, gt, local, sDur){
    var norm = clamp01(local / Math.max(1, sDur));
    if (idx === 0) {
      var ink = sc.querySelector("#jr-ink-path");
      if (ink) ink.style.strokeDashoffset = (440 * (1 - easeInOutCubic(seg(norm, 0.12, 0.44)))).toFixed(1);
    }
    if (idx === 1 && family === "story_cinema") {
      // Split Scene 1 cleanly between 1A (bottle) and 1B (3:05 PM desk & focus wave)
      var p1bOut = easeInOutCubic(seg(gt, cues.tTurn - 0.14, cues.tTurn + 0.02));
      var p1bIn  = easeOutExpo(seg(gt, cues.tTurn + 0.04, cues.tTurn + 0.24));
      var pa = sc.querySelector("#sc1-part-a");
      var pb = sc.querySelector("#sc1-part-b");
      if (pa) pa.style.opacity = (1 - p1bOut).toFixed(3);
      if (pb) pb.style.opacity = p1bIn.toFixed(3);

      // Wave draws synchronously as "three o'clock arrives and focus drifts"
      var wp = easeInOutCubic(seg(gt, cues.tTurn + 0.22, cues.s2 - 0.35));
      var wave = sc.querySelector("#fb-wave");
      if (wave) wave.style.strokeDashoffset = (900 * (1 - wp)).toFixed(1);
      var dot = sc.querySelector("#fb-wave-dot");
      var dp = easeOutBack(seg(gt, cues.tTurn + 0.85, cues.s2 - 0.55));
      if (dot) dot.style.opacity = clamp01(dp).toFixed(3);
      var pill = sc.querySelector("#fb-curve-pill");
      if (pill) {
        pill.style.opacity = clamp01(dp).toFixed(3);
        pill.style.transform = "scale(" + (0.86 + 0.14 * clamp01(dp)).toFixed(4) + ")";
      }
    }
    if (idx === 2) {
      var c0 = sc.querySelector("#fb-chip-0");
      var c1 = sc.querySelector("#fb-chip-1");
      var p0 = easeOutBack(seg(gt, cues.tShift2 - 0.10, cues.tShift2 + 0.35));
      var p1 = easeOutBack(seg(gt, cues.tShift2 + 1.15, cues.tShift2 + 1.65));
      if (c0) {
        c0.style.opacity = clamp01(p0).toFixed(3);
        c0.style.transform = "translateY(" + ((1 - clamp01(p0)) * 16).toFixed(1) + "px)";
      }
      if (c1) {
        c1.style.opacity = clamp01(p1).toFixed(3);
        c1.style.transform = "translateY(" + ((1 - clamp01(p1)) * 16).toFixed(1) + "px)";
      }
    }
    if (idx === 3) {
      var wrap = sc.querySelector("#book3d-wrap");
      var cover = sc.querySelector("#book3d-cover");
      var rightPg = sc.querySelector(".book-right");
      var openP = easeInOutCubic(seg(norm, 0.04, 0.26));
      var entP = easeOutExpo(seg(norm, 0.0, 0.16));
      if (wrap) {
        wrap.style.transform = "translateX(" + (openP * 170).toFixed(1) + "px) rotateY(" + (-6 + openP * 6).toFixed(2) + "deg) scale(" + ((0.92 + 0.08 * entP) * (1.0 - 0.08 * openP)).toFixed(4) + ")";
      }
      if (cover) {
        var deg = -4 - 166 * openP;
        cover.style.transform = "translateZ(2px) rotateY(" + deg.toFixed(2) + "deg)";
        var fFace = cover.querySelector(".cov-front");
        var bFace = cover.querySelector(".cov-inside-left");
        if (fFace) fFace.style.display = (deg > -90) ? "flex" : "none";
        if (bFace) bFace.style.display = (deg <= -90) ? "flex" : "none";
      }
      if (rightPg) {
        rightPg.style.opacity = clamp01(seg(openP, 0.68, 0.96)).toFixed(3);
      }
      var jrCard = sc.querySelector("#jr-book-card");
      if (jrCard) {
        var jep = easeOutQuart(seg(norm, 0.05, 0.35));
        jrCard.style.opacity = jep.toFixed(3);
        jrCard.style.transform = "translateY(" + ((1 - jep) * 18).toFixed(1) + "px)";
      }
    }
  }

  function renderAt(t){
    var gt = ((t % totalDur) + totalDur) % totalDur;
    if (t >= totalDur) gt = totalDur;
    if (progBar) progBar.style.transform = "scaleX(" + clamp01(gt / totalDur).toFixed(4) + ")";

    if (grainLayer) {
      var stepIdx = Math.floor(gt * 8);
      grainLayer.style.transform = "translate(" + (((stepIdx * 37) % 14) - 7) + "%," + (((stepIdx * 53) % 14) - 7) + "%)";
    }

    if (family === "split_story") renderSplitMedia(gt);
    else renderFullBleedMedia(gt);

    var XOVER = 0.16;
    for (var i = 0; i < scenes.length; i++){
      var sc = scenes[i];
      var sStart = parseFloat(sc.getAttribute("data-start") || "0");
      var sDur = parseFloat(sc.getAttribute("data-duration") || "4");
      var sEnd = sStart + sDur;
      var local = gt - sStart;
      var isFirst = (i === 0);
      var isLast = (i === scenes.length - 1);

      var visStart = isFirst ? 0 : sStart;
      var visEnd = isLast ? totalDur + 0.05 : sEnd + XOVER;
      if (gt < visStart - 0.01 || gt > visEnd) {
        sc.style.opacity = "0";
        sc.style.zIndex = "1";
        continue;
      }

      var enterP = isFirst ? 1 : easeOutQuart(seg(local, 0.0, XOVER));
      var exitP = isLast ? 0 : easeInOutCubic(seg(gt, sEnd, sEnd + XOVER));
      var alpha = clamp01(enterP) * (1 - exitP);
      sc.style.zIndex = String(20 + i);
      sc.style.opacity = alpha.toFixed(4);
      sc.style.transform = "translate3d(0," + ((1 - enterP) * 12).toFixed(1) + "px,0)";

      renderBeatDetail(sc, i, gt, local, sDur);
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
    """Build synchronized full-bleed HyperFrames composition with zero duplicate prose."""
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
    phrases_json = _html.escape(json.dumps(_group_karaoke_phrases(vo_words)) if not gif_compact else "[]", quote=False)

    media_html, sections_html = build_story_scenes(
        family, topic=topic, pal=pal, slides=trimmed, durs=durs,
        blog_url=blog_url or getattr(brand, "blog_url", ""),
        visual_seed=visual_seed,
    )

    comp_id = f"cadence-{arch}"
    grain_uri = (
        "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='200' height='200'%3E"
        "%3Cfilter id='g'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.82' numOctaves='2' stitchTiles='stitch'/%3E"
        "%3CfeColorMatrix values='0 0 0 0 0.85 0 0 0 0 0.85 0 0 0 0 0.85 0 0 0 0.04 0'/%3E%3C/filter%3E"
        "%3Crect width='100%25' height='100%25' filter='url(%23g)'/%3E%3C/svg%3E"
    )

    is_light = False
    stage_bg = pal["dark"]
    stage_fg = "#F8F7F2"
    cap_color = "#F8F7F2"
    cap_hi = pal["accent"]
    cap_shadow = "0 4px 18px rgba(0,0,0,0.95)"
    bar_color = pal["accent"]

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Cadence Visual Storytelling — {comp_id}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  html, body {{
    width: 1080px; height: 1920px; overflow: hidden;
    background: {stage_bg}; color: {stage_fg};
    font-family: "Inter", "Segoe UI", sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  #stage {{ position: relative; width: 1080px; height: 1920px; overflow: hidden; background: {stage_bg}; }}

  .grain-overlay {{ position: absolute; inset: -16%; z-index: 50; pointer-events: none; opacity: {0.35 if is_light else 0.72}; }}
  #grain-tex {{ width: 100%; height: 100%; background-image: url("{grain_uri}"); background-size: 200px 200px; }}

  .top-bar {{
    position: absolute; left: 72px; right: 72px; top: 344px; height: 3px;
    background: rgba(255,255,255,0.18);
    z-index: 60; overflow: hidden; border-radius: 3px;
  }}
  #story-bar-fill {{
    width: 100%; height: 100%; background: {bar_color};
    transform-origin: left center; transform: scaleX(0);
  }}

  .bg-wrap {{ position: absolute; inset: 0; opacity: 0; pointer-events: none; overflow: hidden; }}
  #bg-cut-0a {{ opacity: 1; z-index: 2; }}
  #bg-cut-0b {{ z-index: 3; }}
  #bg-cut-1  {{ z-index: 4; }}
  #bg-cut-2  {{ z-index: 5; }}
  #bg-cut-3  {{ z-index: 6; }}
  .bg-img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}

  .scrim-film {{
    position: absolute; inset: 0;
    background: linear-gradient(180deg, rgba(7,9,12,0.88) 0%, rgba(7,9,12,0.72) 34%, rgba(7,9,12,0.46) 56%, rgba(7,9,12,0.22) 74%, rgba(7,9,12,0.88) 100%);
  }}
  .scrim-desk {{
    position: absolute; inset: 0;
    background: linear-gradient(180deg, rgba(8,9,12,0.78) 0%, rgba(8,9,12,0.28) 38%, rgba(8,9,12,0.24) 70%, rgba(8,9,12,0.84) 100%);
  }}
  .scrim-savory {{
    position: absolute; inset: 0;
    background: linear-gradient(180deg, rgba(8,9,12,0.78) 0%, rgba(8,9,12,0.08) 34%, rgba(8,9,12,0.05) 72%, rgba(8,9,12,0.80) 100%);
  }}
  .scrim-book {{
    position: absolute; inset: 0;
    background: radial-gradient(circle at 50% 42%, rgba(20,56,48,0.34) 0%, rgba(8,9,12,0.92) 72%, #07080B 100%);
  }}

  .scene {{ position: absolute; inset: 0; opacity: 0; z-index: 20; pointer-events: none; }}

  /* ── Primary Full-Bleed Storytelling (`story_cinema`) ──────────────────── */
  .fb-substage {{ position: absolute; inset: 0; }}
  .fb-part-b {{ opacity: 0; }}
  .fb-hdr {{
    position: absolute; left: 72px; right: 72px; top: 372px;
    display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  }}
  .fb-kicker, .fb-kicker-pill {{
    display: inline-block; padding: 6px 15px; border-radius: 999px;
    background: rgba(10,13,18,0.68); border: 1px solid rgba(246,200,68,0.38);
    font-size: 15px; font-weight: 800; letter-spacing: 0.16em; color: {pal['accent']};
  }}
  .fb-kicker-emerald {{ border-color: rgba(38,208,124,0.45); color: #47DF94; }}
  .fb-title-lock {{
    position: absolute; left: 72px; right: 72px; top: 430px;
    display: flex; flex-direction: column; gap: 4px;
  }}
  /* Keep Scene 0 cover headline bold, crisp & grid-safe across 1:1 / 3:4 / 9:16 crops */
  #scene-0 .fb-hdr {{ top: 448px; }}
  #scene-0 .fb-kicker-pill {{
    padding: 7px 18px; font-size: 17px;
    background: rgba(10,13,18,0.84); border: 1.5px solid rgba(255,214,102,0.52);
    box-shadow: 0 8px 24px rgba(0,0,0,0.45);
  }}
  #scene-0 .fb-title-lock {{
    top: 512px; gap: 6px;
    padding: 26px 28px 34px;
    margin-left: -28px; margin-right: -28px;
    border-radius: 36px;
    background: radial-gradient(closest-side, rgba(7,9,13,0.68) 0%, rgba(7,9,13,0.34) 58%, rgba(7,9,13,0.0) 100%);
  }}
  #scene-0 .fb-sans {{
    font-size: 62px; line-height: 1.04; color: #FFFFFF;
    text-shadow: 0 4px 22px rgba(0,0,0,0.94), 0 1px 4px rgba(0,0,0,0.96);
  }}
  #scene-0 .fb-serif {{
    font-size: 68px; line-height: 1.06; color: #FFD666;
    text-shadow: 0 4px 22px rgba(0,0,0,0.94), 0 1px 4px rgba(0,0,0,0.96);
  }}
  .cin-hero-sub {{ position: absolute; left: 72px; top: 690px; }}
  .cin-step-rail {{
    position: absolute; left: 72px; right: 72px; top: 760px;
    display: flex; flex-direction: column; gap: 12px;
  }}
  .cin-step {{
    display: flex; align-items: center; gap: 16px; padding: 14px 20px; border-radius: 14px;
    background: rgba(10,13,18,0.62); backdrop-filter: blur(12px);
    border: 1px solid rgba(255,255,255,0.12); opacity: 0.56;
  }}
  .cin-step.is-done {{ opacity: 0.88; border-color: rgba(38,208,124,0.40); }}
  .cin-step.is-cur {{ opacity: 1; background: rgba(16,22,26,0.86); border-color: {pal['accent']}; box-shadow: 0 18px 42px rgba(0,0,0,0.48); }}
  .cin-snum {{
    flex: 0 0 38px; height: 38px; border-radius: 9px;
    background: rgba(246,200,68,0.18); color: {pal['accent']};
    display: flex; align-items: center; justify-content: center; font-size: 16px; font-weight: 900;
  }}
  .cin-step.is-cur .cin-snum {{ background: {pal['accent']}; color: #141210; }}
  .cin-stxt {{ font-size: 24px; font-weight: 700; color: #F8F7F2; line-height: 1.2; }}
  .cin-glass-card {{
    position: absolute; left: 72px; right: 72px; top: 780px;
    padding: 22px 26px; border-radius: 18px;
    background: rgba(12,16,22,0.74); backdrop-filter: blur(16px);
    border: 1px solid rgba(246,200,68,0.36); box-shadow: 0 22px 54px rgba(0,0,0,0.52);
    display: flex; flex-direction: column; align-items: flex-start; gap: 10px;
  }}
  .cin-glass-card.cin-glass-split {{ top: 960px; }}
  .cin-glass-sage {{ border-color: rgba(38,208,124,0.48); }}
  .cin-stat-pill {{
    padding: 5px 14px; border-radius: 999px;
    background: rgba(246,200,68,0.18); border: 1px solid rgba(246,200,68,0.45);
    color: {pal['accent']}; font-size: 14px; font-weight: 800; letter-spacing: 0.14em;
  }}
  .cin-stat-sage {{ background: rgba(38,208,124,0.18); border-color: rgba(38,208,124,0.48); color: #5CF0A7; }}
  .cin-glass-sub {{
    font-size: 25px; line-height: 1.34; font-weight: 600; color: rgba(248,247,242,0.92);
    text-shadow: 0 2px 12px rgba(0,0,0,0.65);
  }}
  .cin-note-line {{
    position: absolute; left: 72px; right: 72px; top: 770px;
    display: flex; flex-direction: column; gap: 12px;
  }}
  .cin-pen-svg {{ display: block; width: 320px; height: 18px; }}
  .fb-sans {{
    font-size: 52px; font-weight: 900; line-height: 1.06; letter-spacing: -0.025em;
    color: #F8F7F2; text-shadow: 0 4px 18px rgba(0,0,0,0.65);
  }}
  .fb-serif {{
    font-family: "Playfair Display", Georgia, serif; font-style: italic;
    font-size: 58px; font-weight: 700; line-height: 1.08;
    color: #F6C844; text-shadow: 0 4px 18px rgba(0,0,0,0.65);
  }}
  .fb-amber {{ color: #F6C844; }}
  .fb-coral {{ color: #FF786B; }}
  .fb-emerald {{ color: #47DF94; }}

  /* Perspective ink directly on tilted cream paper bottle label inside bg-cut-0b */
  .bottle-label-ink {{
    position: absolute; left: 378px; top: 786px; width: 224px;
    transform-origin: top left; transform: rotate(-16deg) skewX(3deg);
    padding: 11px 10px 13px; color: rgba(30, 26, 21, 0.90); opacity: 0;
    display: flex; flex-direction: column; gap: 7px;
  }}
  .bl-hdr {{
    font-size: 13px; font-weight: 900; letter-spacing: 0.14em; color: #191612;
    border-bottom: 2px solid rgba(38,34,29,0.72); padding-bottom: 4px;
  }}
  .bl-row {{
    position: relative; z-index: 1; display: flex; justify-content: space-between; align-items: center;
    font-size: 14px; font-weight: 700; padding: 3px 3px;
    border-bottom: 1px solid rgba(38,34,29,0.22);
  }}
  .bl-row > span {{ position: relative; z-index: 2; }}
  .bl-row.bl-hot {{
    font-size: 14px; font-weight: 900; color: #A6140B; gap: 6px;
    border-bottom: none; padding: 5px 4px; margin-top: 2px;
  }}
  .bl-val {{ font-variant-numeric: tabular-nums; font-weight: 800; }}
  .bl-hi {{
    position: absolute; inset: 0; z-index: 1 !important; border-radius: 5px;
    background: rgba(255, 82, 71, 0.28); border: 1.5px solid rgba(181, 29, 19, 0.50);
    transform-origin: left center; transform: scaleX(0);
  }}
  .bottle-pen-oval {{ position: absolute; left: 350px; top: 780px; opacity: 0; }}

  /* Frameless afternoon curve synced to Scene 1B ("three o'clock arrives and focus drifts") */
  .fb-curve-wrap {{
    position: absolute; left: 72px; top: 515px; width: 580px; height: 245px;
  }}
  .fb-curve-pill {{
    position: absolute; left: 332px; top: 186px;
    padding: 5px 14px; border-radius: 999px;
    background: rgba(18, 20, 26, 0.84); border: 1px solid rgba(255, 107, 91, 0.55);
    color: #FFB2A9; font-size: 15px; font-weight: 800; letter-spacing: 0.12em;
    opacity: 0;
  }}

  /* Scene 2 calm timed shift chips */
  .fb-chips-row {{
    position: absolute; left: 72px; right: 72px; top: 775px;
    display: flex; gap: 14px; flex-wrap: wrap;
  }}
  .fb-chip {{
    display: inline-flex; align-items: center; gap: 10px;
    padding: 10px 20px; border-radius: 999px;
    background: rgba(12, 16, 18, 0.72); border: 1px solid rgba(71, 223, 148, 0.42);
    color: #ECFBF3; font-size: 20px; font-weight: 700; opacity: 0;
  }}
  .chip-dot {{ width: 9px; height: 9px; border-radius: 999px; background: #26D07C; }}

  /* Scene 3 upright 3D opening hardcover book + calm CTA (captions off cleanly) */
  .book3d-stage {{
    position: absolute; left: 66px; right: 66px; top: 455px; height: 475px;
    display: flex; align-items: center; justify-content: center; perspective: 1800px;
  }}
  .book3d-wrap {{
    position: relative; width: 340px; height: 470px; transform-style: preserve-3d;
  }}
  .book3d-pages {{
    position: relative; width: 100%; height: 100%; border-radius: 6px 14px 14px 6px;
    background: #F6F0E4; color: #1D1916;
    box-shadow: 0 36px 80px rgba(0,0,0,0.65); overflow: hidden;
  }}
  .book-pg {{
    position: absolute; inset: 0; padding: 34px 28px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .book-left {{ display: none; }}
  .bk-ch-tag {{ font-size: 13px; letter-spacing: 0.18em; font-weight: 800; color: #8E331A; }}
  .bk-title {{ font-family: "Playfair Display", Georgia, serif; font-size: 31px; line-height: 1.22; font-weight: 700; color: #1D1916; }}
  .bk-foot {{ font-size: 18px; line-height: 1.38; color: rgba(29,25,22,0.78); }}
  .book3d-cover {{
    position: absolute; inset: 0; transform-origin: left center; transform-style: preserve-3d;
  }}
  .cov-face {{
    position: absolute; inset: 0; border-radius: 6px 14px 14px 6px; padding: 34px 26px;
    backface-visibility: hidden; display: flex; flex-direction: column; justify-content: space-between;
  }}
  .cov-front {{ color: #F7F4EC; box-shadow: inset -6px 0 18px rgba(0,0,0,0.28); }}
  .cov-inside-left {{
    transform: rotateY(180deg); background: #EFE7D8; color: #1D1916;
    box-shadow: inset 8px 0 22px rgba(0,0,0,0.12), -14px 24px 54px rgba(0,0,0,0.45);
  }}
  .bk-pg-kicker {{ font-size: 12px; letter-spacing: 0.18em; font-weight: 800; color: #8E331A; }}
  .bk-pg-quote {{ font-family: "Playfair Display", Georgia, serif; font-style: italic; font-size: 27px; line-height: 1.34; color: #1D1916; }}
  .bk-pg-foot {{ font-size: 15px; font-weight: 600; color: rgba(29,25,22,0.68); }}
  .cov-brand {{ font-size: 13px; letter-spacing: 0.18em; opacity: 0.80; font-weight: 700; }}
  .cov-title {{ font-family: "Playfair Display", Georgia, serif; font-size: 32px; line-height: 1.2; font-weight: 700; }}
  .cov-sub {{ font-size: 16px; color: #F6C844; font-weight: 700; letter-spacing: 0.08em; }}
  .fb-cta-wrap {{
    position: absolute; left: 72px; right: 72px; top: 968px;
    display: flex; flex-direction: column; align-items: center; gap: 10px;
  }}
  .fb-cta-pill {{
    display: inline-block; padding: 14px 32px; border-radius: 999px;
    background: linear-gradient(135deg, #26D07C, #19B467);
    color: #07140D; font-size: 26px; font-weight: 800;
    box-shadow: 0 18px 40px rgba(38, 208, 124, 0.30);
  }}
  .fb-site {{ font-size: 18px; color: #F8F7F2; background: rgba(8,9,12,0.62); padding: 4px 16px; border-radius: 999px; font-weight: 600; }}

  /* ── Optional Modes: paper_journal & split_story ───────────────────────── */
  .journal-border-bg {{ position: absolute; left: 52px; right: 52px; top: 242px; bottom: 520px; border: 1px solid rgba(36,28,20,0.14); border-radius: 4px; pointer-events: none; z-index: 4; }}
  .jr-folio {{ position: absolute; left: 82px; right: 82px; top: 274px; display: flex; justify-content: space-between; font-size: 14px; font-weight: 700; letter-spacing: 0.16em; color: rgba(29,25,22,0.74); }}
  .journal-frame {{ position: absolute; left: 82px; right: 82px; top: 306px; height: 615px; padding: 12px; background: #FCF9F3; border-radius: 6px; z-index: 6; box-shadow: 0 22px 48px rgba(38,28,18,0.14); }}
  .journal-mat {{ position: relative; width: 100%; height: 100%; overflow: hidden; border-radius: 3px; }}
  .journal-margin-tag {{ position: absolute; left: 24px; top: 24px; z-index: 12; padding: 6px 14px; background: rgba(252,249,243,0.95); color: #1D1916; border: 1px solid rgba(29,25,22,0.18); border-radius: 3px; font-size: 14px; font-weight: 700; letter-spacing: 0.15em; }}
  .jr-prose-wrap {{ position: absolute; left: 82px; right: 82px; top: 944px; }}
  .jr-kicker {{ font-size: 14px; font-weight: 800; letter-spacing: 0.17em; color: {pal['ink_accent']}; margin-bottom: 8px; }}
  .jr-headline {{ font-family: "Playfair Display", Georgia, serif; font-size: 35px; line-height: 1.17; font-weight: 700; color: #1D1916; }}
  .jr-pen-svg {{ display: block; width: 320px; height: 16px; margin-top: 6px; }}
  .jr-note-wrap {{ position: relative; min-height: 40px; margin-top: 10px; }}
  .jr-margin-note {{ font-family: "Playfair Display", Georgia, serif; font-style: italic; font-size: 24px; line-height: 1.30; color: {pal['sage']}; }}
  .jr-sage {{ color: {pal['sage']}; }}
  .jr-cta-spread {{ display: flex; flex-direction: column; gap: 10px; }}
  .jr-book-card {{ padding: 16px 24px; border-radius: 8px; color: #F7F4EC; }}
  .jr-bk-top {{ font-size: 12px; letter-spacing: 0.18em; color: rgba(247,244,236,0.88); font-weight: 700; margin-bottom: 4px; }}
  .jr-bk-title {{ font-family: "Playfair Display", Georgia, serif; font-size: 27px; font-weight: 700; margin-bottom: 4px; }}
  .jr-bk-sub {{ font-size: 17px; color: rgba(247,244,236,0.92); }}
  .jr-cta-pill {{ display: inline-block; padding: 9px 22px; border-radius: 999px; background: {pal['sage']}; color: #FCF9F3; font-size: 19px; font-weight: 600; }}
  .jr-site {{ font-size: 16px; color: rgba(29,25,22,0.74); font-weight: 600; }}

  /* ── Full-Bleed Architectural Split Diptych (`split_story`) ─────────────── */
  .split-stage.split-fullbleed {{ position: absolute; inset: 0; z-index: 5; overflow: hidden; }}
  .split-pane {{ position: absolute; left: 0; right: 0; overflow: hidden; }}
  .split-top {{ top: 0; height: 1920px; }}
  .split-bot {{ bottom: 0; height: 0; opacity: 0; border-top: 2px solid rgba(246,200,68,0.55); }}
  .sp-fade {{ position: absolute; inset: 0; opacity: 0; }}
  .sp-scrim {{ position: absolute; inset: 0; background: linear-gradient(180deg, rgba(8,10,14,0.68) 0%, rgba(8,10,14,0.14) 36%, rgba(8,10,14,0.74) 100%); }}
  .sp-scrim-bot {{ background: linear-gradient(180deg, rgba(8,10,14,0.34) 0%, rgba(8,10,14,0.12) 45%, rgba(8,10,14,0.82) 100%); }}
  .split-rule {{ position: absolute; left: 0; right: 0; top: 920px; height: 2px; background: #F6C844; z-index: 25; opacity: 0; display: flex; justify-content: center; align-items: center; }}
  .sp-rule-badge {{ padding: 7px 22px; border-radius: 999px; background: #101318; border: 1.5px solid #F6C844; color: #F7F1E3; font-size: 16px; font-weight: 800; letter-spacing: 0.14em; box-shadow: 0 8px 24px rgba(0,0,0,0.45); }}
  .sp-top-hdr {{ position: absolute; left: 72px; right: 72px; top: 278px; display: flex; justify-content: space-between; align-items: center; }}
  .cin-kicker {{ font-size: 16px; font-weight: 800; letter-spacing: 0.18em; color: {pal['accent']}; }}
  .cin-brand {{ font-size: 15px; font-weight: 700; color: rgba(248,247,242,0.82); padding: 4px 12px; border-radius: 999px; background: rgba(12,14,18,0.55); }}
  .sp-hero-lock {{ position: absolute; left: 72px; right: 72px; top: 960px; }}
  .sp-hero-head {{ font-size: 56px; font-weight: 900; line-height: 1.08; letter-spacing: -0.025em; color: #F8F7F2; text-shadow: 0 6px 24px rgba(0,0,0,0.75); }}
  .sp-hero-it {{ display: block; font-family: "Playfair Display", Georgia, serif; font-style: italic; font-weight: 700; color: #F6C844; margin-top: 6px; }}
  .sp-sand-card {{ position: absolute; left: 68px; right: 68px; top: 1004px; background: rgba(244,237,224,0.96); color: #191612; border-radius: 16px; padding: 26px 32px; display: flex; flex-direction: column; justify-content: center; gap: 10px; box-shadow: 0 24px 60px rgba(0,0,0,0.50); }}
  .sp-sand-card.sp-sand-shift {{ border-left: 8px solid {pal['sage']}; }}
  .sp-sand-head {{ font-family: "Playfair Display", Georgia, serif; font-size: 38px; line-height: 1.15; font-weight: 700; color: #161411; }}
  .sp-sand-sub {{ font-size: 22px; line-height: 1.35; color: rgba(25,22,18,0.84); font-weight: 500; }}
  .sp-book-name {{ font-family: "Playfair Display", Georgia, serif; font-size: 30px; font-weight: 700; color: #191612; }}
  .sp-cta-pill {{ align-self: flex-start; margin-top: 4px; padding: 10px 24px; border-radius: 999px; background: {pal['sage']}; color: #F7F4EC; font-size: 20px; font-weight: 700; }}

  /* ── Progressive 3-Step Blueprint Poster (`kinetic_poster`) ───────────────── */
  .kp-arch {{ position: absolute; left: 72px; right: 72px; top: 274px; height: 470px; border-radius: 26px 26px 14px 14px; overflow: hidden; border: 1.5px solid rgba(246,200,68,0.42); box-shadow: 0 26px 64px rgba(0,0,0,0.45); z-index: 6; }}
  .kp-arch-mat {{ position: relative; width: 100%; height: 100%; }}
  .kp-arch-scrim {{ position: absolute; inset: 0; background: linear-gradient(180deg, rgba(10,14,16,0.20) 0%, rgba(10,14,16,0.72) 100%); }}
  .kp-arch-badge {{ position: absolute; left: 24px; bottom: 22px; z-index: 10; padding: 7px 16px; border-radius: 999px; background: rgba(14,18,22,0.86); border: 1px solid {pal['accent']}; color: {pal['accent']}; font-size: 14px; font-weight: 800; letter-spacing: 0.16em; }}
  .kp-top-row {{ position: absolute; left: 72px; right: 72px; top: 772px; display: flex; justify-content: space-between; align-items: center; }}
  .kp-kicker {{ font-size: 15px; font-weight: 800; letter-spacing: 0.18em; color: {pal['accent']}; }}
  .kp-pills {{ display: flex; gap: 8px; }}
  .kp-pills span {{ padding: 4px 12px; border-radius: 999px; border: 1px solid rgba(248,247,242,0.25); color: rgba(248,247,242,0.52); font-size: 14px; font-weight: 800; }}
  .kp-pills span.on {{ background: {pal['accent']}; color: #161411; border-color: {pal['accent']}; }}
  .kp-pills span.done {{ background: rgba(38,208,124,0.22); color: #5CF0A7; border-color: rgba(38,208,124,0.55); }}
  .kp-hero {{ position: absolute; left: 72px; right: 72px; top: 828px; }}
  .kp-title {{ font-size: 54px; line-height: 1.08; font-weight: 900; color: #F8F7F2; letter-spacing: -0.025em; }}
  .kp-title em {{ display: block; font-family: "Playfair Display", Georgia, serif; font-style: italic; color: {pal['accent']}; font-weight: 700; margin-top: 6px; }}
  .kp-stack {{ position: absolute; left: 72px; right: 72px; top: 824px; display: flex; flex-direction: column; gap: 14px; }}
  .kp-step {{ display: flex; align-items: flex-start; gap: 18px; padding: 18px 22px; border-radius: 14px; background: rgba(12,16,20,0.58); border: 1px solid rgba(255,255,255,0.12); }}
  .kp-step.is-dim {{ opacity: 0.42; }}
  .kp-step.is-lit {{ opacity: 0.92; border-color: rgba(38,208,124,0.38); }}
  .kp-step.is-cur {{ opacity: 1; background: rgba(244,237,224,0.96); color: #191612; border-color: {pal['accent']}; box-shadow: 0 18px 40px rgba(0,0,0,0.38); }}
  .kp-num {{ flex: 0 0 44px; height: 44px; border-radius: 10px; background: rgba(246,200,68,0.18); color: {pal['accent']}; display: flex; align-items: center; justify-content: center; font-size: 18px; font-weight: 900; }}
  .kp-step.is-cur .kp-num {{ background: #191612; color: {pal['accent']}; }}
  .kp-hd {{ font-size: 25px; font-weight: 800; line-height: 1.2; }}
  .kp-sub {{ font-size: 18px; line-height: 1.32; opacity: 0.84; margin-top: 4px; }}
  .kp-cta-bar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 12px 18px; border-radius: 12px; background: rgba(12,16,20,0.78); border: 1px solid rgba(38,208,124,0.45); }}
  .kp-bk {{ font-size: 17px; font-weight: 700; color: #F7F4EC; }}
  .kp-cta-pill {{ padding: 8px 18px; border-radius: 999px; background: #26D07C; color: #07140D; font-size: 16px; font-weight: 800; white-space: nowrap; }}

  /* ── Frosted Translucent Spotlight Card (`data_pulse`) ───────────────────── */
  .dp-card {{ position: absolute; left: 68px; right: 68px; top: 470px; padding: 34px 36px; border-radius: 24px; background: rgba(14,18,24,0.78); backdrop-filter: blur(18px); border: 1px solid rgba(246,200,68,0.40); box-shadow: 0 32px 72px rgba(0,0,0,0.58); display: flex; flex-direction: column; gap: 16px; }}
  .dp-card.dp-card-shift {{ border-color: rgba(38,208,124,0.52); }}
  .dp-card.dp-card-guide {{ border-color: rgba(246,200,68,0.62); background: rgba(14,22,20,0.88); }}
  .dp-hdr {{ display: flex; justify-content: space-between; align-items: center; }}
  .dp-badge {{ padding: 6px 15px; border-radius: 999px; background: rgba(246,200,68,0.18); border: 1px solid {pal['accent']}; color: {pal['accent']}; font-size: 14px; font-weight: 800; letter-spacing: 0.14em; }}
  .dp-badge.dp-warn {{ background: rgba(255,107,91,0.18); border-color: #FF786B; color: #FFB2A9; }}
  .dp-badge.dp-sage {{ background: rgba(38,208,124,0.20); border-color: #26D07C; color: #5CF0A7; }}
  .dp-step {{ font-size: 14px; font-weight: 700; letter-spacing: 0.14em; color: rgba(248,247,242,0.68); }}
  .dp-kicker {{ font-size: 16px; font-weight: 800; letter-spacing: 0.16em; color: rgba(248,247,242,0.76); }}
  .dp-title {{ font-size: 46px; line-height: 1.10; font-weight: 900; color: #F8F7F2; letter-spacing: -0.02em; }}
  .dp-title em {{ display: block; font-family: "Playfair Display", Georgia, serif; font-style: italic; color: {pal['accent']}; font-weight: 700; margin-top: 6px; }}
  .dp-card-shift .dp-title em {{ color: #47DF94; }}
  .dp-note {{ font-size: 23px; line-height: 1.38; color: rgba(248,247,242,0.88); }}
  .dp-chips {{ display: flex; gap: 10px; flex-wrap: wrap; }}
  .dp-chips span {{ padding: 8px 16px; border-radius: 999px; background: rgba(38,208,124,0.16); border: 1px solid rgba(38,208,124,0.45); color: #DCFCE7; font-size: 18px; font-weight: 700; }}
  .dp-meter {{ width: 100%; height: 6px; border-radius: 999px; background: rgba(255,255,255,0.14); overflow: hidden; margin-top: 6px; }}
  .dp-fill {{ height: 100%; background: {pal['accent']}; border-radius: 999px; }}
  .dp-fill.dp-fill-sage {{ background: #26D07C; }}
  .dp-cta-wrap {{ display: flex; justify-content: flex-start; margin-top: 4px; }}

  /* ── Single-Track Synchronized Captions (Scenes 0-2 Only; Off on Book Scene) ── */
  #vo-karaoke {{
    position: absolute;
    left: 64px; right: 64px; top: 1475px;
    text-align: center; z-index: 65; pointer-events: none;
    padding: 12px 22px; border-radius: 18px;
    background: rgba(8,10,14,0.66); backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.08);
    font-size: 40px; font-weight: 900; line-height: 1.22; letter-spacing: -0.02em;
    color: {cap_color}; text-shadow: {cap_shadow};
    opacity: 0;
  }}
  #vo-karaoke .kw {{ display: inline-block; margin: 0 5px; opacity: 0.74; }}
  #vo-karaoke .kw.done {{ opacity: 1; }}
  #vo-karaoke .kw.on {{ color: {cap_hi}; opacity: 1; transform: scale(1.06); }}
</style>
</head>
<body>
  <div id="stage" data-composition-id="{comp_id}" data-topic="{_html.escape(topic)}"
       data-family="{family}" data-cues="{cues_attr}" data-start="0" data-duration="{total_s:.2f}"
       data-width="1080" data-height="1920" data-fps="{int(fps)}">
    {('<div class="journal-border-bg" data-layout-ignore></div>' if is_light else '')}
    {media_html}
    <div class="grain-overlay" data-layout-ignore><div id="grain-tex"></div></div>
    <div class="top-bar" data-layout-ignore><div id="story-bar-fill"></div></div>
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
