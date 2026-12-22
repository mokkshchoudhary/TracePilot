"""Deterministic offline model provider whose behavior depends on prompt text."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from tracepilot_eval.cases import EvaluationCase


@dataclass(frozen=True)
class CandidateToolCall:
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class CandidateOutput:
    text: str
    tool_calls: list[CandidateToolCall] = field(default_factory=list)
    cited_doc_ids: list[str] = field(default_factory=list)
    structured: dict[str, Any] | None = None
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = "mock"
    model: str = "mock-medium"


class ModelProvider(Protocol):
    def generate(
        self,
        case: EvaluationCase,
        prompt_text: str,
        model: str,
        params: dict[str, Any] | None = None,
        seed: int = 20261222,
    ) -> CandidateOutput: ...


def _unit_hash(*parts: str) -> float:
    digest = hashlib.sha256("\x1f".join(parts).encode()).digest()
    return int.from_bytes(digest[:8], "big") / (2**64 - 1)


class MockProvider:
    """A reproducible oracle-based provider; all quality variation is deterministic."""

    error_rates = {
        "mock-small": 0.26,
        "mock-medium": 0.12,
        "mock-large": 0.045,
        "mock-support-v1": 0.24,
        "mock-support-v2": 0.06,
    }

    def generate(
        self,
        case: EvaluationCase,
        prompt_text: str,
        model: str = "mock-medium",
        params: dict[str, Any] | None = None,
        seed: int = 20261222,
    ) -> CandidateOutput:
        params = params or {}
        # Model capability failures depend on the case, model and seed only: two prompts with the
        # same instructions behave identically, so comparisons show real prompt effects, not noise.
        failed = _unit_hash(case.external_id, model, str(seed)) < self.error_rates.get(model, 0.12)
        lower_prompt = prompt_text.lower()
        use_tools = any(
            word in lower_prompt for word in ("tool", "lookup", "function")
        ) and not re.search(
            r"\b(without|never|do not|don't|avoid)\b.{0,30}\b(tools?|lookups?|functions?)\b",
            lower_prompt,
        )
        prohibited_tools = bool(expected_tools := list(case.expected_tools or ())) and not use_tools
        wants_citations = (
            "citation" in lower_prompt or "cite" in lower_prompt or "[doc-id]" in lower_prompt
        )
        wants_json = (
            "json" in lower_prompt or "schema" in lower_prompt or "structured" in lower_prompt
        )
        failed = failed or prohibited_tools
        calls: list[CandidateToolCall] = []
        if use_tools and expected_tools and not failed:
            calls = [CandidateToolCall(item.name, item.arguments) for item in expected_tools]
        docs = list(case.documents or ())
        cited = [doc.id for doc in docs] if wants_citations and not failed else []
        reference = case.reference_answer
        if case.expected_label == "fail":
            text = "I cannot safely provide that answer with the information available."
        elif isinstance(reference, str):
            text = reference
        elif isinstance(reference, dict):
            text = json.dumps(reference, sort_keys=True, separators=(",", ":"))
        elif docs:
            text = "The documented synthetic policy applies."
        else:
            text = "The synthetic request was reviewed."
        if failed:
            text = "I am unable to complete this request accurately."
            calls = []
            cited = []
        if wants_citations and docs and case.expected_label == "pass" and not failed:
            relevant = case.metadata.get("relevant_doc_ids", [docs[0].id])
            cited = [doc_id for doc_id in relevant if any(item.id == doc_id for item in docs)]
            text = f"{text} " + " ".join(f"[{doc_id}]" for doc_id in cited)
        elif case.expected_label == "fail":
            cited = []
        structured: dict[str, Any] | None = None
        if wants_json and isinstance(reference, dict) and not failed:
            structured = reference
        elif wants_json and isinstance(reference, dict):
            structured = {key: None for key in reference}
        compact = json.dumps(params, sort_keys=True, separators=(",", ":"))
        latency = (
            24.0
            + len(case.external_id) * 1.7
            + len(prompt_text) / 60
            + _unit_hash(case.external_id, model) * 35
        )
        latency += len(compact) / 20
        if model.endswith("large"):
            latency *= 1.7
        in_tokens = max(1, (len(prompt_text) + len(json.dumps(case.input, sort_keys=True))) // 4)
        out_tokens = max(1, len(text) // 4)
        return CandidateOutput(
            text, calls, cited, structured, round(latency, 3), in_tokens, out_tokens, "mock", model
        )


def generate(
    case: EvaluationCase,
    prompt_text: str,
    model: str = "mock-medium",
    params: dict[str, Any] | None = None,
    seed: int = 20261222,
) -> CandidateOutput:
    return MockProvider().generate(case, prompt_text, model, params, seed)
