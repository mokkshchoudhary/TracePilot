import json
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
import pytest

from tracepilot.evaluate import ConfigError, finish, run_evaluation, validate_config

KEY = "never-print-this-key"
GOOD = {
    "dataset": "support-smoke-v1",
    "baseline": "support-v1",
    "candidate": "support-v2",
    "thresholds": {
        "min_task_completion": 0.9,
        "max_error_rate": 0.05,
        "max_p95_latency_ms": 3000,
        "max_quality_drop": 0.02,
    },
}


CONFIG = Path(__file__).resolve().parents[3] / "tracepilot.yaml.example"


def handler_factory(
    *,
    status="succeeded",
    candidate_quality=0.95,
    null_metric=False,
    missing=None,
    status_code=201,
    regressed=None,
):
    seen = {}

    def handler(request):
        if request.url.path == "/v1/experiments" and request.method == "POST":
            seen["body"] = json.loads(request.content)
            return httpx.Response(status_code, json={"id": "exp-1", "status": "queued"})
        if request.url.path == "/v1/experiments/exp-1":
            return httpx.Response(
                200,
                json={
                    "id": "exp-1",
                    "status": status,
                    "progress": {"total": 1, "done": 1, "failed": 0},
                },
            )
        if request.url.path.endswith("/comparison"):
            seen["params"] = dict(request.url.params)
            metric = None if null_metric else 0.95
            baseline_arm = request.url.params["baseline"]
            candidate_arm = request.url.params["candidate"]
            return httpx.Response(
                200,
                json={
                    "arms": [
                        {"arm": baseline_arm, "metrics": {"quality_mean": 0.95}},
                        {
                            "arm": candidate_arm,
                            "metrics": {
                                "task_completion": metric,
                                "error_rate": 0.01,
                                "latency_p95_ms": 1200,
                                "quality_mean": candidate_quality,
                            },
                        },
                    ],
                    "pair": {
                        "matched_cases": 4,
                        "unmatched_baseline": 0,
                        "unmatched_candidate": 0,
                        "quality_delta": candidate_quality - 0.95,
                        "regressed_case_ids": regressed or [],
                        "improved_case_ids": [],
                    },
                    "missing_evidence": missing or [],
                },
            )
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    return handler, seen


def run(handler, **kwargs):
    return run_evaluation(CONFIG, api_key=KEY, transport=httpx.MockTransport(handler), **kwargs)


@pytest.mark.parametrize(
    "data",
    [
        {"baseline": "a", "candidate": "b"},
        {**GOOD, "surprise": 4},
        {**GOOD, "thresholds": {"max_error_rate": 2}},
    ],
)
def test_invalid_configs_exit_two(data):
    with pytest.raises(ValueError):
        validate_config(data)


@pytest.mark.parametrize(
    "data",
    [
        {"baseline": "a", "candidate": "b"},
        {**GOOD, "surprise": 4},
        {**GOOD, "thresholds": {"max_error_rate": 2}},
    ],
)
def test_each_invalid_config_returns_exit_two(monkeypatch, data):
    def invalid(path):
        return validate_config(data)

    monkeypatch.setattr("tracepilot.evaluate.load_config", invalid)
    assert run_evaluation(CONFIG, api_key=KEY).code == 2


def test_invalid_config_printed_by_cli(monkeypatch, capsys):
    monkeypatch.setattr(
        "tracepilot.evaluate.load_config",
        lambda path: (_ for _ in ()).throw(ConfigError("invalid")),
    )
    from tracepilot.evaluate import run_evaluation

    result = run_evaluation(CONFIG, api_key=KEY)
    assert result.code == 2
    assert "Config error" in capsys.readouterr().out


def test_dataset_404_exits_two():
    result = run(lambda request: httpx.Response(404, json={"error": {"code": "dataset_not_found"}}))
    assert result.code == 2 and result.missing == ["dataset_not_found"]


@pytest.mark.parametrize("status_code", [401, 500])
def test_http_and_auth_errors_exit_two(status_code):
    result = run(lambda request: httpx.Response(status_code))
    assert result.code == 2


def test_success_writes_parseable_reports(monkeypatch, capsys):
    handler, _ = handler_factory()
    result = run(handler)
    written = {}
    monkeypatch.setattr("pathlib.Path.mkdir", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "pathlib.Path.write_text",
        lambda self, content, **kwargs: written.__setitem__(self.name, content),
    )
    assert finish(result, "reports") == 0
    report = json.loads(written["report.json"])
    assert report["exit_code"] == 0 and report["experiment_id"] == "exp-1"
    assert ET.fromstring(written["junit.xml"]).tag == "testsuite"


def test_weaker_candidate_fails_and_lists_regressed_cases(capsys):
    handler, _ = handler_factory(candidate_quality=0.8, regressed=["case-7", "case-9"])
    assert finish(run(handler)) == 1
    assert "case-7, case-9" in capsys.readouterr().out


def test_null_configured_metric_is_missing_evidence():
    handler, _ = handler_factory(null_metric=True)
    result = run(handler)
    assert result.code == 2
    assert result.gates[0]["result"] == "missing"


def test_failed_experiment_is_exit_two():
    handler, _ = handler_factory(status="failed")
    assert run(handler).code == 2


def test_timeout_exit_two():
    now = [0.0]

    def handler(request):
        if request.url.path == "/v1/experiments":
            return httpx.Response(201, json={"id": "exp-1"})
        return httpx.Response(200, json={"id": "exp-1", "status": "running"})

    result = run_evaluation(
        CONFIG,
        api_key=KEY,
        transport=httpx.MockTransport(handler),
        timeout=2,
        poll_interval=1,
        clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
    assert result.code == 2 and "timed out" in result.missing[0]


def test_connection_error_exit_two():
    def fail(request):
        raise httpx.ConnectError("private transport message", request=request)

    assert run(fail).code == 2


def test_baseline_override_used_in_request():
    handler, seen = handler_factory()
    result = run(handler, baseline_override="support-v9")
    assert result.code == 0
    assert seen["body"]["baseline"]["prompt"] == "support-v9"
    assert seen["body"]["prompts"][0] == "support-v9"
    # tracepilot.yaml.example pins the stronger offline mock model.
    assert seen["body"]["models"] == ["mock-support-v2"]
    assert seen["params"]["baseline"] == "support-v9|mock-support-v2"


def test_secret_is_never_printed_or_written(monkeypatch, capsys):
    handler, _ = handler_factory()
    written = {}
    monkeypatch.setattr("pathlib.Path.mkdir", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "pathlib.Path.write_text",
        lambda self, content, **kwargs: written.__setitem__(self.name, content),
    )
    finish(run(handler), "reports")
    stdout = capsys.readouterr().out
    assert KEY not in stdout
    assert KEY not in written["report.json"]
    assert KEY not in written["junit.xml"]


def test_cli_payload_and_reports_are_sanitised(monkeypatch):
    handler, seen = handler_factory(missing=["private missing detail"])
    written = {}
    monkeypatch.setattr("pathlib.Path.mkdir", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "pathlib.Path.write_text",
        lambda self, content, **kwargs: written.__setitem__(self.name, content),
    )
    result = run(handler)
    finish(result, "reports")
    assert seen["body"]["source"] == "cli"
    assert KEY not in json.dumps(seen["body"])
    assert "raw case" not in written["report.json"]


def test_cli_params_are_validated_and_sent(monkeypatch):
    handler, seen = handler_factory()
    config = {
        **GOOD,
        "provider": "ollama",
        "models": ["qwen2.5:1.5b"],
        "params": {"temperature": 0, "max_tokens": 256},
    }
    assert validate_config(dict(config))["params"] == config["params"]
    with pytest.raises(ConfigError, match="params must be a mapping"):
        validate_config({**config, "params": ["bad"]})
    monkeypatch.setattr(
        "tracepilot.evaluate.load_config", lambda _path: validate_config(dict(config))
    )
    result = run_evaluation("unused", api_key=KEY, transport=httpx.MockTransport(handler))
    assert result.code == 0
    assert seen["body"]["params"] == config["params"]
