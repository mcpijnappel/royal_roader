"""APScheduler wrapper for per-story daily/weekly Royal Road sync jobs."""

from __future__ import annotations

import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app import config, db, sync_service

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


def _get_timezone() -> ZoneInfo:
    try:
        return ZoneInfo(config.TZ)
    except ZoneInfoNotFoundError:
        logger.warning("Unknown TZ '%s', falling back to UTC", config.TZ)
        return ZoneInfo("UTC")


def _job_id(story_id: int) -> str:
    return f"story_sync_{story_id}"


async def _run_scheduled_story(story_id: int) -> None:
    try:
        await sync_service.sync_story(story_id, trigger="scheduled")
    except sync_service.SyncConflictError:
        logger.info("Skipping scheduled sync for story %s: already running", story_id)
    except sync_service.StoryNotFoundError:
        logger.info("Scheduled story %s no longer exists", story_id)


def start_scheduler() -> None:
    """Create and start the AsyncIOScheduler if not already running."""
    if not config.is_server_scheduler_enabled():
        logger.info(
            "Server-side scheduler disabled (set ENABLE_SERVER_SCHEDULER=true to enable)."
        )
        return
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler(timezone=_get_timezone())
    if not _scheduler.running:
        _scheduler.start()
    sync_jobs_from_db()


def shutdown_scheduler() -> None:
    """Stop the scheduler cleanly on application shutdown."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
    _scheduler = None


def sync_jobs_from_db() -> None:
    """Reconcile APScheduler cron jobs with stories stored in SQLite."""
    if _scheduler is None:
        return

    for job in _scheduler.get_jobs():
        if job.id.startswith("story_sync_"):
            job.remove()

    if not config.is_server_scheduler_enabled():
        return

    tz = _get_timezone()
    for story in db.list_stories():
        if not story["enabled"]:
            continue
        schedule_type = story["schedule_type"]
        hour = int(story["schedule_hour"])
        minute = int(story["schedule_minute"])
        day = int(story["schedule_day"])

        if schedule_type == "daily":
            trigger = CronTrigger(hour=hour, minute=minute, timezone=tz)
        elif schedule_type == "weekly":
            trigger = CronTrigger(day_of_week=day, hour=hour, minute=minute, timezone=tz)
        else:
            continue

        _scheduler.add_job(
            _run_scheduled_story,
            trigger=trigger,
            args=[story["id"]],
            id=_job_id(story["id"]),
            name=f"Sync {story['title']}",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
            misfire_grace_time=3600,
        )


def get_next_run_time(story_id: int) -> str | None:
    """Return ISO timestamp of the next scheduled check for a story, or None."""
    if _scheduler is None:
        return None
    job = _scheduler.get_job(_job_id(story_id))
    if job is None or job.next_run_time is None:
        return None
    return job.next_run_time.isoformat(timespec="seconds")
