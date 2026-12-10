"""Pluggable text generation.

Three providers, one interface. The default is `offline`: a template engine
that needs no key, no network and no money, and produces captions that are
honestly fine — because the hard part of an Instagram caption is structure (hook
→ payoff → CTA), and structure is exactly what templates are good at.

Switch to `anthropic` or `openai` when you want the copy to have more range.
The calling code never changes.
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from ..config import settings
from ..db import log_event

_PACE_LOCK = threading.Lock()
_LAST_CALL_TS = 0.0
_MIN_CALL_GAP_S = 1.4
_HTTP_TIMEOUT = 18.0


class LLMError(RuntimeError):
    pass


def complete(prompt: str, *, system: str = "", max_tokens: int = 900,
             temperature: float = 0.8) -> str:
    cfg = settings()
    if not cfg.ai_enabled:
        return ""
    # Try the configured provider, then any other one that has a key. A single
    # provider is a single point of failure, and not a theoretical one: the
    # pinned Gemini model answered 503 "currently experiencing high demand" on
    # every call for an afternoon, and with nowhere to go every Reel that day
    # fell back to a stitched template script. A second key turns an outage at
    # one vendor into a slightly different voice instead of a worse Reel.
    for provider in _provider_chain(cfg):
        try:
            out = _dispatch(provider, prompt, system, max_tokens, temperature)
        except Exception as exc:
            log_event(f"LLM provider {provider} failed: {exc}",
                      level="warn", scope="llm")
            continue
        if str(out or "").strip():
            if provider != cfg.llm_provider.lower():
                log_event(f"LLM answered from the {provider} fallback",
                          scope="llm")
            return out
    return ""


# Preference order for the fallback, after whatever is configured. Groq is
# first because its free tier is an advertised product with published limits -
# 30 requests a minute - rather than an unofficial proxy in front of someone
# else's paid model, which is the only kind of "free API" this account can
# actually build on.
_FALLBACK_ORDER = ("gemini", "groq", "anthropic", "openai")


def has_key(provider: str) -> bool:
    """Is this provider configured well enough to be worth a call?"""
    cfg = settings()
    p = str(provider or "").lower()
    if p == "anthropic":
        return bool(cfg.anthropic_api_key)
    if p == "gemini":
        return bool(cfg.gemini_api_key)
    if p == "groq":
        return bool(cfg.groq_api_key)
    if p in ("openai", "openai_compat"):
        return bool(cfg.openai_api_key) or "localhost" in cfg.openai_base_url
    if p == "ollama":
        return True
    return False


def _provider_chain(cfg: Any) -> list[str]:
    configured = str(cfg.llm_provider or "").lower()
    # Only if it can actually answer. Keeping a keyless configured provider at
    # the head of the chain spends a request and a round trip to be told what
    # the config already said.
    chain = ([configured] if configured and configured != "offline"
             and has_key(configured) else [])
    for p in _FALLBACK_ORDER:
        if p != configured and has_key(p):
            chain.append(p)
    return chain


def _dispatch(provider: str, prompt: str, system: str,
              max_tokens: int, temperature: float) -> str:
    if provider == "anthropic":
        return _anthropic(prompt, system, max_tokens, temperature)
    if provider == "gemini":
        s = settings()
        return _openai(
            prompt, system, max_tokens, temperature,
            key=s.gemini_api_key,
            base="https://generativelanguage.googleapis.com/v1beta/openai",
            model=s.gemini_model,
        )
    if provider == "groq":
        s = settings()
        return _openai(
            prompt, system, max_tokens, temperature,
            key=s.groq_api_key,
            base="https://api.groq.com/openai/v1",
            model=s.groq_model,
        )
    if provider in ("openai", "openai_compat", "ollama"):
        return _openai(prompt, system, max_tokens, temperature)
    return ""


def complete_json(prompt: str, *, system: str = "", max_tokens: int = 1200) -> Any:
    """Ask for JSON and actually get it. Returns None if the provider is
    offline or the response can't be parsed — callers must handle None."""
    raw = complete(
        prompt + "\n\nRespond with JSON only. No prose, no code fences.",
        system=system,
        max_tokens=max_tokens,
        temperature=0.6,
    )
    if not raw:
        return None
    return _extract_json(raw)


def _extract_json(raw: str) -> Any:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", raw, re.S)
    if fence:
        raw = fence.group(1).strip()
    try:
        return json.loads(raw)
    except ValueError:
        pass
    # Last resort: grab the outermost {...} or [...]
    for opener, closer in (("{", "}"), ("[", "]")):
        i, j = raw.find(opener), raw.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(raw[i : j + 1])
            except ValueError:
                continue
    return None


def _anthropic(prompt: str, system: str, max_tokens: int, temperature: float) -> str:
    import httpx

    key = settings().anthropic_api_key
    if not key:
        raise LLMError("ANTHROPIC_API_KEY is not set")
    body: dict[str, Any] = {
        "model": settings().anthropic_model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "user", "content": prompt}],
    }
    if system:
        body["system"] = system
    with httpx.Client(timeout=httpx.Timeout(_HTTP_TIMEOUT, connect=5.0)) as c:
        r = c.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json=body,
        )
        r.raise_for_status()
        data = r.json()
    parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
    return "".join(parts).strip()


def _openai(prompt: str, system: str, max_tokens: int, temperature: float, *,
            key: str | None = None, base: str | None = None, model: str | None = None) -> str:
    import httpx

    s = settings()
    api_key = s.openai_api_key if key is None else key
    base_url = (s.openai_base_url if base is None else base).rstrip("/")
    model_name = s.openai_model if model is None else model
    msgs = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}
    ]
    headers = {"content-type": "application/json"}
    if api_key:
        headers["authorization"] = f"Bearer {api_key}"
    # `data` must exist even if every attempt is retried away, or the return
    # below raises UnboundLocalError and complete() swallows that into "",
    # hiding the real HTTP error. That is what made a rate-limited key look
    # exactly like a working one producing empty output.
    data: dict[str, Any] | None = None
    attempts = 2
    with httpx.Client(timeout=httpx.Timeout(_HTTP_TIMEOUT, connect=5.0)) as c:
        for attempt in range(attempts):
            with _PACE_LOCK:
                global _LAST_CALL_TS
                wait = _MIN_CALL_GAP_S - (time.monotonic() - _LAST_CALL_TS)
                if wait > 0:
                    time.sleep(wait)
                _LAST_CALL_TS = time.monotonic()
            r = c.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model_name,
                    "messages": msgs,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                },
            )
            # Was `attempt < 2` against range(2): both 0 and 1 satisfy it, so
            # the final attempt retried instead of surfacing the status.
            if r.status_code in (429, 502, 503, 504) and attempt < attempts - 1:
                retry_hdr = r.headers.get("retry-after", "")
                delay = float(retry_hdr) if retry_hdr.isdigit() else (2.5 * (attempt + 1))
                time.sleep(min(10.0, delay))
                continue
            r.raise_for_status()
            data = r.json()
            break
    if data is None:
        raise RuntimeError(
            f"{base_url} gave no usable response after {attempts} attempts")
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"unexpected response shape from {base_url}: {exc}") from exc


def available() -> bool:
    """Is a real (non-offline) model reachable?"""
    cfg = settings()
    if not cfg.ai_enabled:
        return False
    # Any provider in the chain counts. Reporting "unavailable" because the
    # configured one has no key, while a second key sits right there, is how a
    # working fallback goes unused.
    return any(has_key(p) for p in _provider_chain(cfg))
