"""APScheduler orchestrator for scheduled scraping, processing, email, and memory."""

from __future__ import annotations

import logging
import traceback

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .agents import scraper, processor, email, memory, preference
from .config import PrismConfig
from .schedule_utils import parse_email_time

log = logging.getLogger("prism.orchestrator")


async def run_scrape_and_process() -> None:
    """Scheduled job: scrape then process all."""
    try:
        await scraper.run_scrape_pipeline()
        await processor.run_all_processors()
    except Exception:
        log.error("scrape_and_process failed:\n%s", traceback.format_exc())


async def run_daily_email() -> None:
    """Scheduled job: send daily brief."""
    try:
        await email.send_daily_brief()
    except Exception:
        log.error("daily_email failed:\n%s", traceback.format_exc())


async def run_memory_maintenance() -> None:
    """Scheduled job: compact, prune, and evolve interests."""
    try:
        await memory.compact_memory()
        await memory.cluster_topics()
        await memory.prune_old()
        await preference.evolve_interests()
    except Exception:
        log.error("memory_maintenance failed:\n%s", traceback.format_exc())


def create_scheduler(config: PrismConfig) -> AsyncIOScheduler:
    """Create and configure the APScheduler."""
    scheduler = AsyncIOScheduler(timezone=config.schedule.timezone)

    hour, minute = 8, 0
    if config.schedule.daily_email_time:
        try:
            hour, minute = parse_email_time(config.schedule.daily_email_time)
        except ValueError as exc:
            log.warning(
                "Invalid daily_email_time `%s`: %s. Falling back to 08:00.",
                config.schedule.daily_email_time,
                exc,
            )

    scheduler.add_job(
        run_scrape_and_process,
        IntervalTrigger(hours=config.schedule.scrape_interval_hours),
        id="scrape_and_process",
        name="Scrape and process articles",
    )

    scheduler.add_job(
        run_daily_email,
        CronTrigger(hour=hour, minute=minute),
        id="daily_email",
        name="Send daily email brief",
    )

    scheduler.add_job(
        run_memory_maintenance,
        CronTrigger(day_of_week="sun", hour=3),
        id="memory_maintenance",
        name="Weekly memory maintenance",
    )

    return scheduler
