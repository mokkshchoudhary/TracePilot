"""Validated synthetic evaluation cases and bounded JSONL utilities."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10_000
MAX_ROW_BYTES = 64 * 1024
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_TRACE_ID = re.compile(r"^[0-9a-fA-F]{32}$")
TASKS = {"customer_support", "document_retrieval", "invoice_extraction"}


@dataclass(frozen=True)
class ExpectedTool:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Document:
    id: str
    text: str


@dataclass(frozen=True)
class EvaluationCase:
    external_id: str
    task: str
    input: dict[str, Any]
    reference_answer: str | dict[str, Any] | None = None
    expected_tools: tuple[ExpectedTool, ...] | None = None
    documents: tuple[Document, ...] | None = None
    tags: tuple[str, ...] = ()
    source_trace_id: str | None = None
    expected_label: str = "pass"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "external_id": self.external_id,
            "task": self.task,
            "input": self.input,
        }
        if self.reference_answer is not None:
            result["reference_answer"] = self.reference_answer
        if self.expected_tools is not None:
            result["expected_tools"] = [
                {"name": item.name, "arguments": item.arguments} for item in self.expected_tools
            ]
        if self.documents is not None:
            result["documents"] = [{"id": item.id, "text": item.text} for item in self.documents]
        result["tags"] = list(self.tags)
        if self.source_trace_id is not None:
            result["source_trace_id"] = self.source_trace_id
        result["expected_label"] = self.expected_label
        result["metadata"] = self.metadata
        return result


@dataclass(frozen=True)
class RowError:
    line: int
    message: str


def validate_case(value: Any) -> tuple[EvaluationCase | None, list[str]]:
    """Validate a JSON-compatible object without including submitted values in errors."""
    if not isinstance(value, dict):
        return None, ["row must be a JSON object"]
    errors: list[str] = []
    allowed = {
        "external_id",
        "task",
        "input",
        "reference_answer",
        "expected_tools",
        "documents",
        "tags",
        "source_trace_id",
        "expected_label",
        "metadata",
    }
    if set(value) - allowed:
        errors.append("row contains unknown fields")
    external_id = value.get("external_id")
    if not isinstance(external_id, str) or not _ID.fullmatch(external_id):
        errors.append("external_id has invalid format")
    task = value.get("task")
    if task not in TASKS:
        errors.append("task is unsupported")
    content = value.get("input")
    if not isinstance(content, dict):
        errors.append("input must be a JSON object")
    reference = value.get("reference_answer")
    if reference is not None and not isinstance(reference, (str, dict)):
        errors.append("reference_answer must be a string or object")
    tools_value = value.get("expected_tools")
    tools: list[ExpectedTool] | None = None
    if tools_value is not None:
        if not isinstance(tools_value, list):
            errors.append("expected_tools must be a list")
        else:
            tools = []
            for item in tools_value:
                if (
                    not isinstance(item, dict)
                    or set(item) - {"name", "arguments"}
                    or not isinstance(item.get("name"), str)
                    or not item["name"]
                    or not isinstance(item.get("arguments", {}), dict)
                ):
                    errors.append("expected_tools contains an invalid item")
                    break
                tools.append(ExpectedTool(item["name"], item.get("arguments", {})))
    documents_value = value.get("documents")
    documents: list[Document] | None = None
    if documents_value is not None:
        if not isinstance(documents_value, list):
            errors.append("documents must be a list")
        else:
            documents = []
            for item in documents_value:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"id", "text"}
                    or not isinstance(item.get("id"), str)
                    or not item["id"]
                    or not isinstance(item.get("text"), str)
                ):
                    errors.append("documents contains an invalid item")
                    break
                documents.append(Document(item["id"], item["text"]))
    tags = value.get("tags", [])
    if not isinstance(tags, list) or any(
        not isinstance(tag, str) or not tag or len(tag) > 64 for tag in tags
    ):
        errors.append("tags must be short strings")
    source_id = value.get("source_trace_id")
    if source_id is not None and (
        not isinstance(source_id, str) or not _TRACE_ID.fullmatch(source_id)
    ):
        errors.append("source_trace_id must be a 32-character hex ID")
    label = value.get("expected_label", "pass")
    if label not in {"pass", "fail"}:
        errors.append("expected_label must be pass or fail")
    metadata = value.get("metadata", {})
    if not isinstance(metadata, dict) or len(metadata) > 32:
        errors.append("metadata must be a small object")
    try:
        if len(json.dumps(metadata, ensure_ascii=False).encode("utf-8")) > 4096:
            errors.append("metadata is too large")
    except (TypeError, ValueError):
        errors.append("metadata must contain JSON values")
    if errors:
        return None, errors
    # Validation above establishes these required fields; keep their types explicit
    # for mypy because the source mapping is intentionally treated as untrusted.
    assert isinstance(external_id, str)
    assert isinstance(task, str)
    assert isinstance(content, dict)
    return EvaluationCase(
        external_id=external_id,
        task=task,
        input=content,
        reference_answer=reference,
        expected_tools=tuple(tools) if tools is not None else None,
        documents=tuple(documents) if documents is not None else None,
        tags=tuple(tags),
        source_trace_id=source_id,
        expected_label=label,
        metadata=metadata,
    ), []


def import_jsonl(data: str | bytes) -> tuple[list[EvaluationCase], list[RowError]]:
    """Import bounded JSONL; row errors contain line numbers and safe messages only."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if len(raw) > MAX_FILE_BYTES:
        return [], [RowError(0, "input exceeds 5 MiB limit")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [], [RowError(0, "input must be UTF-8")]
    cases: list[EvaluationCase] = []
    errors: list[RowError] = []
    seen: set[str] = set()
    lines = text.splitlines()
    if len(lines) > MAX_ROWS:
        return [], [RowError(0, "input exceeds 10,000 row limit")]
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if len(line.encode("utf-8")) > MAX_ROW_BYTES:
            errors.append(RowError(line_number, "row exceeds 64 KiB limit"))
            continue
        try:
            value = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            errors.append(RowError(line_number, "invalid JSON row"))
            continue
        case, row_errors = validate_case(value)
        if row_errors:
            errors.extend(RowError(line_number, message) for message in row_errors)
            continue
        assert case is not None
        if case.external_id in seen:
            errors.append(RowError(line_number, "duplicate external_id"))
            continue
        seen.add(case.external_id)
        cases.append(case)
    return cases, errors


def export_jsonl(cases: list[EvaluationCase] | tuple[EvaluationCase, ...]) -> str:
    """Export with deterministic field order and compact UTF-8 JSON."""
    return "".join(
        json.dumps(case.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
        for case in cases
    )
