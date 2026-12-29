from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import httpx
import pytest

from clankers.clickup import ClickUpClient, is_closed_task
from clankers.config import Settings
from clankers.errors import ClickUpError


def _task_json(task_id: str, name: str, status_type: str = "open") -> dict[str, object]:
    return {
        "id": task_id,
        "name": name,
        "description": "desc",
        "status": {"status": "done" if status_type == "closed" else "to do", "type": status_type},
    }


def test_clickup_fetches_teams_tasks_paginates_and_dedupes(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(CLICKUP_BASE_URL="https://clickup.test/api/v2")
    seen_pages: dict[str, list[str]] = {"t1": [], "t2": []}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "cu-test-token"
        path = request.url.path
        if path == "/api/v2/team":
            return httpx.Response(
                200,
                json={"teams": [{"id": "t1", "name": "One"}, {"id": "t2", "name": "Two"}]},
            )
        if path == "/api/v2/team/t1/task":
            assert request.url.params["include_closed"] == "false"
            assert request.url.params["subtasks"] == "true"
            assert request.url.params["include_markdown_description"] == "true"
            page = request.url.params["page"]
            seen_pages["t1"].append(page)
            if page == "0":
                return httpx.Response(
                    200, json={"tasks": [_task_json("a", "A")], "last_page": False}
                )
            return httpx.Response(
                200, json={"tasks": [_task_json("b", "B")], "last_page": True}
            )
        if path == "/api/v2/team/t2/task":
            seen_pages["t2"].append(request.url.params["page"])
            return httpx.Response(
                200,
                json={
                    "tasks": [
                        _task_json("b", "B duplicate"),
                        _task_json("c", "Closed", status_type="closed"),
                    ],
                    "last_page": True,
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> list[dict[str, object]]:
        async with ClickUpClient(
            settings,
            logger=logging.getLogger("test"),
            transport=httpx.MockTransport(handler),
        ) as client:
            tasks = await client.list_tasks()
            return [
                {"id": task.id, "name": task.name, "closed": is_closed_task(task)}
                for task in tasks
            ]

    result = asyncio.run(run())
    assert seen_pages == {"t1": ["0", "1"], "t2": ["0"]}
    assert result == [
        {"id": "a", "name": "A", "closed": False},
        {"id": "b", "name": "B", "closed": False},
        {"id": "c", "name": "Closed", "closed": True},
    ]


def test_clickup_http_error(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings()
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, text="Invalid token")
    )

    async def run() -> None:
        async with ClickUpClient(
            settings, logger=logging.getLogger("test"), transport=transport
        ) as client:
            with pytest.raises(ClickUpError, match="HTTP 401"):
                await client.list_teams()

    asyncio.run(run())


def test_clickup_invalid_json(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings()
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="not json"))

    async def run() -> None:
        async with ClickUpClient(
            settings, logger=logging.getLogger("test"), transport=transport
        ) as client:
            with pytest.raises(ClickUpError, match="invalid JSON"):
                await client.list_teams()

    asyncio.run(run())


def test_task_description_prefers_markdown_with_links() -> None:
    from clankers.clickup import ClickUpTask, task_description

    task = ClickUpTask.model_validate(
        {
            "id": "1",
            "name": "x",
            "status": {"status": "to do", "type": "open"},
            "description": "See the docs",
            "markdown_description": "See the [docs](https://example.com/docs)",
            "text_content": "See the docs",
        }
    )
    assert task_description(task) == "See the [docs](https://example.com/docs)"


def test_is_closed_task_without_type() -> None:
    from clankers.clickup import ClickUpTask

    done = ClickUpTask.model_validate(
        {"id": "1", "name": "x", "status": {"status": "done"}}
    )
    open_task = ClickUpTask.model_validate(
        {"id": "2", "name": "y", "status": {"status": "in progress"}}
    )
    typed_open = ClickUpTask.model_validate(
        {"id": "3", "name": "z", "status": {"status": "done", "type": "open"}}
    )
    assert is_closed_task(done) is True
    assert is_closed_task(open_task) is False
    assert is_closed_task(typed_open) is False
