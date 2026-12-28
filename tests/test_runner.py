from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from pathlib import Path
from typing import cast

from clankers.clickup import ClickUpTask
from clankers.config import Settings
from clankers.open_terminal import AgentRunResult, OpenTerminalClient
from clankers.runner import TaskSpec, execute_specs, prepare_specs
from clankers.state import StateStore


def _task(
    task_id: str,
    name: str,
    *,
    description: str = "",
    status_type: str = "open",
    status_name: str = "to do",
) -> ClickUpTask:
    return ClickUpTask.model_validate(
        {
            "id": task_id,
            "name": name,
            "description": description,
            "status": {"status": status_name, "type": status_type},
        }
    )


def test_prepare_specs_filters_and_parses(
    make_settings: Callable[..., Settings], tmp_path: Path
) -> None:
    settings = make_settings(BASE_DIR="/root/ws")
    state = StateStore(tmp_path / "state.json")
    state.load()
    state.mark_processed("processed")
    tasks = [
        _task("closed", "#AI closed", status_type="closed", status_name="done"),
        _task("ignored", "No marker"),
        _task("processed", "#AI already done"),
        _task("invalid", "#AI bad dir", description="dir: ../escape\n"),
        _task(
            "valid",
            "#AI valid",
            description="dir: app\nmodel: custom/m\nthinking_level: low\n\nDo it\n",
        ),
        _task("fallback", "#ai no dir", description="Just body"),
    ]
    specs, summary = prepare_specs(
        tasks,
        settings=settings,
        state=state,
        logger=logging.getLogger("test"),
    )
    assert summary.fetched_tasks == 6
    assert summary.skipped_closed == 1
    assert summary.matched_tasks == 4
    assert summary.skipped_processed == 1
    assert summary.skipped_invalid == 1
    assert summary.attempted == 2
    assert [spec.task_id for spec in specs] == ["valid", "fallback"]

    valid, fallback = specs
    assert valid.full_dir == "/root/ws/app"
    assert valid.model == "custom/m"
    assert valid.thinking_level == "low"
    assert valid.prompt.startswith("# #AI valid\n\n## Description\n\nDo it")
    assert fallback.full_dir == "/root/ws/ai-no-dir-fallback"
    assert fallback.model == "test-model"
    assert fallback.thinking_level == "high"


def _spec(task_id: str, directory: str) -> TaskSpec:
    return TaskSpec(
        task_id=task_id,
        title=task_id,
        relative_dir=directory.rsplit("/", 1)[-1],
        full_dir=directory,
        model="m",
        thinking_level="high",
        prompt=f"prompt-{task_id}",
    )


class _FakeOpenTerminal:
    def __init__(self, *, fail_dir: str | None = None, delay: float = 0.02) -> None:
        self.fail_dir = fail_dir
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.active_by_dir: dict[str, int] = {}
        self.max_active_by_dir: dict[str, int] = {}
        self.mkdir_paths: list[str] = []

    async def mkdir(self, path: str) -> None:
        self.mkdir_paths.append(path)

    async def run_agent(
        self,
        *,
        provider: str,
        cwd: str,
        model: str,
        thinking_level: str,
        prompt: str,
        timeout_seconds: float,
        settle_seconds: float,
    ) -> AgentRunResult:
        assert provider == "test-provider"
        assert model == "m"
        assert thinking_level == "high"
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        self.active_by_dir[cwd] = self.active_by_dir.get(cwd, 0) + 1
        self.max_active_by_dir[cwd] = max(
            self.max_active_by_dir.get(cwd, 0), self.active_by_dir[cwd]
        )
        try:
            await asyncio.sleep(self.delay)
            if self.fail_dir == cwd:
                raise RuntimeError("agent failed")
            return AgentRunResult(session_id="s", stop_reason="end_turn", message=prompt)
        finally:
            self.active -= 1
            self.active_by_dir[cwd] -= 1


def test_execute_specs_concurrency_and_directory_lock(
    make_settings: Callable[..., Settings], tmp_path: Path
) -> None:
    settings = make_settings(BASE_DIR="/root/ws", MAX_CONCURRENCY=3)
    state_path = tmp_path / "state.json"
    state = StateStore(state_path)
    state.load()
    fake = _FakeOpenTerminal()
    specs = [
        _spec("a1", "/root/ws/a"),
        _spec("a2", "/root/ws/a"),
        _spec("b", "/root/ws/b"),
        _spec("c", "/root/ws/c"),
        _spec("d", "/root/ws/d"),
        _spec("e", "/root/ws/e"),
    ]

    succeeded, failed = asyncio.run(
        execute_specs(
            specs,
            provider="test-provider",
            settings=settings,
            state=state,
            open_terminal=cast(OpenTerminalClient, fake),
            logger=logging.getLogger("test"),
        )
    )
    assert (succeeded, failed) == (6, 0)
    assert fake.max_active <= 3
    assert max(fake.max_active_by_dir.values()) == 1
    assert sorted(fake.mkdir_paths) == sorted(spec.full_dir for spec in specs)
    reloaded = StateStore(state_path)
    reloaded.load()
    assert reloaded.processed_task_ids == frozenset(spec.task_id for spec in specs)


def test_execute_specs_failure_is_not_marked_processed(
    make_settings: Callable[..., Settings], tmp_path: Path
) -> None:
    settings = make_settings()
    state_path = tmp_path / "state.json"
    state = StateStore(state_path)
    state.load()
    fake = _FakeOpenTerminal(fail_dir="/root/ws/fail")
    specs = [_spec("ok", "/root/ws/ok"), _spec("fail", "/root/ws/fail")]

    succeeded, failed = asyncio.run(
        execute_specs(
            specs,
            provider="test-provider",
            settings=settings,
            state=state,
            open_terminal=cast(OpenTerminalClient, fake),
            logger=logging.getLogger("test"),
        )
    )
    assert (succeeded, failed) == (1, 1)
    reloaded = StateStore(state_path)
    reloaded.load()
    assert reloaded.processed_task_ids == frozenset({"ok"})
