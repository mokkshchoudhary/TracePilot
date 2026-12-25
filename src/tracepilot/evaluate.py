"""Offline-testable CLI evaluation workflow."""

from __future__ import annotations

import json
import math
import os
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import yaml

_TOP_KEYS = {
    "dataset",
    "baseline",
    "candidate",
    "provider",
    "params",
    "models",
    "evaluators",
    "judge_rubrics",
    "seed",
    "spending_limit",
    "thresholds",
}
_THRESHOLDS = {
    "min_task_completion": (0.0, 1.0),
    "max_error_rate": (0.0, 1.0),
    "max_p95_latency_ms": (0.0, 3_600_000.0),
    "max_quality_drop": (0.0, 1.0),
}


class ConfigError(ValueError):
    pass


@dataclass
class EvaluationResult:
    code: int
    config: dict[str, Any]
    experiment_id: str | None = None
    arms: list[dict[str, Any]] | None = None
    pair: dict[str, Any] | None = None
    gates: list[dict[str, Any]] | None = None
    missing: list[str] | None = None


def load_config(path: str | Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read config: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError("configuration must be a YAML mapping")
    return validate_config(data)


def validate_config(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ConfigError("configuration must be a YAML mapping")
    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        raise ConfigError("unknown config key(s): " + ", ".join(unknown))
    for field in ("dataset", "baseline", "candidate"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            raise ConfigError(f"{field} is required and must be a nonempty string")
    data.setdefault("provider", "mock")
    data.setdefault("params", {})
    data.setdefault("seed", 1234)
    if not isinstance(data["provider"], str) or not data["provider"]:
        raise ConfigError("provider must be a nonempty string")
    if not isinstance(data["params"], dict):
        raise ConfigError("params must be a mapping")
    if isinstance(data["seed"], bool) or not isinstance(data["seed"], int):
        raise ConfigError("seed must be an integer")
    if "models" in data and (
        not isinstance(data["models"], list)
        or not data["models"]
        or any(not isinstance(x, str) or not x for x in data["models"])
    ):
        raise ConfigError("models must be a nonempty list of strings")
    for field in ("evaluators", "judge_rubrics"):
        if field in data and data[field] is not None and not isinstance(data[field], list):
            raise ConfigError(f"{field} must be a list or null")
    limit = data.get("spending_limit")
    if limit is not None:
        if not isinstance(limit, dict) or set(limit) != {"currency", "amount"}:
            raise ConfigError("spending_limit must contain currency and amount")
        try:
            if (
                not isinstance(limit["currency"], str)
                or not limit["currency"]
                or float(limit["amount"]) <= 0
            ):
                raise ValueError
        except (TypeError, ValueError):
            raise ConfigError("spending_limit currency and positive amount are required") from None
    thresholds = data.get("thresholds", {})
    if not isinstance(thresholds, dict):
        raise ConfigError("thresholds must be a mapping")
    unknown = sorted(set(thresholds) - set(_THRESHOLDS))
    if unknown:
        raise ConfigError("unknown threshold(s): " + ", ".join(unknown))
    for name, value in thresholds.items():
        low, high = _THRESHOLDS[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not low <= value <= high
        ):
            raise ConfigError(f"threshold {name} must be between {low:g} and {high:g}")
    data["thresholds"] = thresholds
    return data


def _error_detail(response: httpx.Response) -> str:
    try:
        error = response.json().get("error", {})
        code = error.get("code")
        return str(code) if isinstance(code, str) else f"HTTP {response.status_code}"
    except (ValueError, AttributeError):
        return f"HTTP {response.status_code}"


def _evaluate_gates(
    config: dict[str, Any], pair: dict[str, Any], candidate: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    gates, missing = [], []
    thresholds = config["thresholds"]
    metrics = candidate.get("metrics") or {}
    checks = [
        ("min_task_completion", "task_completion", lambda a, t: a >= t),
        ("max_error_rate", "error_rate", lambda a, t: a <= t),
        ("max_p95_latency_ms", "latency_p95_ms", lambda a, t: a <= t),
    ]
    for threshold_name, metric, predicate in checks:
        if threshold_name not in thresholds:
            continue
        actual = metrics.get(metric)
        absent = actual is None or pair.get("matched_cases", 0) == 0
        gate = {
            "name": threshold_name,
            "threshold": thresholds[threshold_name],
            "actual": actual,
            "result": "missing"
            if absent
            else ("pass" if predicate(actual, thresholds[threshold_name]) else "fail"),
        }
        gates.append(gate)
        if absent:
            missing.append(f"{metric} unavailable or no matched cases")
    if "max_quality_drop" in thresholds:
        # The caller attaches baseline quality privately before this helper.
        base_quality = pair.get("_baseline_quality")
        quality = metrics.get("quality_mean")
        actual = None if base_quality is None or quality is None else base_quality - quality
        absent = actual is None or pair.get("matched_cases", 0) == 0
        gates.append(
            {
                "name": "max_quality_drop",
                "threshold": thresholds["max_quality_drop"],
                "actual": actual,
                "result": "missing"
                if absent
                else ("pass" if actual <= thresholds["max_quality_drop"] else "fail"),
            }
        )
        if absent:
            missing.append("quality_mean unavailable or no matched cases")
    return gates, missing


def _terminal_error(config: dict[str, Any], message: str) -> EvaluationResult:
    return EvaluationResult(2, config, gates=[], missing=[message])


def run_evaluation(
    config_path: str | Path,
    *,
    baseline_override: str | None = None,
    api_url: str | None = None,
    api_key: str | None = None,
    timeout: float = 600.0,
    poll_interval: float = 2.0,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> EvaluationResult:
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return EvaluationResult(2, {})
    if baseline_override:
        config["baseline"] = baseline_override
    key = api_key if api_key is not None else os.getenv("TRACEPILOT_API_KEY")
    url = (api_url or os.getenv("TRACEPILOT_API_URL") or "http://127.0.0.1:8000").rstrip("/")
    if not key:
        return _terminal_error(config, "TRACEPILOT_API_KEY is required")
    model = (config.get("models") or ["mock-support-v1"])[0]
    body = {
        k: config.get(k)
        for k in (
            "dataset",
            "provider",
            "evaluators",
            "judge_rubrics",
            "seed",
            "spending_limit",
        )
    }
    body["models"] = config.get("models") or ["mock-support-v1"]
    body["params"] = config["params"]
    body.update(
        name=None,
        prompts=[config["baseline"], config["candidate"]],
        baseline={"prompt": config["baseline"], "model": model},
        source="cli",
    )
    result = EvaluationResult(2, config)
    try:
        with httpx.Client(
            base_url=url,
            timeout=10.0,
            transport=transport,
            headers={"Authorization": f"Bearer {key}"},
        ) as http:
            response = http.post("/v1/experiments", json=body)
            if response.status_code >= 400:
                return _terminal_error(config, _error_detail(response))
            experiment = response.json()
            result.experiment_id = experiment["id"]
            deadline = clock() + timeout
            while True:
                if clock() >= deadline:
                    return _terminal_error(config, "evaluation timed out")
                response = http.get(f"/v1/experiments/{result.experiment_id}")
                if response.status_code >= 400:
                    return _terminal_error(config, _error_detail(response))
                state = response.json()
                if state.get("status") in {"succeeded", "failed", "cancelled"}:
                    break
                sleep(min(max(0.0, poll_interval), max(0.0, deadline - clock())))
            if state.get("status") != "succeeded":
                return _terminal_error(config, f"experiment {state.get('status', 'failed')}")
            baseline_arm = f"{config['baseline']}|{model}"
            candidate_arm = f"{config['candidate']}|{model}"
            response = http.get(
                f"/v1/experiments/{result.experiment_id}/comparison",
                params={"baseline": baseline_arm, "candidate": candidate_arm},
            )
            if response.status_code >= 400:
                return _terminal_error(config, _error_detail(response))
            comparison = response.json()
            result.arms, result.pair = comparison.get("arms", []), comparison.get("pair", {})
            result.missing = list(comparison.get("missing_evidence", []))
            baseline_metrics: dict[str, Any] = next(
                (arm.get("metrics", {}) for arm in result.arms if arm.get("arm") == baseline_arm),
                {},
            )
            candidate = next((arm for arm in result.arms if arm.get("arm") == candidate_arm), None)
            if candidate is None:
                result.missing.append("candidate arm missing")
                candidate = {"metrics": {}}
            result.pair["_baseline_quality"] = baseline_metrics.get("quality_mean")
            result.gates, gate_missing = _evaluate_gates(config, result.pair, candidate)
            result.missing.extend(gate_missing)
            if result.missing:
                result.code = 2
            elif any(gate["result"] == "fail" for gate in (result.gates or [])):
                result.code = 1
            else:
                result.code = 0
            return result
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return _terminal_error(config, "request or response failure")


def _render_report(result: EvaluationResult) -> tuple[dict[str, Any], str]:
    pair = dict(result.pair or {})
    pair.pop("_baseline_quality", None)
    report = {
        "config": result.config,
        "experiment_id": result.experiment_id,
        "arms": result.arms or [],
        "pair": pair,
        "gates": result.gates or [],
        "missing": result.missing or [],
        "exit_code": result.code,
    }
    suite = ET.Element(
        "testsuite",
        name="tracepilot evaluation",
        tests=str(len(result.gates or [])),
        failures=str(sum(g["result"] == "fail" for g in result.gates or [])),
        errors=str(bool(result.missing)),
    )
    gates = result.gates or []
    for gate in gates:
        case = ET.SubElement(suite, "testcase", classname="quality_gate", name=gate["name"])
        if gate["result"] == "fail":
            node = ET.SubElement(
                case, "failure", message=f"threshold {gate['threshold']}; actual {gate['actual']}"
            )
            node.text = ", ".join((result.pair or {}).get("regressed_case_ids") or [])
        if gate["result"] == "missing":
            ET.SubElement(case, "error", message="required evidence is missing")
        elif result.missing and gate is gates[0]:
            ET.SubElement(case, "error", message="; ".join(result.missing))
    if result.missing and not result.gates:
        case = ET.SubElement(suite, "testcase", classname="evaluation", name="evidence")
        ET.SubElement(case, "error", message="; ".join(result.missing))
        suite.set("tests", "1")
        suite.set("errors", "1")
    return report, ET.tostring(suite, encoding="unicode", xml_declaration=True)


def finish(result: EvaluationResult, output: str | Path | None = None) -> int:
    print("gate                  threshold   actual      result")
    print("--------------------  ----------  ----------  -------")
    for gate in result.gates or []:
        actual = "missing" if gate["actual"] is None else str(gate["actual"])
        print(f"{gate['name']:<20}  {gate['threshold']!s:<10}  {actual:<10}  {gate['result']}")
    if result.missing:
        print("Missing evidence: " + "; ".join(result.missing))
    if result.code == 1:
        print("Regressed case ids: " + ", ".join((result.pair or {}).get("regressed_case_ids", [])))
    if output is not None:
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        report, junit = _render_report(result)
        (directory / "report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (directory / "junit.xml").write_text(junit, encoding="utf-8")
    return result.code
