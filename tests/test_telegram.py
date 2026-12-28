from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable

import httpx
import pytest

from clankers.config import Settings
from clankers.errors import TelegramError
from clankers.telegram import TelegramClient, format_run_report


def test_format_run_report() -> None:
    report = format_run_report(
        fetched_tasks=12, matched_tasks=3, succeeded=2, failed=1
    )
    assert report == (
        "Clankers run report\n"
        "Tasks fetched: 12\n"
        "Matching #AI tasks: 3\n"
        "Tasks run successfully: 2\n"
        "Tasks failed: 1"
    )


def test_telegram_send_message(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(
        TELEGRAM_BOT_TOKEN="12345:secret-token",
        TELEGRAM_USER_ID="5103455773",
        TELEGRAM_API_BASE_URL="https://telegram.test",
    )
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    async def run() -> None:
        async with TelegramClient(
            settings,
            logger=logging.getLogger("test"),
            transport=httpx.MockTransport(handler),
        ) as client:
            await client.send_message("hello report")

    asyncio.run(run())
    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert request.url.path == "/bot12345:secret-token/sendMessage"
    assert json.loads(request.content) == {
        "chat_id": "5103455773",
        "text": "hello report",
    }


def test_telegram_http_error(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(
        TELEGRAM_BOT_TOKEN="12345:secret-token",
        TELEGRAM_USER_ID="5103455773",
        TELEGRAM_API_BASE_URL="https://telegram.test",
    )
    transport = httpx.MockTransport(
        lambda request: httpx.Response(401, text="Unauthorized 12345:secret-token")
    )

    async def run() -> None:
        async with TelegramClient(
            settings, logger=logging.getLogger("test"), transport=transport
        ) as client:
            with pytest.raises(TelegramError, match="HTTP 401") as exc_info:
                await client.send_message("hello")
            assert "secret-token" not in str(exc_info.value)

    asyncio.run(run())


def test_telegram_network_error_sanitized(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(
        TELEGRAM_BOT_TOKEN="12345:secret-token",
        TELEGRAM_USER_ID="5103455773",
        TELEGRAM_API_BASE_URL="https://telegram.test",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"failed to connect to {request.url} with 12345:secret-token",
            request=request,
        )

    async def run() -> None:
        async with TelegramClient(
            settings,
            logger=logging.getLogger("test"),
            transport=httpx.MockTransport(handler),
        ) as client:
            with pytest.raises(TelegramError) as exc_info:
                await client.send_message("hello")
            assert "secret-token" not in str(exc_info.value)

    asyncio.run(run())


def test_telegram_rejected_and_invalid_json(
    make_settings: Callable[..., Settings],
) -> None:
    settings = make_settings(
        TELEGRAM_BOT_TOKEN="12345:secret-token",
        TELEGRAM_USER_ID="5103455773",
        TELEGRAM_API_BASE_URL="https://telegram.test",
    )

    async def run_with(response: httpx.Response) -> TelegramError:
        transport = httpx.MockTransport(lambda request: response)
        async with TelegramClient(
            settings, logger=logging.getLogger("test"), transport=transport
        ) as client:
            try:
                await client.send_message("hello")
            except TelegramError as exc:
                return exc
        raise AssertionError("expected TelegramError")

    rejected = asyncio.run(
        run_with(httpx.Response(200, json={"ok": False, "description": "bad"}))
    )
    assert "not accepted" in str(rejected)

    invalid = asyncio.run(run_with(httpx.Response(200, text="not json")))
    assert "invalid JSON" in str(invalid)
