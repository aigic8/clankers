from __future__ import annotations

import os
import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class StateData(BaseModel):
    model_config = ConfigDict(extra="ignore")
    processed_task_ids: list[str] = Field(default_factory=list)


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._processed: set[str] = set()

    def load(self) -> None:
        if not self.path.exists():
            self._processed = set()
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = StateData.model_validate_json(raw)
        except (OSError, ValueError) as exc:
            raise ValueError(f"Failed to load state file {self.path}: {exc}") from exc
        self._processed = set(data.processed_task_ids)

    def is_processed(self, task_id: str) -> bool:
        return task_id in self._processed

    @property
    def processed_task_ids(self) -> frozenset[str]:
        return frozenset(self._processed)

    def mark_processed(self, task_id: str) -> None:
        updated = set(self._processed)
        updated.add(task_id)
        self._write(updated)
        self._processed = updated

    def _write(self, processed: set[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = StateData(processed_task_ids=sorted(processed))
        payload = data.model_dump_json(indent=2) + "\n"
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
            text=True,
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise
