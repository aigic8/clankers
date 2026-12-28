from __future__ import annotations

import logging
from types import TracebackType
from typing import Self, cast

import httpx

from .config import Settings
from .errors import TelegramError


def format_run_report(
    *,
    fetched_tasks: int,
    matched_tasks: int,
    succeeded: int,
    failed: int,
) -> str:
    return (
        "Clankers run report\n"
        f"Tasks fetched: {fetched_tasks}\n"
        f"Matching #AI tasks: {matched_tasks}\n"
        f"Tasks run successfully: {succeeded}\n"
        f"Tasks failed: {failed}"
    )


class TelegramClient:
    def __init__(
        self,
        settings: Settings,
        *,
        logger: logging.Logger,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._logger = logger
        self._token = settings.telegram_bot_token.get_secret_value()
        self._user_id = settings.telegram_user_id
        self._client = httpx.AsyncClient(
            base_url=settings.telegram_api_base_url,
            headers={"Accept": "application/json"},
            timeout=httpx.Timeout(15.0),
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

    def _sanitize(self, text: str) -> str:
        return text.replace(self._token, "***")

    async def send_message(self, text: str) -> None:
        path = f"/bot{self._token}/sendMessage"
        try:
            response = await self._client.post(
                path,
                json={"chat_id": self._user_id, "text": text},
            )
        except httpx.HTTPError as exc:
            safe_error = self._sanitize(str(exc))
            raise TelegramError(
                f"Telegram sendMessage request failed: {type(exc).__name__}: {safe_error}"
            ) from exc
        if response.is_error:
            body = self._sanitize(response.text[:500])
            raise TelegramError(
                f"Telegram sendMessage failed with HTTP {response.status_code}: {body}"
            )
        try:
            payload: object = cast(object, response.json())
        except ValueError as exc:
            raise TelegramError("Telegram sendMessage returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise TelegramError("Telegram sendMessage returned an invalid response")
        raw_response = cast(dict[object, object], payload)
        if raw_response.get("ok") is not True:
            raise TelegramError(
                f"Telegram sendMessage was not accepted: {self._sanitize(str(raw_response)[:500])}"
            )
        self._logger.info(
            "telegram_message_sent",
            extra={"telegram_user_id": self._user_id, "text_length": len(text)},
        )
