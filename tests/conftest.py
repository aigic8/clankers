from __future__ import annotations

from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from clankers.config import Settings, load_settings


@pytest.fixture
def make_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[..., Settings]:
    def factory(**overrides: object) -> Settings:
        env: dict[str, str] = {
            "CLICKUP_API_KEY": "cu-test-token",
            "OPEN_TERMINAL_API_KEY": "ot-test-token",
            "DEFAULT_MODEL": "test-model",
            "DEFAULT_THINKING_LEVEL": "high",
            "BASE_DIR": "/tmp/clankers-base",
            "STATE_FILE": str(tmp_path / "state.json"),
            "TELEGRAM_BOT_TOKEN": "tg-test-token",
            "TELEGRAM_USER_ID": "5103455773",
        }
        for key, value in overrides.items():
            env[key] = str(value)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        return load_settings(tmp_path / "missing.env")

    return factory


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    for key in (
        "MAX_CONCURRENCY",
        "TASK_TIMEOUT_SECONDS",
        "ACP_CONFIG_SETTLE_SECONDS",
        "SCHEDULE_TIME_UTC",
        "LOG_LEVEL",
        "OPEN_TERMINAL_BASE_URL",
        "CLICKUP_BASE_URL",
        "TELEGRAM_API_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    yield
