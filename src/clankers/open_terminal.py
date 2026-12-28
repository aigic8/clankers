from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from dataclasses import dataclass
from types import TracebackType
from typing import Literal, Self, cast
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from . import __version__
from .config import Settings
from .errors import AcpError, OpenTerminalError

JsonRpcId = int | str


def _as_object_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    raw = cast(dict[object, object], value)
    result: dict[str, object] = {}
    for key, item in raw.items():
        if isinstance(key, str):
            result[key] = item
    return result


def _parse_json_object(text: str) -> dict[str, object]:
    try:
        decoded: object = cast(object, json.loads(text))
    except ValueError as exc:
        raise AcpError(f"Invalid JSON in ACP message: {exc}") from exc
    parsed = _as_object_dict(decoded)
    if parsed is None:
        raise AcpError("ACP message must be a JSON object")
    return parsed


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _jsonrpc_id(value: object) -> JsonRpcId | None:
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def choose_permission_option(params: object) -> str | None:
    params_dict = _as_object_dict(params)
    raw_options = params_dict.get("options") if params_dict is not None else None
    options: list[object] = (
        cast(list[object], raw_options) if isinstance(raw_options, list) else []
    )
    allow_always: str | None = None
    allow_once: str | None = None
    for raw_option in options:
        option = _as_object_dict(raw_option)
        if option is None:
            continue
        option_id = _optional_str(option.get("optionId"))
        if option_id is None:
            continue
        kind = _optional_str(option.get("kind"))
        if kind == "allow_always" and allow_always is None:
            allow_always = option_id
        elif kind == "allow_once" and allow_once is None:
            allow_once = option_id
    return allow_always or allow_once


class _AgentEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1)
    name: str = ""
    available: bool = False
    error: str | None = None


class _AgentsPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    protocol_version: int | None = None
    agents: list[_AgentEntry] = Field(default_factory=list)


class _AgentSessionPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1)
    agent: str = ""
    cwd: str = ""
    running: bool = True
    protocol_version: int | None = None


class _CreateSessionBody(BaseModel):
    model_config = ConfigDict(extra="ignore")
    request_id: str
    cwd: str
    instructions: str = ""
    approval_mode: Literal["ask", "auto", "full"] = "full"
    mcp_servers: list[object] = Field(default_factory=list)


class ConfigOptionItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    value: str | None = None
    name: str | None = None
    options: list[ConfigOptionItem] | None = None


class ConfigOption(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    id: str
    name: str | None = None
    category: str | None = None
    type: str | None = None
    current_value: str | None = Field(default=None, alias="currentValue")
    options: list[ConfigOptionItem] = Field(default_factory=list)


_CONFIG_OPTIONS_ADAPTER: TypeAdapter[list[ConfigOption]] = TypeAdapter(
    list[ConfigOption]
)


class NativeModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    model_id: str = Field(alias="modelId")
    name: str | None = None


class NativeModels(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    available_models: list[NativeModel] = Field(
        default_factory=list, alias="availableModels"
    )
    current_model_id: str | None = Field(default=None, alias="currentModelId")


class InitializeResult(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    protocol_version: int = Field(alias="protocolVersion")


class NewSessionResult(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    session_id: str = Field(alias="sessionId")
    config_options: list[ConfigOption] = Field(
        default_factory=list, alias="configOptions"
    )
    models: NativeModels | None = None


class PromptResult(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    stop_reason: str = Field(alias="stopReason")


@dataclass(frozen=True)
class AgentSessionHandle:
    session_id: str
    chat_id: str


@dataclass(frozen=True)
class AgentRunResult:
    session_id: str
    stop_reason: str
    message: str


def flatten_config_choices(items: list[ConfigOptionItem]) -> list[tuple[str, str]]:
    choices: list[tuple[str, str]] = []
    for item in items:
        if item.options:
            choices.extend(flatten_config_choices(item.options))
        elif item.value is not None:
            choices.append((item.value, item.name or item.value))
    return choices


def find_model_config_option(options: list[ConfigOption]) -> ConfigOption | None:
    for option in options:
        if option.category == "model" or option.id == "model":
            return option
    return None


def find_thought_level_config_option(
    options: list[ConfigOption],
) -> ConfigOption | None:
    for option in options:
        if option.type == "select" and (
            option.category == "thought_level"
            or option.id in {"thought_level", "thoughtLevel"}
        ):
            return option
    return None


class AcpConnection:
    def __init__(
        self,
        *,
        ws: ClientConnection,
        logger: logging.Logger,
        label: str,
    ) -> None:
        self._ws = ws
        self._logger = logger
        self._label = label
        self.session_id = ""
        self._next_id = 0
        self._input_sequence = 0
        self._send_lock = asyncio.Lock()
        self._pending: dict[JsonRpcId, asyncio.Future[object]] = {}
        self._reader_task: asyncio.Task[None] | None = None
        self._request_tasks: set[asyncio.Task[None]] = set()
        self._closed_error: OpenTerminalError | None = None
        self._config_options: list[ConfigOption] = []
        self._message_parts: list[str] = []

    def start_reader(self) -> None:
        if self._reader_task is None:
            self._reader_task = asyncio.create_task(
                self._reader_loop(), name=f"acp-reader-{self._label}"
            )

    async def close(self) -> None:
        if self._closed_error is None:
            self._closed_error = OpenTerminalError("ACP connection closed")
        reader = self._reader_task
        current = asyncio.current_task()
        if reader is not None and reader is not current:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reader
        request_tasks = list(self._request_tasks)
        for task in request_tasks:
            task.cancel()
        if request_tasks:
            await asyncio.gather(*request_tasks, return_exceptions=True)
        self._fail_pending(OpenTerminalError("ACP connection closed"))

    def _fail_pending(self, error: Exception) -> None:
        pending = list(self._pending.values())
        self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(error)

    async def _send_rpc(self, payload: dict[str, object]) -> None:
        if self._closed_error is not None:
            raise self._closed_error
        data = json.dumps(payload, separators=(",", ":")) + "\n"
        async with self._send_lock:
            self._input_sequence += 1
            frame = {
                "type": "input",
                "sequence": self._input_sequence,
                "data": data,
            }
            try:
                await self._ws.send(json.dumps(frame, separators=(",", ":")))
            except ConnectionClosed as exc:
                error = OpenTerminalError(
                    f"Open Terminal WebSocket closed while sending: code={exc.code} reason={exc.reason}"
                )
                self._closed_error = error
                raise error from exc

    async def request(self, method: str, params: dict[str, object]) -> object:
        if self._closed_error is not None:
            raise self._closed_error
        self._next_id += 1
        request_id = self._next_id
        future: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": method,
                    "params": params,
                }
            )
            return await future
        finally:
            self._pending.pop(request_id, None)

    async def _reader_loop(self) -> None:
        try:
            while True:
                raw = await self._ws.recv()
                text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
                frame = _parse_json_object(text)
                frame_type = frame.get("type")
                if frame_type == "output":
                    data = frame.get("data")
                    if not isinstance(data, str):
                        raise AcpError("Open Terminal output frame has non-string data")
                    message = _parse_json_object(data.strip())
                    self._handle_message(message)
                elif frame_type == "exit":
                    code = frame.get("code")
                    error_text = _optional_str(frame.get("error"))
                    raise OpenTerminalError(
                        f"Open Terminal agent exited (code={code!r}, error={error_text!r})"
                    )
                elif frame_type == "ack":
                    continue
                else:
                    self._logger.debug(
                        "open_terminal_unknown_frame",
                        extra={"session_label": self._label, "frame_type": frame_type},
                    )
        except asyncio.CancelledError:
            raise
        except ConnectionClosed as exc:
            self._closed_error = OpenTerminalError(
                f"Open Terminal WebSocket closed: code={exc.code} reason={exc.reason}"
            )
            self._fail_pending(self._closed_error)
        except Exception as exc:
            self._closed_error = (
                exc if isinstance(exc, OpenTerminalError) else OpenTerminalError(str(exc))
            )
            self._fail_pending(self._closed_error)

    def _handle_message(self, message: dict[str, object]) -> None:
        method = _optional_str(message.get("method"))
        request_id = _jsonrpc_id(message.get("id"))
        if method is None and request_id is not None:
            self._handle_response(request_id, message)
            return
        if method is not None and request_id is not None:
            task = asyncio.create_task(
                self._handle_agent_request(request_id, method, message.get("params")),
                name=f"acp-request-{method}",
            )
            self._request_tasks.add(task)
            task.add_done_callback(self._request_tasks.discard)
            return
        if method is not None:
            self._handle_notification(method, message.get("params"))
            return
        self._logger.debug(
            "acp_unrecognized_message",
            extra={"session_label": self._label, "keys": sorted(message)},
        )

    def _handle_response(self, request_id: JsonRpcId, message: dict[str, object]) -> None:
        future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return
        error = _as_object_dict(message.get("error"))
        if error is not None:
            code = error.get("code")
            text = _optional_str(error.get("message")) or "unknown error"
            data = error.get("data")
            detail = f" ({data!r})" if data is not None else ""
            future.set_exception(AcpError(f"ACP request failed ({code!r}): {text}{detail}"))
            return
        future.set_result(cast(object, message.get("result")))

    def _handle_notification(self, method: str, params: object) -> None:
        if method != "session/update":
            self._logger.debug(
                "acp_notification",
                extra={"session_label": self._label, "method": method},
            )
            return
        params_dict = _as_object_dict(params)
        if params_dict is None:
            return
        update = _as_object_dict(params_dict.get("update"))
        if update is None:
            return
        kind = _optional_str(update.get("sessionUpdate"))
        if kind == "config_option_update":
            raw_options = update.get("configOptions")
            if raw_options is not None:
                try:
                    self._apply_config_options(raw_options)
                except AcpError as exc:
                    self._logger.warning(
                        "acp_invalid_config_option_update",
                        extra={"session_label": self._label, "error": str(exc)},
                    )
            return
        if kind == "agent_message_chunk":
            content = _as_object_dict(update.get("content"))
            if content is not None and content.get("type") == "text":
                text = _optional_str(content.get("text"))
                if text is not None:
                    self._message_parts.append(text)
                    self._logger.debug(
                        "acp_agent_message_chunk",
                        extra={"session_label": self._label, "chunk_length": len(text)},
                    )
            return
        if kind in {"tool_call", "tool_call_update"}:
            self._logger.info(
                "acp_tool_update",
                extra={
                    "session_label": self._label,
                    "update_kind": kind,
                    "tool_call_id": _optional_str(update.get("toolCallId")),
                    "title": _optional_str(update.get("title")),
                    "tool_kind": _optional_str(update.get("kind")),
                    "status": _optional_str(update.get("status")),
                },
            )
            return
        self._logger.debug(
            "acp_session_update",
            extra={"session_label": self._label, "update_kind": kind},
        )

    async def _handle_agent_request(
        self, request_id: JsonRpcId, method: str, params: object
    ) -> None:
        try:
            if method == "session/request_permission":
                result = self._permission_result(params)
                await self._send_rpc(
                    {"jsonrpc": "2.0", "id": request_id, "result": result}
                )
                return
            await self._send_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method not supported by clankers: {method}",
                    },
                }
            )
            self._logger.warning(
                "acp_unsupported_agent_request",
                extra={"session_label": self._label, "method": method},
            )
        except (OpenTerminalError, ConnectionClosed) as exc:
            self._logger.debug(
                "acp_agent_request_reply_failed",
                extra={
                    "session_label": self._label,
                    "method": method,
                    "error": str(exc),
                },
            )

    def _permission_result(self, params: object) -> dict[str, object]:
        chosen = choose_permission_option(params)
        if chosen is None:
            self._logger.warning(
                "acp_permission_not_approved",
                extra={"session_label": self._label},
            )
            return {"outcome": {"outcome": "cancelled"}}
        self._logger.info(
            "acp_permission_auto_approved",
            extra={"session_label": self._label, "option_id": chosen},
        )
        return {"outcome": {"outcome": "selected", "optionId": chosen}}

    def _apply_config_options(self, raw_options: object) -> None:
        if not isinstance(raw_options, list):
            raise AcpError("ACP configOptions must be a list")
        try:
            parsed = _CONFIG_OPTIONS_ADAPTER.validate_python(raw_options)
        except ValueError as exc:
            raise AcpError(f"Invalid ACP configOptions: {exc}") from exc
        self._config_options = parsed

    def _maybe_apply_config_options(self, raw_result: object) -> None:
        result = _as_object_dict(raw_result)
        if result is None:
            return
        raw_options = result.get("configOptions")
        if raw_options is not None:
            self._apply_config_options(raw_options)

    async def initialize(self) -> None:
        raw = await self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "clankers", "version": __version__},
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
            },
        )
        try:
            result = InitializeResult.model_validate(raw)
        except ValueError as exc:
            raise AcpError(f"Invalid ACP initialize result: {exc}") from exc
        if result.protocol_version != 1:
            raise AcpError(
                f"ACP agent requires unsupported protocol version {result.protocol_version}"
            )

    async def new_session(self, cwd: str) -> NewSessionResult:
        raw = await self.request("session/new", {"cwd": cwd, "mcpServers": []})
        try:
            result = NewSessionResult.model_validate(raw)
        except ValueError as exc:
            raise AcpError(f"Invalid ACP session/new result: {exc}") from exc
        self.session_id = result.session_id
        if result.config_options:
            self._config_options = result.config_options
        return result

    async def _select_config_option(
        self,
        option: ConfigOption,
        desired: str,
        label: str,
        *,
        settle_seconds: float,
        wait_after: bool,
    ) -> None:
        choices = flatten_config_choices(option.options)
        values = [value for value, _ in choices]
        if desired not in values:
            available = ", ".join(values) if values else "(none)"
            raise AcpError(
                f"Requested {label} {desired!r} is not offered by the ACP agent. "
                f"Available: {available}"
            )
        if option.current_value == desired:
            return
        raw = await self.request(
            "session/set_config_option",
            {
                "sessionId": self.session_id,
                "configId": option.id,
                "value": desired,
            },
        )
        self._maybe_apply_config_options(raw)
        if wait_after:
            await asyncio.sleep(settle_seconds)

    async def configure(
        self,
        new_result: NewSessionResult,
        *,
        model: str,
        thinking_level: str,
        settle_seconds: float,
    ) -> None:
        model_option = find_model_config_option(self._config_options)
        if model_option is not None:
            await self._select_config_option(
                model_option,
                model,
                "model",
                settle_seconds=settle_seconds,
                wait_after=True,
            )
        else:
            native = new_result.models
            if native is None or not native.available_models:
                raise AcpError(
                    "ACP agent did not advertise any model configuration options"
                )
            available_models = [item.model_id for item in native.available_models]
            if model not in available_models:
                raise AcpError(
                    f"Requested model {model!r} is not offered by the ACP agent. "
                    f"Available: {', '.join(available_models)}"
                )
            if native.current_model_id != model:
                raw = await self.request(
                    "session/set_model",
                    {"sessionId": self.session_id, "modelId": model},
                )
                self._maybe_apply_config_options(raw)
                await asyncio.sleep(settle_seconds)

        thought_option = find_thought_level_config_option(self._config_options)
        if thought_option is None:
            self._logger.warning(
                "acp_thinking_level_unavailable",
                extra={
                    "session_label": self._label,
                    "requested_thinking_level": thinking_level,
                },
            )
            return
        await self._select_config_option(
            thought_option,
            thinking_level,
            "thinking level",
            settle_seconds=settle_seconds,
            wait_after=False,
        )

    async def prompt(self, text: str) -> AgentRunResult:
        self._message_parts = []
        raw = await self.request(
            "session/prompt",
            {
                "sessionId": self.session_id,
                "prompt": [{"type": "text", "text": text}],
            },
        )
        try:
            result = PromptResult.model_validate(raw)
        except ValueError as exc:
            raise AcpError(f"Invalid ACP session/prompt result: {exc}") from exc
        message = "".join(self._message_parts).strip()
        if result.stop_reason != "end_turn":
            raise AcpError(
                f"ACP prompt stopped with reason {result.stop_reason!r}"
            )
        return AgentRunResult(
            session_id=self.session_id,
            stop_reason=result.stop_reason,
            message=message,
        )


class OpenTerminalClient:
    def __init__(
        self,
        settings: Settings,
        *,
        logger: logging.Logger,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._logger = logger
        self._base_url = settings.open_terminal_base_url
        self._token = settings.open_terminal_api_key.get_secret_value()
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._token}",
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

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> object:
        try:
            response = await self._client.request(
                method, path, json=json_body, headers=headers
            )
        except httpx.HTTPError as exc:
            raise OpenTerminalError(
                f"Open Terminal request failed: {method} {path}: {exc}"
            ) from exc
        if response.is_error:
            body = response.text[:500]
            raise OpenTerminalError(
                f"Open Terminal request failed with HTTP {response.status_code} "
                f"for {method} {path}: {body}"
            )
        if not response.content:
            return {}
        try:
            return cast(object, response.json())
        except ValueError as exc:
            raise OpenTerminalError(
                f"Open Terminal returned invalid JSON for {method} {path}"
            ) from exc

    async def mkdir(self, path: str) -> None:
        result = await self._request(
            "POST", "/files/mkdir", json_body={"path": path}
        )
        parsed = _as_object_dict(result)
        if parsed is None or not isinstance(parsed.get("path"), str):
            raise OpenTerminalError("Open Terminal mkdir returned an invalid response")
        self._logger.debug(
            "open_terminal_dir_ready",
            extra={"path": parsed.get("path")},
        )

    async def select_agent_provider(self) -> str:
        payload = await self._request("GET", "/agents")
        try:
            parsed = _AgentsPayload.model_validate(payload)
        except ValueError as exc:
            raise OpenTerminalError(
                f"Invalid Open Terminal agents response: {exc}"
            ) from exc
        available = [agent for agent in parsed.agents if agent.available]
        if not available:
            details = "; ".join(
                f"{agent.id}: {agent.error or 'unavailable'}"
                for agent in parsed.agents
            )
            raise OpenTerminalError(
                "No available Open Terminal ACP agents"
                + (f" ({details})" if details else "")
            )
        selected = available[0].id
        if len(available) > 1:
            self._logger.warning(
                "open_terminal_multiple_agents",
                extra={
                    "selected": selected,
                    "available": [agent.id for agent in available],
                },
            )
        self._logger.info(
            "open_terminal_agent_selected",
            extra={"provider": selected},
        )
        return selected

    async def create_agent_session(
        self, provider: str, cwd: str
    ) -> AgentSessionHandle:
        chat_id = uuid.uuid4().hex
        body = _CreateSessionBody(
            request_id=uuid.uuid4().hex,
            cwd=cwd,
            instructions="",
            approval_mode="full",
            mcp_servers=[],
        )
        payload = await self._request(
            "POST",
            f"/agents/{quote(provider, safe='')}/sessions",
            json_body=cast(dict[str, object], body.model_dump()),
            headers={"X-Session-Id": chat_id},
        )
        try:
            parsed = _AgentSessionPayload.model_validate(payload)
        except ValueError as exc:
            raise OpenTerminalError(
                f"Invalid Open Terminal session response: {exc}"
            ) from exc
        return AgentSessionHandle(session_id=parsed.id, chat_id=chat_id)

    async def delete_agent_session(self, handle: AgentSessionHandle) -> None:
        await self._request(
            "DELETE",
            f"/agents/sessions/{quote(handle.session_id, safe='')}",
            headers={"X-Session-Id": handle.chat_id},
        )

    def _websocket_url(self, session_id: str) -> str:
        parsed = urlsplit(self._base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        prefix = parsed.path.rstrip("/")
        path = f"{prefix}/agents/sessions/{quote(session_id, safe='')}/connect"
        return urlunsplit((scheme, parsed.netloc, path, "", ""))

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
        async with asyncio.timeout(timeout_seconds):
            handle = await self.create_agent_session(provider, cwd)
            try:
                ws_url = self._websocket_url(handle.session_id)
                async with connect(
                    ws_url,
                    additional_headers={"X-Session-Id": handle.chat_id},
                    max_size=32 * 1024 * 1024,
                    open_timeout=30,
                    ping_interval=20,
                    ping_timeout=20,
                ) as ws:
                    await ws.send(
                        json.dumps(
                            {"type": "auth", "token": self._token, "cursor": 0}
                        )
                    )
                    acp = AcpConnection(
                        ws=ws, logger=self._logger, label=handle.session_id
                    )
                    acp.start_reader()
                    try:
                        await acp.initialize()
                        new_result = await acp.new_session(cwd)
                        await asyncio.sleep(settle_seconds)
                        await acp.configure(
                            new_result,
                            model=model,
                            thinking_level=thinking_level,
                            settle_seconds=settle_seconds,
                        )
                        return await acp.prompt(prompt)
                    finally:
                        await acp.close()
            finally:
                try:
                    await self.delete_agent_session(handle)
                except Exception as exc:
                    self._logger.warning(
                        "open_terminal_session_delete_failed",
                        extra={
                            "session_id": handle.session_id,
                            "error": str(exc),
                        },
                    )
