"""APScheduler configuration and mode job registration for the trading worker."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from apscheduler.schedulers.asyncio import AsyncIOScheduler  # type: ignore[import-untyped]

from shared.schemas.aliases import Mode

__all__ = [
    "DEFAULT_COALESCE",
    "DEFAULT_MAX_INSTANCES",
    "DEFAULT_MISFIRE_GRACE_TIME_SEC",
    "SCHEDULER_TIMEZONE",
    "create_scheduler",
    "register_interval_job",
    "register_mode_job",
]

SCHEDULER_TIMEZONE = "Asia/Kolkata"
DEFAULT_COALESCE = True
DEFAULT_MAX_INSTANCES = 1
DEFAULT_MISFIRE_GRACE_TIME_SEC = 30
_INTERVAL_TRIGGER = "interval"


def create_scheduler() -> AsyncIOScheduler:
    """Create the worker AsyncIOScheduler pinned to Asia/Kolkata timezone."""
    return AsyncIOScheduler(
        timezone=SCHEDULER_TIMEZONE,
        job_defaults={
            "coalesce": DEFAULT_COALESCE,
            "max_instances": DEFAULT_MAX_INSTANCES,
            "misfire_grace_time": DEFAULT_MISFIRE_GRACE_TIME_SEC,
        },
    )


def register_interval_job(
    scheduler: AsyncIOScheduler,
    job_id: str,
    seconds: int,
    job_fn: Callable[[], Awaitable[object]],
) -> None:
    """Register or replace a named periodic interval job on the worker scheduler."""
    scheduler.add_job(
        job_fn,
        _INTERVAL_TRIGGER,
        seconds=seconds,
        id=job_id,
        replace_existing=True,
    )


def register_mode_job(
    scheduler: AsyncIOScheduler,
    mode: Mode,
    cycle_seconds: int,
    cycle_fn: Callable[[], Awaitable[None]],
) -> None:
    """Register or replace an interval cycle job for one trading mode."""
    scheduler.add_job(
        cycle_fn,
        _INTERVAL_TRIGGER,
        seconds=cycle_seconds,
        id=f"cycle_{mode}",
        replace_existing=True,
    )
