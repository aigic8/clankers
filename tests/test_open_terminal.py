from __future__ import annotations

from clankers.open_terminal import (
    ConfigOption,
    ConfigOptionItem,
    choose_permission_option,
    find_model_config_option,
    find_thought_level_config_option,
    flatten_config_choices,
)


def test_flatten_config_choices_flat_and_groups() -> None:
    items = [
        ConfigOptionItem(value="low", name="Low"),
        ConfigOptionItem(
            options=[
                ConfigOptionItem(value="high", name=None),
                ConfigOptionItem(value="max", name="Max"),
            ]
        ),
    ]
    assert flatten_config_choices(items) == [
        ("low", "Low"),
        ("high", "high"),
        ("max", "Max"),
    ]


def test_find_model_and_thought_options() -> None:
    options = [
        ConfigOption.model_validate(
            {
                "id": "model",
                "category": "model",
                "type": "select",
                "currentValue": "m1",
                "options": [{"value": "m1"}, {"value": "m2"}],
            }
        ),
        ConfigOption.model_validate(
            {
                "id": "reasoning",
                "category": "thought_level",
                "type": "select",
                "currentValue": "medium",
                "options": [{"value": "low"}, {"value": "medium"}],
            }
        ),
    ]
    model_option = find_model_config_option(options)
    assert model_option is not None
    assert model_option.id == "model"
    assert model_option.current_value == "m1"
    thought_option = find_thought_level_config_option(options)
    assert thought_option is not None
    assert thought_option.id == "reasoning"
    assert thought_option.current_value == "medium"


def test_find_thought_requires_select_type() -> None:
    options = [
        ConfigOption.model_validate(
            {"id": "thought_level", "category": "thought_level", "type": "text"}
        )
    ]
    assert find_thought_level_config_option(options) is None


def test_permission_option_prefers_allow_always() -> None:
    params: dict[str, object] = {
        "options": [
            {"optionId": "reject", "kind": "reject_once"},
            {"optionId": "once", "kind": "allow_once"},
            {"optionId": "always", "kind": "allow_always"},
        ]
    }
    assert choose_permission_option(params) == "always"
    assert (
        choose_permission_option({"options": [{"optionId": "once", "kind": "allow_once"}]})
        == "once"
    )
    assert (
        choose_permission_option({"options": [{"optionId": "reject", "kind": "reject_once"}]})
        is None
    )
    assert choose_permission_option({}) is None
