from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass

from .clickup import ClickUpClient, ClickUpTask, is_closed_task, task_description
from .config import Settings
from .open_terminal import OpenTerminalClient
from .params import has_ai_marker, prepare_task
from .state import StateStore
from .telegram import TelegramClient, format_run_report


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    title: str
    relative_dir: str
    full_dir: str
    model: str
    thinking_level: str
    prompt: str


@dataclass
class RunSummary:
    fetched_tasks: int = 0
    matched_tasks: int = 0
    skipped_closed: int = 0
    skipped_processed: int = 0
    skipped_invalid: int = 0
    attempted: int = 0
    succeeded: int = 0
    failed: int = 0

    def to_fields(self) -> dict[str, int]:
        return asdict(self)


def prepare_specs(
    tasks: list[ClickUpTask],
    *,
    settings: Settings,
    state: StateStore,
    logger: logging.Logger,
) -> tuple[list[TaskSpec], RunSummary]:
    summary = RunSummary(fetched_tasks=len(tasks))
    specs: list[TaskSpec] = []
    for task in tasks:
        if is_closed_task(task):
            summary.skipped_closed += 1
            continue
        if not has_ai_marker(task.name):
            continue
        summary.matched_tasks += 1
        if state.is_processed(task.id):
            summary.skipped_processed += 1
            logger.debug(
                "task_already_processed",
                extra={"task_id": task.id, "title": task.name},
            )
            continue
        try:
            prepared = prepare_task(
                task_id=task.id,
                title=task.name,
                description=task_description(task),
                base_dir=settings.base_dir,
                default_model=settings.default_model,
                default_thinking_level=settings.default_thinking_level,
            )
        except ValueError as exc:
            summary.skipped_invalid += 1
            logger.error(
                "task_invalid",
                extra={
                    "task_id": task.id,
                    "title": task.name,
                    "error": str(exc),
                },
            )
            continue
        specs.append(
            TaskSpec(
                task_id=task.id,
                title=task.name,
                relative_dir=prepared.relative_dir,
                full_dir=prepared.full_dir,
                model=prepared.model,
                thinking_level=prepared.thinking_level,
                prompt=prepared.prompt,
            )
        )
    summary.attempted = len(specs)
    logger.info("tasks_filtered", extra=summary.to_fields())
    return specs, summary


async def _execute_task(
    spec: TaskSpec,
    *,
    provider: str,
    settings: Settings,
    state: StateStore,
    state_lock: asyncio.Lock,
    open_terminal: OpenTerminalClient,
    logger: logging.Logger,
) -> bool:
    logger.info(
        "task_started",
        extra={
            "task_id": spec.task_id,
            "title": spec.title,
            "dir": spec.full_dir,
            "model": spec.model,
            "thinking_level": spec.thinking_level,
            "provider": provider,
        },
    )
    try:
        await open_terminal.mkdir(spec.full_dir)
        result = await open_terminal.run_agent(
            provider=provider,
            cwd=spec.full_dir,
            model=spec.model,
            thinking_level=spec.thinking_level,
            prompt=spec.prompt,
            timeout_seconds=settings.task_timeout_seconds,
            settle_seconds=settings.acp_config_settle_seconds,
        )
        async with state_lock:
            state.mark_processed(spec.task_id)
    except Exception as exc:
        logger.error(
            "task_failed",
            extra={
                "task_id": spec.task_id,
                "title": spec.title,
                "dir": spec.full_dir,
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            exc_info=True,
        )
        return False
    logger.info(
        "task_completed",
        extra={
            "task_id": spec.task_id,
            "title": spec.title,
            "dir": spec.full_dir,
            "session_id": result.session_id,
            "stop_reason": result.stop_reason,
            "output": result.message,
        },
    )
    return True


async def execute_specs(
    specs: list[TaskSpec],
    *,
    provider: str,
    settings: Settings,
    state: StateStore,
    open_terminal: OpenTerminalClient,
    logger: logging.Logger,
) -> tuple[int, int]:
    semaphore = asyncio.Semaphore(settings.max_concurrency)
    directory_locks: dict[str, asyncio.Lock] = {}
    state_lock = asyncio.Lock()

    async def run_one(spec: TaskSpec) -> bool:
        directory_lock = directory_locks.setdefault(spec.full_dir, asyncio.Lock())
        async with directory_lock:
            async with semaphore:
                return await _execute_task(
                    spec,
                    provider=provider,
                    settings=settings,
                    state=state,
                    state_lock=state_lock,
                    open_terminal=open_terminal,
                    logger=logger,
                )

    results = await asyncio.gather(*(run_one(spec) for spec in specs))
    succeeded = sum(1 for ok in results if ok)
    return succeeded, len(results) - succeeded


async def run_once(
    settings: Settings,
    logger: logging.Logger,
    state: StateStore,
) -> RunSummary:
    logger.info(
        "run_started",
        extra={
            "base_dir": settings.base_dir,
            "max_concurrency": settings.max_concurrency,
            "default_model": settings.default_model,
            "default_thinking_level": settings.default_thinking_level,
        },
    )
    async with (
        ClickUpClient(settings, logger=logger) as clickup,
        OpenTerminalClient(settings, logger=logger) as open_terminal,
    ):
        tasks = await clickup.list_tasks()
        specs, summary = prepare_specs(
            tasks, settings=settings, state=state, logger=logger
        )
        if specs:
            provider = await open_terminal.select_agent_provider()
            succeeded, failed = await execute_specs(
                specs,
                provider=provider,
                settings=settings,
                state=state,
                open_terminal=open_terminal,
                logger=logger,
            )
            summary.succeeded = succeeded
            summary.failed = failed
        logger.info("run_completed", extra=summary.to_fields())
        await _notify_telegram(settings, logger, summary)
        return summary


async def _notify_telegram(
    settings: Settings, logger: logging.Logger, summary: RunSummary
) -> None:
    report = format_run_report(
        fetched_tasks=summary.fetched_tasks,
        matched_tasks=summary.matched_tasks,
        succeeded=summary.succeeded,
        failed=summary.failed,
    )
    try:
        async with TelegramClient(settings, logger=logger) as telegram:
            await telegram.send_message(report)
    except Exception as exc:
        logger.error(
            "telegram_notify_failed",
            extra={
                "error_type": type(exc).__name__,
                "error": str(exc),
            },
            exc_info=True,
        )
