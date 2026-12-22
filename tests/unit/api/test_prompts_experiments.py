import pytest
from pydantic import ValidationError

from tracepilot_api.routes.prompts_experiments import (
    PromptCreate,
    VersionCreate,
    render_prompt,
)


def test_prompt_contract_rejects_extra_fields():
    with pytest.raises(ValidationError):
        PromptCreate.model_validate({"name": "demo", "text": "hello", "unexpected": True})


@pytest.mark.parametrize("variables", [[], ["wrong"], ["Bad"], ["person", "person"]])
def test_prompt_contract_requires_valid_exact_unique_variables(variables):
    with pytest.raises(ValidationError):
        VersionCreate.model_validate({"text": "Hello {{person}}", "variables": variables})


def test_prompt_renderer_is_plain_substitution_and_requires_values():
    assert (
        render_prompt(
            "{{first}} + {{second}}", ["first", "second"], {"first": "{x}", "second": "2"}
        )
        == "{x} + 2"
    )
    with pytest.raises(ValueError, match="missing prompt variables: first"):
        render_prompt("{{first}}", ["first"], {})


def test_prompt_renderer_leaves_unrecognized_text_literal():
    assert render_prompt("{{name}} {{__import__}}", ["name"], {"name": "A"}) == "A {{__import__}}"
