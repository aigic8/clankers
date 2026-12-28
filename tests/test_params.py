from __future__ import annotations

import pytest

from clankers.params import (
    build_prompt,
    default_relative_dir,
    has_ai_marker,
    join_base_dir,
    parse_description,
    prepare_task,
    slugify,
    validate_relative_dir,
)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("#AI fix login", True),
        ("Fix login #ai", True),
        ("(#AI) fix", True),
        ("#Ai fix", True),
        ("#AI2 fix", False),
        ("foo#AI fix", False),
        ("#AItest", False),
        ("fix login", False),
        ("#AI-fix", True),
    ],
)
def test_has_ai_marker(title: str, expected: bool) -> None:
    assert has_ai_marker(title) is expected


def test_parse_description_full_header() -> None:
    description = (
        "dir: apps/web\n"
        "MODEL: opencode-go/glm-5.4\n"
        "thinking_level: medium\n"
        "\n"
        "## Steps\n"
        "Do the thing.\n"
    )
    params, body = parse_description(description)
    assert params.dir == "apps/web"
    assert params.model == "opencode-go/glm-5.4"
    assert params.thinking_level == "medium"
    assert body == "## Steps\nDo the thing."


def test_parse_description_blank_ends_header() -> None:
    params, body = parse_description("dir: app\n\nMore text\nmodel: ignored: field")
    assert params.dir == "app"
    assert params.model is None
    assert body == "More text\nmodel: ignored: field"


def test_parse_description_unknown_leading_field_is_body() -> None:
    params, body = parse_description("Link: https://example.com\ndir: app\n")
    assert params.dir is None
    assert body == "Link: https://example.com\ndir: app"


def test_parse_description_no_header() -> None:
    params, body = parse_description("Just a description\nwith lines")
    assert params.dir is None
    assert params.model is None
    assert params.thinking_level is None
    assert body == "Just a description\nwith lines"


def test_parse_description_empty_value_rejected() -> None:
    with pytest.raises(ValueError, match="must have a value"):
        parse_description("dir:   \n")


def test_parse_description_only_params() -> None:
    params, body = parse_description("dir: test-app")
    assert params.dir == "test-app"
    assert body == ""


@pytest.mark.parametrize(
    "value",
    [
        "/abs",
        "../up",
        "a/../b",
        "a//b",
        "a/./b",
        "a\\b",
        ".",
        "",
        "   ",
    ],
)
def test_validate_relative_dir_rejects(value: str) -> None:
    with pytest.raises(ValueError):
        validate_relative_dir(value)


def test_join_base_dir() -> None:
    assert join_base_dir("/root/ws", "test-app") == "/root/ws/test-app"
    assert join_base_dir("/root/ws/", "apps/test-app") == "/root/ws/apps/test-app"


def test_slug_and_default_dir() -> None:
    assert slugify("Fix Login: #AI now!") == "fix-login-ai-now"
    assert slugify("!!!") == ""
    assert default_relative_dir("Fix Login!", "86abc123") == "fix-login-86abc123"
    assert default_relative_dir("!!!", "AbC 123") == "task-abc-123"


def test_build_prompt() -> None:
    assert build_prompt("Title", "Body") == "# Title\n\n## Description\n\nBody\n"
    assert build_prompt("Title", "  ") == "# Title\n\n## Description\n"


def test_prepare_task_defaults_and_overrides() -> None:
    prepared = prepare_task(
        task_id="abc123",
        title="#AI fix login",
        description="dir: test-app\nmodel: custom-model\nthinking_level: low\n\nBody",
        base_dir="/root/ws",
        default_model="default-model",
        default_thinking_level="high",
    )
    assert prepared.relative_dir == "test-app"
    assert prepared.full_dir == "/root/ws/test-app"
    assert prepared.model == "custom-model"
    assert prepared.thinking_level == "low"
    assert prepared.prompt == "# #AI fix login\n\n## Description\n\nBody\n"

    fallback = prepare_task(
        task_id="abc123",
        title="#AI fix login",
        description="Body only",
        base_dir="/root/ws",
        default_model="default-model",
        default_thinking_level="high",
    )
    assert fallback.relative_dir == "ai-fix-login-abc123"
    assert fallback.full_dir == "/root/ws/ai-fix-login-abc123"
    assert fallback.model == "default-model"
    assert fallback.thinking_level == "high"
