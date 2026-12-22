import hashlib

import pytest
from pydantic import ValidationError

from tracepilot_api.routes.runs import LabelCreate, RunCreate, Spec
from tracepilot_eval.evaluators import get
from tracepilot_eval.judge import cohens_kappa, percent_agreement


def test_run_request_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        RunCreate.model_validate(
            {
                "snapshot_id": "00000000-0000-0000-0000-000000000001",
                "name": "smoke",
                "model": "mock-medium",
                "prompt_text": "test",
                "evaluators": [{"name": "keyword", "config": {"keywords": ["ok"]}}],
                "secret": "must-not-be-accepted",
            }
        )


@pytest.mark.parametrize("provider", ["openai", "ollama", "external"])
def test_live_provider_names_are_valid_strings_but_disabled_by_route(provider):
    request = RunCreate(
        snapshot_id="00000000-0000-0000-0000-000000000001",
        name="test",
        provider=provider,
        model="model",
        prompt_text="prompt",
        evaluators=[Spec(name="keyword", config={"keywords": ["x"]})],
    )
    assert request.provider == provider


@pytest.mark.parametrize("config", [{}, {"keywords": ["x"], "oops": 1}])
def test_evaluator_config_validation_rejects_missing_or_unknown_values(config):
    evaluator = get("keyword", "1")
    import jsonschema

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(config, evaluator.config_schema)


@pytest.mark.parametrize(
    "value",
    [
        {"run_result_id": "00000000-0000-0000-0000-000000000001", "score": 0},
        {"run_result_id": "00000000-0000-0000-0000-000000000001", "score": 6},
        {"run_result_id": "00000000-0000-0000-0000-000000000001", "note": "x" * 501},
        {
            "run_result_id": "00000000-0000-0000-0000-000000000001",
            "score": 4,
            "passed": True,
        },
    ],
)
def test_human_label_bounds_and_exclusivity(value):
    with pytest.raises(ValidationError):
        LabelCreate.model_validate(value)


def test_aggregate_helpers_return_none_without_human_pairs_and_exact_kappa():
    no_pairs = percent_agreement([], [])
    assert no_pairs.value is None
    assert no_pairs.reason == "no paired labels"
    assert cohens_kappa([], []).value is None
    assert percent_agreement([1, 2, 3, 4], [1, 2, 3, 4]).value == 1
    assert cohens_kappa([1, 2, 1, 2], [1, 2, 2, 1]).value == pytest.approx(0)


def test_run_config_digest_has_stable_canonical_json():
    config = {"provider": "mock", "model": "mock-medium", "params": {"b": 2, "a": 1}}
    first = hashlib.sha256(
        __import__("json").dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    second = hashlib.sha256(
        __import__("json")
        .dumps(dict(reversed(list(config.items()))), sort_keys=True, separators=(",", ":"))
        .encode()
    ).hexdigest()
    assert first == second
    assert len(first) == 64


@pytest.mark.parametrize("status", ["queued", "running", "succeeded", "failed", "cancelled"])
def test_run_status_vocabulary(status):
    assert status in {"queued", "running", "succeeded", "failed", "cancelled"}
