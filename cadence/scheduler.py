"""The autonomous loop.

APScheduler in-process rather than Celery + Redis: this workload is a handful
of jobs a minute, and Celery's broker alone would cost more RAM than the whole
application. A single BackgroundScheduler with a one-thread pool keeps the
concurrency model honest — only one heavy job can ever run at a time, which is
exactly what a 1 vCPU box wants.

`max_instances=1` and `coalesce=True` on every job mean a slow render can never
pile up behind itself: missed runs collapse into one.
"""
from __future__ import annotations

import atexit
import datetime as dt
from typing import Any

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler

from . import flags, pipeline, studio
from .config import settings
from .db import log_event

_scheduler: BackgroundScheduler | None = None

JOBS: list[dict[str, Any]] = [
    {"id": "watchdog",     "fn": pipeline.job_watchdog,     "minutes": 15,
     "desc": "Recover posts that fell out of the pipeline"},
    {"id": "publish", "grace": 3600,      "fn": pipeline.job_publish,      "minutes": 2,
     "desc": "Publish posts that are due and approved"},
    {"id": "facebook_crosspost", "fn": pipeline.job_facebook_crosspost, "minutes": 2,
     "desc": "Cross-post eligible Reels to linked Facebook Pages"},
    {"id": "token_health", "fn": pipeline.job_token_health, "minutes": 60,
     "desc": "Verify saved Instagram token expiry"},
    {"id": "render", "executor": "heavy",       "fn": pipeline.job_render,       "minutes": 10,
     "desc": "Render media for upcoming slots"},
    {"id": "funnel",       "fn": pipeline.job_funnel,       "minutes": 5,
     "desc": "Comment-to-DM funnel"},
    {"id": "triage",       "fn": pipeline.job_triage,       "minutes": 20,
     "desc": "Classify and answer comments"},
    {"id": "measure",      "fn": pipeline.job_measure,      "minutes": 120,
     "desc": "Pull insights from Instagram"},
    {"id": "ingest", "executor": "heavy",       "fn": pipeline.job_ingest,       "minutes": 180,
     "desc": "Poll the blog and atomise new posts"},
    {"id": "plan",         "fn": pipeline.job_plan,         "minutes": 180,
     "desc": "Top up the content queue"},
    {"id": "learn",        "fn": pipeline.job_learn,        "minutes": 360,
     "desc": "Fold results into the strategy model"},
    {"id": "audio",        "fn": pipeline.job_audio,        "minutes": 240,
     "desc": "Refresh the trending-audio cache"},
    {"id": "recycle", "executor": "heavy",      "fn": pipeline.job_recycle,      "minutes": 1440,
     "desc": "Re-cut proven old posts into new formats"},
    {"id": "ads_sync",     "fn": pipeline.job_ads_sync,     "minutes": 60,
     "desc": "Sync paid-ad metrics and attribution"},
    {"id": "ads_optimize", "fn": pipeline.job_ads_optimize, "minutes": 240,
     "desc": "Run autonomous paid-ad rules (stop-loss, scale, fatigue)"},
    {"id": "ads_plan",     "fn": pipeline.job_ads_plan,     "minutes": 360,
     "desc": "Refresh blog-first and book-sales ad funnels"},
    {"id": "backup", "executor": "heavy",       "fn": pipeline.job_backup,       "minutes": 1440,
     "desc": "Back up the database"},
    {"id": "studio", "executor": "heavy", "fn": studio.job_studio, "minutes": 360, "first": 5,
     "desc": "Make and queue game Reels, and return their results"},
    {"id": "housekeeping", "executor": "heavy", "fn": pipeline.job_housekeeping, "minutes": 720,
     "desc": "Sweep old media, checkpoint the database"},
]


def _wrap(job_id: str, fn):
    def runner():
        try:
            result = fn()
            if result and any(
                isinstance(v, int) and v > 0 for v in result.values()
            ):
                log_event(f"job {job_id}: {result}", scope="scheduler")
        except Exception as exc:
            log_event(f"job {job_id} crashed: {exc}", level="error", scope="scheduler")

    runner.__name__ = f"job_{job_id}"
    return runner


def start() -> BackgroundScheduler:
    global _scheduler
    if _scheduler and _scheduler.running:
        return _scheduler

    # Two pools, not one.
    #
    # A HyperFrames reel takes 90-150 seconds. On a single worker, that render
    # sits in front of the publish tick, the DM funnel and comment triage —
    # and because `coalesce=True` collapses every run missed meanwhile, those
    # jobs do not catch up afterwards, they simply skip. At 1-2 posts a day
    # nobody notices. At the six-post daily ceiling the renderer is busy and
    # publishing silently starves, which is exactly what "it stopped" looks
    # like from outside.
    #
    # `heavy` runs the long media work. `default` stays free for the short,
    # time-critical jobs so a publish due now goes out now.
    sched = BackgroundScheduler(
        executors={
            "default": ThreadPoolExecutor(max_workers=2),
            "heavy": ThreadPoolExecutor(max_workers=1),
        },
        job_defaults={
            "coalesce": True,
            "max_instances": 1,
            "misfire_grace_time": 600,
        },
        timezone="UTC",
    )

    for job in JOBS:
        sched.add_job(
            _wrap(job["id"], job["fn"]),
            "interval",
            minutes=job["minutes"],
            id=job["id"],
            name=job["desc"],
            jitter=min(60, job["minutes"] * 3),
            executor=job.get("executor", "default"),
            # A publish that was due while a render ran must still fire, so
            # the time-critical jobs get a longer grace than the default.
            misfire_grace_time=job.get("grace", 600),
            # Most jobs wait one full interval; "first" starts a long one soon after a deploy.
            **({"next_run_time": dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=job["first"])} if "first" in job else {}),
        )

    sched.start()
    _scheduler = sched
    atexit.register(stop)

    mode = "DRY RUN" if flags.dry_run() else "LIVE"
    if not flags.dry_run():
        try:
            pipeline.reconcile_all_accounts(force=True)
        except Exception as exc:
            log_event(f"startup IG reconciliation deferred: {exc}", level="warn", scope="scheduler")
    log_event(f"scheduler started in {mode} with {len(JOBS)} jobs", scope="scheduler")
    return sched


def stop() -> None:
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        log_event("scheduler stopped", scope="scheduler")
    _scheduler = None


def status() -> dict[str, Any]:
    if not _scheduler or not _scheduler.running:
        return {"running": False, "jobs": []}
    jobs = []
    for job in _scheduler.get_jobs():
        jobs.append({
            "id": job.id,
            "name": job.name,
            "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
        })
    return {"running": True, "jobs": jobs}


def run_now(job_id: str) -> dict[str, Any]:
    """Fire a job immediately, outside its schedule. Used by the dashboard."""
    spec = next((j for j in JOBS if j["id"] == job_id), None)
    if not spec:
        return {"error": f"unknown job {job_id!r}"}
    try:
        return {"ok": True, "result": spec["fn"]()}
    except Exception as exc:
        log_event(f"manual run of {job_id} failed: {exc}", level="error", scope="scheduler")
        return {"ok": False, "error": str(exc)}


def pause(job_id: str) -> bool:
    if _scheduler and _scheduler.get_job(job_id):
        _scheduler.pause_job(job_id)
        return True
    return False


def resume(job_id: str) -> bool:
    if _scheduler and _scheduler.get_job(job_id):
        _scheduler.resume_job(job_id)
        return True
    return False
