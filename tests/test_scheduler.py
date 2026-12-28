from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from clankers.scheduler import next_scheduled_run


def test_next_run_later_same_day() -> None:
    now = datetime(2026, 1, 2, 1, 0, tzinfo=timezone.utc)
    assert next_scheduled_run(now, 2, 0) == datetime(
        2026, 1, 2, 2, 0, tzinfo=timezone.utc
    )


def test_next_run_at_exact_time_goes_to_tomorrow() -> None:
    now = datetime(2026, 1, 2, 2, 0, tzinfo=timezone.utc)
    assert next_scheduled_run(now, 2, 0) == datetime(
        2026, 1, 3, 2, 0, tzinfo=timezone.utc
    )


def test_next_run_after_time_goes_to_tomorrow() -> None:
    now = datetime(2026, 1, 2, 3, 30, tzinfo=timezone.utc)
    assert next_scheduled_run(now, 2, 0) == datetime(
        2026, 1, 3, 2, 0, tzinfo=timezone.utc
    )


def test_next_run_converts_timezone() -> None:
    tz_plus_5 = timezone(timedelta(hours=5))
    now = datetime(2026, 1, 2, 6, 30, tzinfo=tz_plus_5)  # 01:30 UTC
    assert next_scheduled_run(now, 2, 0) == datetime(
        2026, 1, 2, 2, 0, tzinfo=timezone.utc
    )


def test_next_run_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        next_scheduled_run(datetime(2026, 1, 2, 1, 0), 2, 0)


@pytest.mark.parametrize(("hour", "minute"), [(-1, 0), (24, 0), (2, 60), (2, -1)])
def test_next_run_rejects_bad_time(hour: int, minute: int) -> None:
    now = datetime(2026, 1, 2, 1, 0, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        next_scheduled_run(now, hour, minute)
