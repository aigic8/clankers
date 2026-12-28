from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SCHEDULE_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _validate_http_url(value: str, field_name: str) -> str:
    stripped = value.strip()
    parsed = urlsplit(stripped)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field_name} must be an http(s) URL with a host")
    if parsed.query or parsed.fragment:
        raise ValueError(f"{field_name} must not contain a query or fragment")
    return stripped.rstrip("/")


def _validate_base_dir(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("base_dir must not be empty")
    if "\x00" in stripped:
        raise ValueError("base_dir must not contain NUL bytes")
    path = PurePosixPath(stripped)
    if not path.is_absolute():
        raise ValueError("base_dir must be an absolute POSIX path")
    if any(part == ".." for part in path.parts):
        raise ValueError("base_dir must not contain '..' segments")
    return str(path)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    clickup_api_key: SecretStr = Field(min_length=1)
    open_terminal_api_key: SecretStr = Field(min_length=1)
    open_terminal_base_url: str = Field(default="https://maki.noon-sangak.com")
    base_dir: str = Field(default="/root/ws")
    default_model: str = Field(min_length=1, max_length=256)
    default_thinking_level: str = Field(min_length=1, max_length=128)
    clickup_base_url: str = Field(default="https://api.clickup.com/api/v2")
    max_concurrency: int = Field(default=3, ge=1, le=16)
    task_timeout_seconds: float = Field(default=3600.0, gt=0, le=86_400)
    acp_config_settle_seconds: float = Field(default=2.0, gt=0, le=60)
    schedule_time_utc: str = Field(default="02:00")
    state_file: Path = Field(default=Path("state.json"))
    log_level: LogLevel = Field(default="INFO")
    telegram_bot_token: SecretStr = Field(min_length=1)
    telegram_user_id: str = Field(min_length=1)
    telegram_api_base_url: str = Field(default="https://api.telegram.org")

    @field_validator(
        "clickup_api_key", "open_terminal_api_key", "telegram_bot_token"
    )
    @classmethod
    def _strip_secret(cls, value: SecretStr) -> SecretStr:
        secret = value.get_secret_value().strip()
        if not secret:
            raise ValueError("API key must not be blank")
        return SecretStr(secret)

    @field_validator("open_terminal_base_url")
    @classmethod
    def _validate_open_terminal_base_url(cls, value: str) -> str:
        return _validate_http_url(value, "open_terminal_base_url")

    @field_validator("clickup_base_url")
    @classmethod
    def _validate_clickup_base_url(cls, value: str) -> str:
        return _validate_http_url(value, "clickup_base_url")

    @field_validator("telegram_api_base_url")
    @classmethod
    def _validate_telegram_api_base_url(cls, value: str) -> str:
        return _validate_http_url(value, "telegram_api_base_url")

    @field_validator("telegram_user_id")
    @classmethod
    def _validate_telegram_user_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped.isdigit() or int(stripped) <= 0:
            raise ValueError("telegram_user_id must be a positive numeric user id")
        return stripped

    @field_validator("base_dir")
    @classmethod
    def _validate_base_dir_field(cls, value: str) -> str:
        return _validate_base_dir(value)

    @field_validator("default_model", "default_thinking_level")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("value must not be blank")
        return stripped

    @field_validator("schedule_time_utc")
    @classmethod
    def _validate_schedule_time(cls, value: str) -> str:
        stripped = value.strip()
        if not _SCHEDULE_RE.fullmatch(stripped):
            raise ValueError("schedule_time_utc must have HH:MM 24-hour format")
        return stripped

    @field_validator("log_level", mode="before")
    @classmethod
    def _validate_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            upper = value.strip().upper()
            if upper in _LOG_LEVELS:
                return upper
            raise ValueError(f"log_level must be one of {sorted(_LOG_LEVELS)}")
        return value

    @field_validator("state_file")
    @classmethod
    def _validate_state_file(cls, value: Path) -> Path:
        if not str(value).strip():
            raise ValueError("state_file must not be empty")
        if value.exists() and value.is_dir():
            raise ValueError("state_file must be a file path, not a directory")
        return value

    @property
    def schedule_hour_minute(self) -> tuple[int, int]:
        hour, minute = self.schedule_time_utc.split(":")
        return int(hour), int(minute)


def load_settings(env_file: str | Path = ".env") -> Settings:
    """Load settings from the environment and the given .env file.

    pydantic-settings accepts the private `_env_file` keyword at runtime but its
    generated constructor signature does not declare it.
    """
    return Settings(_env_file=env_file)  # pyright: ignore[reportCallIssue]
