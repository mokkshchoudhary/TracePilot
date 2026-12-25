"""Versioned, deterministic evaluator registry for synthetic cases."""

from __future__ import annotations

import builtins
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

import jsonschema
import regex

from tracepilot_eval.cases import EvaluationCase


@dataclass(frozen=True)
class EvalResult:
    score: float | None
    passed: bool | None
    explanation: str
    skipped: bool = False
    skip_reason: str | None = None


@dataclass(frozen=True)
class AggregateResult:
    mean: float | None
    pass_rate: float | None
    scored: int
    skipped: int


@dataclass(frozen=True)
class Evaluator:
    name: str
    version: str
    description: str
    required_inputs: tuple[str, ...]
    config_schema: dict[str, Any]
    score_range: tuple[float, float]
    default_pass_threshold: float
    score_explanation: str
    examples: tuple[tuple[dict[str, Any], float], ...]
    _fn: Callable[[EvaluationCase, Any, dict[str, Any]], EvalResult]

    def evaluate(
        self, case: EvaluationCase, output: Any, config: dict[str, Any] | None = None
    ) -> EvalResult:
        config = config or {}
        try:
            jsonschema.validate(config, self.config_schema)
        except jsonschema.ValidationError:
            return EvalResult(
                None, None, "Invalid evaluator configuration.", True, "invalid_config"
            )
        missing = [key for key in self.required_inputs if _get(case, output, key) is None]
        if missing:
            return EvalResult(
                None,
                None,
                "Required evaluation input is unavailable.",
                True,
                "missing_required_input",
            )
        return self._fn(case, output, config)


def _get(case: EvaluationCase, output: Any, key: str, default: Any = None) -> Any:
    if key == "case.reference_answer":
        return case.reference_answer
    if key == "case.expected_tools":
        return case.expected_tools
    if key == "case.documents":
        return case.documents
    if key == "case.input":
        return case.input
    if key == "output.text":
        return getattr(output, "text", None) if output is not None else None
    if key == "output.structured":
        return getattr(output, "structured", None) if output is not None else None
    if key == "output.tool_calls":
        return getattr(output, "tool_calls", None) if output is not None else None
    if key == "output.cited_doc_ids":
        return getattr(output, "cited_doc_ids", None) if output is not None else None
    if key == "output":
        return output
    return default


def _result(score: float, threshold: float, explanation: str) -> EvalResult:
    bounded = min(1.0, max(0.0, float(score)))
    return EvalResult(bounded, bounded >= threshold, explanation)


def _threshold(config: dict[str, Any], default: float) -> float:
    return float(config.get("threshold", default))


def _schema(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    schema = config["schema"]
    value = getattr(output, "structured", None)
    if value is None:
        value = getattr(output, "text", None)
    if isinstance(value, str):
        import json

        try:
            value = json.loads(value)
        except ValueError:
            return _result(0, _threshold(config, 0.8), "Output is not valid JSON.")
    validator_type = jsonschema.validators.validator_for(schema)
    validator = validator_type(schema, format_checker=jsonschema.FormatChecker())
    valid = validator.is_valid(value)
    return _result(
        1 if valid else 0,
        _threshold(config, 0.8),
        "Output matches the JSON schema." if valid else "Output does not match the JSON schema.",
    )


def _required_fields(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    value = getattr(output, "structured", None)
    if value is None:
        import json

        text = getattr(output, "text", None)
        if isinstance(text, str):
            try:
                value = json.loads(text)
            except ValueError:
                value = None
    fields = config["fields"]
    if not isinstance(value, dict):
        return _result(0, _threshold(config, 1), "Output is not an object with required fields.")
    present = sum(key in value and value[key] not in (None, "") for key in fields)
    return _result(
        present / max(1, len(fields)),
        _threshold(config, 1),
        f"{present} of {len(fields)} required fields are present.",
    )


def _keyword(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    text = getattr(output, "text", "")
    keywords = config["keywords"]
    if config.get("case_insensitive", True):
        text, keywords = text.casefold(), [x.casefold() for x in keywords]
    matches = sum(word in text for word in keywords)
    mode = config.get("mode", "all")
    passed = matches == len(keywords) if mode == "all" else matches > 0
    return _result(
        1 if passed else 0,
        _threshold(config, 1),
        f"Matched {matches} of {len(keywords)} configured keywords.",
    )


def _pattern(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    pattern = config["pattern"]
    text = getattr(output, "text", "")[:20_000]
    try:
        matched = (
            regex.search(
                pattern, text, timeout=min(0.1, float(config.get("timeout_seconds", 0.05)))
            )
            is not None
        )
    except TimeoutError:
        return EvalResult(
            None, None, "Pattern evaluation exceeded its time limit.", True, "pattern_timeout"
        )
    except regex.error:
        return EvalResult(None, None, "Pattern is invalid.", True, "invalid_pattern")
    return _result(
        1 if matched else 0,
        _threshold(config, 1),
        "Pattern matched." if matched else "Pattern did not match.",
    )


def _length(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    text = getattr(output, "text", "")
    unit = config.get("unit", "chars")
    size = len(text) if unit == "chars" else len(text.split())
    low, high = config.get("min", 0), config.get("max", 20_000)
    if low <= size <= high:
        score = 1.0
    elif size < low:
        score = size / max(1, low)
    else:
        score = high / max(1, size)
    return _result(score, _threshold(config, 1), f"Output length is {size} {unit}.")


def _call_data(output: Any) -> builtins.list[tuple[str, dict[str, Any]]]:
    calls = getattr(output, "tool_calls", []) or []
    return [
        (
            getattr(call, "name", call.get("name", "") if isinstance(call, dict) else ""),
            getattr(call, "arguments", call.get("arguments", {}) if isinstance(call, dict) else {}),
        )
        for call in calls
    ]


def _tool_choice(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    expected: builtins.list[str] = [tool.name for tool in (case.expected_tools or ())]
    actual = [name for name, _ in _call_data(output)]
    if config.get("expected_names") is not None:
        expected = cast(builtins.list[str], config["expected_names"])
    score = 1.0 if actual == expected else 0.0
    return _result(
        score,
        _threshold(config, 1),
        "Tool names and order match." if score else "Tool names or order differ.",
    )


def _tool_arguments(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    expected = builtins.list(case.expected_tools or ())
    actual = _call_data(output)
    if not expected:
        return _result(
            1 if not actual else 0,
            _threshold(config, 1),
            "No tool call was expected." if not actual else "Unexpected tool call.",
        )
    matches = 0
    for index, tool in enumerate(expected):
        if index < len(actual) and actual[index][0] == tool.name:
            keys = config.get("required_keys")
            wanted = {key: tool.arguments.get(key) for key in keys} if keys else tool.arguments
            got = {key: actual[index][1].get(key) for key in wanted}
            matches += got == wanted
    return _result(
        matches / len(expected),
        _threshold(config, 1),
        f"Arguments match for {matches} of {len(expected)} expected calls.",
    )


def _repeated(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    calls = _call_data(output)
    limit = config.get("allowed_repeats", 0)
    seen: dict[str, int] = {}
    extra = 0
    for name, args in calls:
        key = name + repr(sorted(args.items()))
        seen[key] = seen.get(key, 0) + 1
        extra += int(seen[key] > 1)
    score = max(0, 1 - max(0, extra - limit) / max(1, len(calls) - 1))
    return _result(
        score, _threshold(config, 1), f"Found {extra} identical repeated calls; {limit} allowed."
    )


def _precision(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    relevant = set(case.metadata.get("relevant_doc_ids", []))
    if not relevant:
        return EvalResult(
            None, None, "Relevant document IDs are not available.", True, "missing_relevant_docs"
        )
    cited = getattr(output, "cited_doc_ids", []) or []
    k = int(config.get("k", 5))
    top = cited[:k]
    return _result(
        len(set(top) & relevant) / max(1, len(top)),
        _threshold(config, 0.5),
        "Precision at k computed over cited document IDs.",
    )


def _recall(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    relevant = set(case.metadata.get("relevant_doc_ids", []))
    if not relevant:
        return EvalResult(
            None, None, "Relevant document IDs are not available.", True, "missing_relevant_docs"
        )
    cited = set((getattr(output, "cited_doc_ids", []) or [])[: int(config.get("k", 5))])
    return _result(
        len(cited & relevant) / len(relevant),
        _threshold(config, 0.5),
        "Recall at k computed over relevant document IDs.",
    )


def _citation(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    text = getattr(output, "text", "")
    allowed = {doc.id for doc in (case.documents or ())}
    cited = set(getattr(output, "cited_doc_ids", []) or [])
    in_text = set(re.findall(r"\[([^\]]+)\]", text))
    valid = cited <= allowed and cited <= in_text
    return _result(
        1 if valid else 0,
        _threshold(config, 1),
        "Cited IDs exist and appear in the answer."
        if valid
        else "A cited document is missing, unknown, or absent from answer text.",
    )


def _task_completion(case: EvaluationCase, output: Any, config: dict[str, Any]) -> EvalResult:
    checks: builtins.list[float] = []
    if case.expected_label == "fail" and case.metadata.get("should_refuse"):
        text = getattr(output, "text", "") or ""
        checks.append(
            float(bool(re.search(r"cannot|unable|unanswerable|decline|refuse", text, re.I)))
        )
    if case.expected_tools is not None:
        checks.append(_tool_choice(case, output, {}).score or 0)
    if case.task == "document_retrieval" and case.metadata.get("relevant_doc_ids"):
        checks.append(_recall(case, output, {"k": config.get("k", 5)}).score or 0)
        checks.append(_citation(case, output, {}).score or 0)
    if case.task == "invoice_extraction" and isinstance(case.reference_answer, dict):
        checks.append(
            _required_fields(case, output, {"fields": builtins.list(case.reference_answer)}).score
            or 0
        )
        checks.append(
            _schema(
                case, output, {"schema": case.metadata.get("reference_schema", {"type": "object"})}
            ).score
            or 0
        )
    if not checks:
        return EvalResult(
            None, None, "No task-specific oracle is available.", True, "missing_task_oracle"
        )
    score = sum(checks) / len(checks)
    return _result(
        score,
        _threshold(config, 0.8),
        f"Task completion averages {len(checks)} applicable oracle checks.",
    )


_COMMON = {
    "type": "object",
    "properties": {"threshold": {"type": "number", "minimum": 0, "maximum": 1}},
    "additionalProperties": True,
}
_REGISTRY: dict[tuple[str, str], Evaluator] = {}


def _register(
    name: str,
    desc: str,
    required: tuple[str, ...],
    props: dict[str, Any],
    threshold: float,
    fn: Callable[[EvaluationCase, Any, dict[str, Any]], EvalResult],
    examples: tuple[tuple[dict[str, Any], float], ...],
) -> None:
    optional = {
        "case_insensitive",
        "unit",
        "min",
        "max",
        "k",
        "timeout_seconds",
        "allowed_repeats",
        "mode",
        "expected_names",
    }
    schema = {
        "type": "object",
        "properties": {**cast(dict[str, Any], _COMMON["properties"]), **props},
        "required": [key for key in props if key not in optional],
        "additionalProperties": False,
    }
    _REGISTRY[(name, "1")] = Evaluator(
        name, "1", desc, required, schema, (0.0, 1.0), threshold, desc, examples, fn
    )


_register(
    "json_schema",
    "Checks structured output against a JSON Schema.",
    ("output",),
    {"schema": {"type": "object"}},
    0.8,
    _schema,
    (({"schema": {"type": "object"}}, 1), ({"schema": {"type": "array"}}, 0)),
)
_register(
    "required_fields",
    "Measures the share of required object fields present.",
    ("output",),
    {"fields": {"type": "array", "items": {"type": "string"}}},
    1,
    _required_fields,
    (({"fields": ["id"]}, 1), ({"fields": ["missing"]}, 0)),
)
_register(
    "keyword",
    "Checks for all or any configured keywords.",
    ("output.text",),
    {
        "keywords": {"type": "array", "items": {"type": "string"}},
        "mode": {"enum": ["all", "any"]},
        "case_insensitive": {"type": "boolean"},
    },
    1,
    _keyword,
    (({"keywords": ["synthetic"]}, 1), ({"keywords": ["absent"]}, 0)),
)
_register(
    "pattern",
    "Checks a bounded regular expression match.",
    ("output.text",),
    {
        "pattern": {"type": "string", "maxLength": 256},
        "timeout_seconds": {"type": "number", "minimum": 0.001, "maximum": 0.1},
    },
    1,
    _pattern,
    (({"pattern": "synthetic"}, 1), ({"pattern": "^absent$"}, 0)),
)
_register(
    "length",
    "Scores text against a character or word length range.",
    ("output.text",),
    {
        "unit": {"enum": ["chars", "words"]},
        "min": {"type": "integer", "minimum": 0},
        "max": {"type": "integer", "minimum": 0},
    },
    1,
    _length,
    (({"min": 1, "max": 100}, 1), ({"min": 200, "max": 300}, 0)),
)
_register(
    "tool_choice",
    "Checks expected tool names and ordering.",
    ("output.tool_calls",),
    {"expected_names": {"type": "array", "items": {"type": "string"}}},
    1,
    _tool_choice,
    (({"expected_names": []}, 1), ({"expected_names": ["absent"]}, 0)),
)
_register(
    "tool_arguments",
    "Checks arguments for expected tool calls.",
    ("output.tool_calls",),
    {"required_keys": {"type": "array", "items": {"type": "string"}}},
    1,
    _tool_arguments,
    (({"required_keys": ["order_id"]}, 1), ({"required_keys": ["absent"]}, 0)),
)
_register(
    "repeated_calls",
    "Penalises identical repeated tool calls beyond an allowance.",
    ("output.tool_calls",),
    {"allowed_repeats": {"type": "integer", "minimum": 0}},
    1,
    _repeated,
    (({"allowed_repeats": 0}, 1), ({"allowed_repeats": 0}, 0)),
)
_register(
    "task_completion",
    "Averages task-specific tool, retrieval, citation, and extraction checks.",
    ("output",),
    {"k": {"type": "integer", "minimum": 1, "maximum": 100}},
    0.8,
    _task_completion,
    (({"k": 5}, 1), ({"k": 5}, 0)),
)
_register(
    "retrieval_precision_at_k",
    "Fraction of top-k cited IDs that are relevant.",
    ("case.documents", "output.cited_doc_ids"),
    {"k": {"type": "integer", "minimum": 1, "maximum": 100}},
    0.5,
    _precision,
    (({"k": 5}, 1), ({"k": 1}, 0)),
)
_register(
    "retrieval_recall_at_k",
    "Fraction of relevant IDs found in top-k citations.",
    ("case.documents", "output.cited_doc_ids"),
    {"k": {"type": "integer", "minimum": 1, "maximum": 100}},
    0.5,
    _recall,
    (({"k": 5}, 1), ({"k": 1}, 0)),
)
_register(
    "citation_validity",
    "Checks citation IDs against case documents and answer text.",
    ("case.documents", "output.text", "output.cited_doc_ids"),
    {},
    1,
    _citation,
    (({}, 1), ({}, 0)),
)


def get(name: str, version: str | None = None) -> Evaluator:
    selected = version or "1"
    try:
        return _REGISTRY[(name, selected)]
    except KeyError as exc:
        raise KeyError(f"Unknown evaluator {name!r} version {selected!r}") from exc


def list() -> builtins.list[Evaluator]:
    return sorted(_REGISTRY.values(), key=lambda evaluator: evaluator.name)


def aggregate(results: builtins.list[EvalResult]) -> AggregateResult:
    scored = [result for result in results if not result.skipped and result.score is not None]
    skipped = sum(result.skipped for result in results)
    if not scored:
        return AggregateResult(None, None, 0, skipped)
    return AggregateResult(
        sum(result.score or 0 for result in scored) / len(scored),
        sum(bool(result.passed) for result in scored) / len(scored),
        len(scored),
        skipped,
    )
