from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from clankers.config import Settings


def test_valid_settings(make_settings: Callable[..., Settings]) -> None:
    settings = make_settings(LOG_LEVEL="debug", OPEN_TERMINAL_BASE_URL="https://example.com/")
    assert settings.clickup_api_key.get_secret_value() == "cu-test-token"
    assert settings.open_terminal_api_key.get_secret_value() == "ot-test-token"
    assert settings.default_model == "test-model"
    assert settings.default_thinking_level == "high"
    assert settings.base_dir == "/tmp/clankers-base"
    assert settings.open_terminal_base_url == "https://example.com"
    assert settings.max_concurrency == 3
    assert settings.log_level == "DEBUG"
    assert settings.schedule_hour_minute == (2, 0)
    assert settings.telegram_user_id == "5103455773"
    assert settings.telegram_api_base_url == "https://api.telegram.org"
    assert "cu-test-token" not in str(settings.clickup_api_key)
    assert "ot-test-token" not in str(settings.open_terminal_api_key)
    assert "tg-test-token" not in str(settings.telegram_bot_token)
    assert settings.telegram_bot_token.get_secret_value() == "tg-test-token"


@pytest.mark.parametrize(
    ("override", "value"),
    [
        ("BASE_DIR", "relative/path"),
        ("BASE_DIR", "/tmp/../etc"),
        ("MAX_CONCURRENCY", 0),
        ("MAX_CONCURRENCY", 99),
        ("TASK_TIMEOUT_SECONDS", 0),
        ("ACP_CONFIG_SETTLE_SECONDS", 0),
        ("SCHEDULE_TIME_UTC", "24:00"),
        ("SCHEDULE_TIME_UTC", "2:00"),
        ("OPEN_TERMINAL_BASE_URL", "ftp://example.com"),
        ("CLICKUP_BASE_URL", "not-a-url"),
        ("DEFAULT_MODEL", "   "),
        ("DEFAULT_THINKING_LEVEL", ""),
        ("LOG_LEVEL", "verbose"),
        ("CLICKUP_API_KEY", "   "),
        ("TELEGRAM_BOT_TOKEN", "   "),
        ("TELEGRAM_USER_ID", "not-a-number"),
        ("TELEGRAM_USER_ID", "0"),
        ("TELEGRAM_USER_ID", "-123"),
        ("TELEGRAM_API_BASE_URL", "ftp://api.telegram.org"),
    ],
)
def test_invalid_settings(
    make_settings: Callable[..., Settings], override: str, value: object
) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{override: value})


def test_state_file_cannot_be_directory(
    make_settings: Callable[..., Settings], tmp_path: Path
) -> None:
    with pytest.raises(ValidationError):
        make_settings(STATE_FILE=str(tmp_path))
