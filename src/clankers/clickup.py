from __future__ import annotations

import asyncio
import logging
from types import TracebackType
from typing import Self, cast
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .config import Settings
from .errors import ClickUpError

_CLOSED_STATUS_NAMES = frozenset({"done", "closed", "complete", "completed"})


class ClickUpTeam(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    name: str = ""


class ClickUpStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: str = ""
    type: str | None = None


class ClickUpTask(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    name: str
    description: str | None = None
    markdown_description: str | None = None
    text_content: str | None = None
    status: ClickUpStatus
    date_updated: str | None = None
    parent: str | None = None


class _TeamsResponse(BaseModel):
    teams: list[ClickUpTeam] = Field(default_factory=list)


class _TasksResponse(BaseModel):
    tasks: list[ClickUpTask] = Field(default_factory=list)
    last_page: bool | None = None


def task_description(task: ClickUpTask) -> str:
    if task.markdown_description:
        return task.markdown_description
    if task.description:
        return task.description
    if task.text_content:
        return task.text_content
    return ""


def is_closed_task(task: ClickUpTask) -> bool:
    if task.status.type is not None:
        return task.status.type.lower() == "closed"
    return task.status.status.strip().lower() in _CLOSED_STATUS_NAMES


class ClickUpClient:
    def __init__(
        self,
        settings: Settings,
        *,
        logger: logging.Logger,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._logger = logger
        self._client = httpx.AsyncClient(
            base_url=settings.clickup_base_url,
            headers={
                "Authorization": settings.clickup_api_key.get_secret_value(),
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(30.0),
            transport=transport,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> object:
        try:
            response = await self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ClickUpError(f"ClickUp request failed: {path}: {exc}") from exc
        if response.is_error:
            body = response.text[:500]
            raise ClickUpError(
                f"ClickUp request failed with HTTP {response.status_code} "
                f"for {path}: {body}"
            )
        try:
            return cast(object, response.json())
        except ValueError as exc:
            raise ClickUpError(f"ClickUp returned invalid JSON for {path}") from exc

    async def list_teams(self) -> list[ClickUpTeam]:
        payload = await self._get("/team")
        try:
            parsed = _TeamsResponse.model_validate(payload)
        except ValueError as exc:
            raise ClickUpError(f"Invalid ClickUp teams response: {exc}") from exc
        return parsed.teams

    async def list_tasks_for_team(
        self,
        team_id: str,
        *,
        max_pages: int = 1000,
    ) -> list[ClickUpTask]:
        quoted_team_id = quote(team_id, safe="")
        tasks: list[ClickUpTask] = []
        page = 0
        while True:
            payload = await self._get(
                f"/team/{quoted_team_id}/task",
                params={
                    "include_closed": "false",
                    "subtasks": "true",
                    "include_markdown_description": "true",
                    "page": str(page),
                },
            )
            try:
                parsed = _TasksResponse.model_validate(payload)
            except ValueError as exc:
                raise ClickUpError(
                    f"Invalid ClickUp tasks response for team {team_id}: {exc}"
                ) from exc
            tasks.extend(parsed.tasks)
            if parsed.last_page is True or not parsed.tasks:
                break
            page += 1
            if page >= max_pages:
                raise ClickUpError(
                    f"ClickUp task pagination exceeded {max_pages} pages for team {team_id}"
                )
        return tasks

    async def list_tasks(self) -> list[ClickUpTask]:
        teams = await self.list_teams()
        self._logger.info(
            "clickup_teams_fetched",
            extra={"team_count": len(teams), "team_ids": [team.id for team in teams]},
        )
        per_team = await asyncio.gather(
            *(self.list_tasks_for_team(team.id) for team in teams)
        )
        deduped: dict[str, ClickUpTask] = {}
        for group in per_team:
            for task in group:
                deduped.setdefault(task.id, task)
        tasks = list(deduped.values())
        self._logger.info(
            "clickup_tasks_fetched",
            extra={"team_count": len(teams), "task_count": len(tasks)},
        )
        return tasks
