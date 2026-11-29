"""Cadence — an autonomous Instagram growth & creative storytelling engine.

Design architecture:
  1. Lightweight built-in core (~150 MB RSS, 1 vCPU / 1 GB VPS friendly) using
     SQLite WAL, APScheduler, Pillow, and FFmpeg — with zero required broker or
     heavy runtime dependencies.
  2. Creative full-bleed HyperFrames mode (optional local Chromium or sidecar
     worker) paired with neural `edge-tts` WordBoundary narration and palette
     GIF export.
  3. Defaults to Instagram's official Graph API + Audio API. An opt-in private
     adapter exists behind an explicit feature flag and risk notice.
  4. Fails closed: `dry_run=true`, `autopilot=false`, `ad_dry_run=true`, and an
     approval queue stay active until deliberately enabled.
"""

__version__ = "1.1.0"
__all__ = ["__version__"]
