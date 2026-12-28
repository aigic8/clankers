from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

_AI_MARKER_RE = re.compile(r"(?<![A-Za-z0-9_])#ai(?![A-Za-z0-9_])", re.IGNORECASE)
_HEADER_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*?)\s*$")
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_KNOWN_FIELDS = frozenset({"dir", "model", "thinking_level"})


@dataclass(frozen=True)
class TaskParams:
    dir: str | None = None
    model: str | None = None
    thinking_level: str | None = None


@dataclass(frozen=True)
class ParsedTask:
    title: str
    body: str
    params: TaskParams
    prompt: str
    relative_dir: str
    full_dir: str
    model: str
    thinking_level: str


def has_ai_marker(title: str) -> bool:
    return _AI_MARKER_RE.search(title) is not None


def slugify(value: str, max_length: int = 60) -> str:
    slug = _SLUG_RE.sub("-", value.lower()).strip("-")
    slug = slug[:max_length].strip("-")
    return slug


def validate_relative_dir(value: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError("dir must not be empty")
    if "\x00" in stripped:
        raise ValueError("dir must not contain NUL bytes")
    if "\\" in stripped:
        raise ValueError("dir must use POSIX '/' separators only")
    if stripped.startswith("/"):
        raise ValueError("dir must be a relative path")
    segments = stripped.split("/")
    if any(segment in {"", ".", ".."} for segment in segments):
        raise ValueError("dir must not contain empty, '.' or '..' path segments")
    return "/".join(segments)


def join_base_dir(base_dir: str, relative_dir: str) -> str:
    base = PurePosixPath(base_dir)
    joined = base / validate_relative_dir(relative_dir)
    if not joined.is_relative_to(base):
        raise ValueError("dir escapes base_dir")
    if joined == base:
        raise ValueError("dir must name a directory below base_dir")
    return str(joined)


def parse_description(description: str) -> tuple[TaskParams, str]:
    """Parse consecutive leading `key: value` lines for known fields.

    Only the leading parameter block is inspected. A blank line, a non-matching
    line, or an unknown field ends the block and is kept in the body.
    """
    lines = description.splitlines()
    index = 0
    values: dict[str, str] = {}
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            break
        match = _HEADER_LINE_RE.match(line)
        if match is None:
            break
        key = match.group(1).lower()
        if key not in _KNOWN_FIELDS:
            break
        value = match.group(2).strip()
        if not value:
            raise ValueError(f"parameter {key!r} must have a value")
        if key == "dir":
            value = validate_relative_dir(value)
        elif key == "model":
            if len(value) > 256:
                raise ValueError("model must be 256 characters or fewer")
        elif key == "thinking_level":
            if len(value) > 128:
                raise ValueError("thinking_level must be 128 characters or fewer")
        values[key] = value
        index += 1

    body_lines = lines[index:]
    if values and body_lines and not body_lines[0].strip():
        body_lines = body_lines[1:]
    body = "\n".join(body_lines).strip()
    params = TaskParams(
        dir=values.get("dir"),
        model=values.get("model"),
        thinking_level=values.get("thinking_level"),
    )
    return params, body


def build_prompt(title: str, body: str) -> str:
    stripped_body = body.strip()
    if stripped_body:
        return f"# {title.strip()}\n\n## Description\n\n{stripped_body}\n"
    return f"# {title.strip()}\n\n## Description\n"


def default_relative_dir(title: str, task_id: str) -> str:
    slug = slugify(title) or "task"
    safe_id = slugify(task_id, max_length=40) or "task"
    return f"{slug}-{safe_id}"


def prepare_task(
    *,
    task_id: str,
    title: str,
    description: str,
    base_dir: str,
    default_model: str,
    default_thinking_level: str,
) -> ParsedTask:
    params, body = parse_description(description)
    relative_dir = params.dir or default_relative_dir(title, task_id)
    full_dir = join_base_dir(base_dir, relative_dir)
    prompt = build_prompt(title, body)
    return ParsedTask(
        title=title,
        body=body,
        params=params,
        prompt=prompt,
        relative_dir=relative_dir,
        full_dir=full_dir,
        model=params.model or default_model,
        thinking_level=params.thinking_level or default_thinking_level,
    )
