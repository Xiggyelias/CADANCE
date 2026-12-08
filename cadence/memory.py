"""Memory guard.

On a 1 GB VPS the thing that kills a scheduler is not steady-state usage, it
is a spike — a reel render and a feed backfill landing in the same minute, the
OOM killer picking the Python process, and the queue silently stopping.

So: before any expensive job, ask whether there is headroom. If not, defer it
to the next tick rather than risk the process. Deferral is always safe here —
every job is idempotent and the queue is in SQLite, not in memory.
"""
from __future__ import annotations

import gc
import os
import threading
from typing import Any

from .config import settings
from .db import log_event

_lock = threading.Lock()
_state_lock = threading.Lock()
_warned_at = 0.0
_over_budget_proceeding = False


def rss_mb() -> float:
    try:
        import psutil

        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except Exception:
        try:
            with open("/proc/self/statm") as fh:
                pages = int(fh.read().split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
        except Exception:
            return 0.0


def system_memory() -> dict[str, float]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        return {
            "total_mb": round(vm.total / 1048576, 1),
            "available_mb": round(vm.available / 1048576, 1),
            "percent": vm.percent,
            "swap_total_mb": round(sw.total / 1048576, 1),
            "swap_used_mb": round(sw.used / 1048576, 1),
        }
    except Exception:
        return {}


def headroom_ok(need_mb: int = 60) -> bool:
    """Is it safe to start a job that may allocate `need_mb`?

    The host's free memory decides this, not our own RSS. RSS on a long-lived
    CPython process is a high-water mark: memory freed after a reel render
    stays in the allocator's arenas instead of going back to the OS, so RSS
    rises across the process's life and effectively never falls. Treating it
    as a hard stop meant one spike wedged the renderer *permanently* — every
    tick deferred, nothing moved from 'planned' to 'ready', the planner kept
    topping the queue up, and only a restart cleared it. The ceiling still
    guards against our own runaway growth, but it cannot veto work on a host
    that demonstrably has room.
    """
    global _warned_at, _over_budget_proceeding
    import time

    ceiling = settings().max_rss_mb
    sysmem = system_memory()
    available = sysmem.get("available_mb") if sysmem else None

    # The host is genuinely short. Refuse whatever our own RSS says — this is
    # the case the guard exists for, and deferring really is safe here.
    if available is not None and available < need_mb * 1.5:
        with _state_lock:
            _over_budget_proceeding = False
        if time.time() - _warned_at > 300:
            _warned_at = time.time()
            log_event(
                f"deferring work: only {available:.0f} MB free on the host",
                level="warn", scope="memory",
            )
        return False

    current = rss_mb()
    if current + need_mb <= ceiling:
        with _state_lock:
            _over_budget_proceeding = False
        return True

    reclaim()  # drop rebuildable caches, not just a bare gc.collect()
    current = rss_mb()
    if current + need_mb <= ceiling:
        with _state_lock:
            _over_budget_proceeding = False
        return True

    # Over our own ceiling. Proceed anyway when the host has room to spare,
    # rather than stall the queue forever on a number that cannot come down.
    if available is not None and available >= need_mb * 4:
        with _state_lock:
            should_log = not _over_budget_proceeding
            _over_budget_proceeding = True
        if should_log:
            projected = current + need_mb
            log_event(
                f"projected RSS {projected:.0f} MB exceeds the {ceiling} MB process budget, "
                f"but the host has {available:.0f} MB free — proceeding",
                level="info", scope="memory",
            )
        return True

    with _state_lock:
        _over_budget_proceeding = False
    if time.time() - _warned_at > 300:
        _warned_at = time.time()
        log_event(
            f"deferring work: RSS {current:.0f} MB + {need_mb} MB would pass "
            f"the {ceiling} MB ceiling",
            level="warn", scope="memory",
        )
    return False


def reclaim() -> float:
    """Drop caches we can rebuild, then collect. Returns MB freed."""
    before = rss_mb()
    with _lock:
        try:
            from .content import brand

            brand._font_cache.clear()
        except Exception:
            pass
        gc.collect()
    freed = before - rss_mb()
    if freed > 1:
        log_event(f"reclaimed {freed:.1f} MB", scope="memory")
    return freed


def snapshot() -> dict[str, Any]:
    return {
        "rss_mb": round(rss_mb(), 1),
        "ceiling_mb": settings().max_rss_mb,
        "system": system_memory(),
    }
