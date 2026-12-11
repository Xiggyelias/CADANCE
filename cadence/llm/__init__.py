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
# Generous, because completions run while Chrome and ffmpeg are rendering and
# a starved host reads slowly. A tight timeout here silently downgrades every
# Reel to the offline template weaver.
_HTTP_TIMEOUT = 45.0

# Hosted preview models go 503 ("high demand") for hours at a time. When that
# happens we must not keep paying the full timeout on every call — one Reel
# costs a dozen completions and the pipeline grinds to a halt. So a model that
# answers 503/429/timeout is benched briefly and the next model in the chain
# takes the work. This is what kept the storyline writer offline: the configured
# model was permanently overloaded and every story silently fell back to the
# template weaver.
_MODEL_COOLDOWN_S = 420.0
_MODEL_DOWN_UNTIL: dict[str, float] = {}
_MODEL_STRIKES: dict[str, int] = {}
_HEALTH_LOCK = threading.Lock()
_RETRY_STATUS = (429, 500, 502, 503, 504)
# A read timeout usually means this machine is busy (Chrome and ffmpeg are
# rendering), not that the model is down. Benching the whole chain on those
# would hand storytelling back to the offline template weaver — the very
# failure this module exists to prevent. So load errors get a second chance
# and only a repeated failure benches the model; an explicit 503/429/404 is
# the model's own answer and benches it at once.
_TIMEOUT_STRIKES = 2


class LLMError(RuntimeError):
    pass


def _model_benched(model: str) -> bool:
    if not model:
        return False
    with _HEALTH_LOCK:
        until = _MODEL_DOWN_UNTIL.get(model, 0.0)
        if until > time.monotonic():
            return True
        if until:
            _MODEL_DOWN_UNTIL.pop(model, None)
    return False


def _bench_model(model: str, why: str, *, soft: bool = False) -> None:
    """Bench a model. `soft` failures (timeouts) need repeating before they count."""
    if not model:
        return
    with _HEALTH_LOCK:
        if soft:
            strikes = _MODEL_STRIKES.get(model, 0) + 1
            _MODEL_STRIKES[model] = strikes
            if strikes < _TIMEOUT_STRIKES:
                return
        first = model not in _MODEL_DOWN_UNTIL
        _MODEL_DOWN_UNTIL[model] = time.monotonic() + _MODEL_COOLDOWN_S
        _MODEL_STRIKES.pop(model, None)
    if first:
        log_event(
            f"model {model} benched for {int(_MODEL_COOLDOWN_S)}s ({why}); trying the next in the chain",
            level="warn", scope="llm",
        )


def _clear_strikes(model: str) -> None:
    with _HEALTH_LOCK:
        _MODEL_STRIKES.pop(model, None)


def model_chain(primary: str) -> list[str]:
    """The configured model first, then operator-supplied fallbacks."""
    out: list[str] = []
    for name in [primary, *str(settings().llm_model_fallbacks or "").split(",")]:
        name = str(name or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def model_health() -> dict[str, Any]:
    """Which models are currently benched, for the dashboard/health endpoint."""
    now = time.monotonic()
    with _HEALTH_LOCK:
        benched = {m: round(u - now, 1) for m, u in _MODEL_DOWN_UNTIL.items() if u > now}
    cfg = settings()
    primary = {
        "gemini": cfg.gemini_model, "groq": cfg.groq_model,
        "anthropic": cfg.anthropic_model, "openai": cfg.openai_model,
    }.get(cfg.llm_provider.lower(), cfg.openai_model)
    chain = model_chain(primary)
    providers = [p for p in _provider_chain(cfg) if has_key(p)]
    return {
        "provider": cfg.llm_provider,
        "chain": chain,
        "benched": benched,
        # True when nothing is left to try: either no provider holds a key, or
        # every model in the chain is sitting out. While this is true the
        # scripts come from the offline templates, which is a real change in
        # what gets published and was invisible before.
        "offline": (not providers) or all(m in benched for m in chain),
        "providers": providers,
    }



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

def complete(prompt: str, *, system: str = "", max_tokens: int = 900,
             temperature: float = 0.8) -> str:
    """Walk the configured providers, and each provider's own model chain.

    Two fallbacks, nested. `_provider_chain` picks the providers that actually
    hold a key, so a benched Gemini hands over to Groq rather than dropping
    the whole call to the offline template engine; inside a provider,
    `_openai` walks `model_chain` so a 503 or a retired model name moves down
    to the next model instead of failing the request.
    """
    cfg = settings()
    if not cfg.ai_enabled:
        return ""
    chain = _provider_chain(cfg)
    if not chain:
        return ""
    last = ""
    for provider in chain:
        try:
            out = _dispatch(provider, prompt, system, max_tokens, temperature)
            if out:
                return out
            last = f"{provider}: empty completion"
        except Exception as exc:
            last = f"{provider}: {exc}"
            log_event(f"LLM provider {provider} failed, trying the next: {exc}",
                      level="warn", scope="llm")
    log_event(f"every LLM provider failed, falling back offline - {last}",
              level="warn", scope="llm")
    return ""


def complete_json(
    prompt: str,
    *,
    system: str = "",
    max_tokens: int = 1200,
    temperature: float = 0.6,
) -> Any:
    """Ask for JSON and actually get it. Returns None if the provider is
    offline or the response can't be parsed — callers must handle None."""
    raw = complete(
        prompt + "\n\nRespond with JSON only. No prose, no code fences.",
        system=system,
        max_tokens=max_tokens,
        temperature=temperature,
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

    chain = model_chain(model_name)
    live = [m for m in chain if not _model_benched(m)] or chain[-1:]
    last_err = "no model attempted"

    with httpx.Client(timeout=httpx.Timeout(_HTTP_TIMEOUT, connect=6.0)) as c:
        for model in live:
            for attempt in range(2):
                with _PACE_LOCK:
                    global _LAST_CALL_TS
                    wait = _MIN_CALL_GAP_S - (time.monotonic() - _LAST_CALL_TS)
                    if wait > 0:
                        time.sleep(wait)
                    _LAST_CALL_TS = time.monotonic()
                try:
                    r = c.post(
                        f"{base_url}/chat/completions",
                        headers=headers,
                        json={
                            "model": model,
                            "messages": msgs,
                            "max_tokens": max_tokens,
                            "temperature": temperature,
                        },
                    )
                except httpx.HTTPError as exc:
                    last_err = f"{model}: {type(exc).__name__}"
                    if attempt == 0:
                        # Busy host, most likely. Give it one more go before
                        # moving down the chain.
                        time.sleep(1.5)
                        continue
                    _bench_model(model, "network timeout", soft=True)
                    break
                if r.status_code in _RETRY_STATUS:
                    last_err = f"{model}: HTTP {r.status_code}"
                    if attempt == 0 and r.status_code == 429:
                        hdr = r.headers.get("retry-after", "")
                        time.sleep(min(8.0, float(hdr) if hdr.isdigit() else 2.5))
                        continue
                    # Overloaded or erroring: bench it and move down the chain.
                    _bench_model(model, f"HTTP {r.status_code}")
                    break
                if r.status_code >= 400:
                    # 400/401/404 are configuration faults, not load. A 404 means
                    # the model name is wrong or retired — bench it so the chain
                    # moves on instead of failing every call for the rest of the run.
                    last_err = f"{model}: HTTP {r.status_code} {r.text[:120]}"
                    if r.status_code == 404:
                        _bench_model(model, "model not available")
                        break
                    raise LLMError(last_err)
                try:
                    payload = r.json()
                    text = (payload["choices"][0]["message"]["content"] or "").strip()
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    last_err = f"{model}: unreadable response ({type(exc).__name__})"
                    break
                if not text:
                    last_err = f"{model}: empty completion"
                    break
                _clear_strikes(model)
                return text

    raise LLMError(f"all models exhausted — {last_err}")


def available() -> bool:
    """Is a real (non-offline) model reachable?"""
    cfg = settings()
    if not cfg.ai_enabled:
        return False
    # Any provider in the chain counts. Reporting "unavailable" because the
    # configured one has no key, while a second key sits right there, is how a
    # working fallback goes unused.
    return any(has_key(p) for p in _provider_chain(cfg))
