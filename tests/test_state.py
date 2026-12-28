from __future__ import annotations

from pathlib import Path

import pytest

from clankers.state import StateStore


def test_state_load_missing_and_mark(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    store = StateStore(path)
    store.load()
    assert store.processed_task_ids == frozenset()
    assert not store.is_processed("task-1")

    store.mark_processed("task-1")
    assert path.exists()
    assert store.is_processed("task-1")
    assert "task-1" in path.read_text(encoding="utf-8")

    reloaded = StateStore(path)
    reloaded.load()
    assert reloaded.processed_task_ids == frozenset({"task-1"})

    store.mark_processed("task-1")
    reloaded_again = StateStore(path)
    reloaded_again.load()
    assert reloaded_again.processed_task_ids == frozenset({"task-1"})


def test_state_creates_parent_directory(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "state.json"
    store = StateStore(path)
    store.load()
    store.mark_processed("task-1")
    assert path.exists()


def test_state_corrupt_file_errors(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")
    store = StateStore(path)
    with pytest.raises(ValueError, match="Failed to load state file"):
        store.load()


def test_state_invalid_shape_errors(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text('{"processed_task_ids": "not-a-list"}', encoding="utf-8")
    store = StateStore(path)
    with pytest.raises(ValueError, match="Failed to load state file"):
        store.load()
