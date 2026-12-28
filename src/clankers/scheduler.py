from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta, timezone

from .config import Settings
from .runner import RunSummary, run_once
from .state import StateStore

RunOnceFn = Callable[[Settings, logging.Logger, StateStore], Awaitable[RunSummary]]


def next_scheduled_run(now: datetime, hour: int, minute: int) -> datetime:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if not 0 <= hour <= 23:
        raise ValueError("hour must be between 0 and 23")
    if not 0 <= minute <= 59:
        raise ValueError("minute must be between 0 and 59")
    now_utc = now.astimezone(timezone.utc)
    candidate = datetime.combine(
        now_utc.date(), time(hour=hour, minute=minute), tzinfo=timezone.utc
    )
    if candidate <= now_utc:
        candidate += timedelta(days=1)
    return candidate


async def daemon_loop(
    settings: Settings,
    logger: logging.Logger,
    state: StateStore,
    *,
    run_once_fn: RunOnceFn = run_once,
) -> None:
    hour, minute = settings.schedule_hour_minute
    while True:
        now = datetime.now(timezone.utc)
        next_run = next_scheduled_run(now, hour, minute)
        delay = max(0.0, (next_run - now).total_seconds())
        logger.info(
            "daemon_waiting",
            extra={
                "next_run_at": next_run.isoformat(),
                "sleep_seconds": round(delay, 3),
            },
        )
        await asyncio.sleep(delay)
        logger.info(
            "daemon_run_started",
            extra={"scheduled_for": next_run.isoformat()},
        )
        try:
            summary = await run_once_fn(settings, logger, state)
            logger.info("daemon_run_finished", extra=summary.to_fields())
        except Exception as exc:
            logger.error(
                "daemon_run_failed",
                extra={"error_type": type(exc).__name__, "error": str(exc)},
                exc_info=True,
            )
