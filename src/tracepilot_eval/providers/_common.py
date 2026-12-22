"""Shared safe request and output helpers for model providers."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

import httpx

from tracepilot_eval.cases import EvaluationCase
from tracepilot_eval.providers.errors import (
    InvalidResponse,
    ProviderRejected,
    ProviderTimeout,
    ProviderUnavailable,
    RateLimited,
)
from tracepilot_eval.providers.mock import CandidateOutput, CandidateToolCall


def messages_for(case: EvaluationCase, prompt_text: str) -> list[dict[str, str]]:
    payload: dict[str, Any] = {"task": case.task, "input": case.input}
    if case.reference_answer is not None:
        payload["reference_answer"] = case.reference_answer
    if case.documents is not None:
        payload["documents"] = [{"id": doc.id, "text": doc.text} for doc in case.documents]
    if case.expected_tools is not None:
        payload["expected_tools"] = [
            {"name": item.name, "arguments": item.arguments} for item in case.expected_tools
        ]
    return [
        {"role": "system", "content": prompt_text},
        {"role": "user", "content": json.dumps(payload, ensure_ascii=False, sort_keys=True)},
    ]


def request_options(params: dict[str, Any] | None, seed: int) -> dict[str, Any]:
    params = params or {}
    result: dict[str, Any] = {}
    for key in ("temperature", "max_tokens", "seed"):
        if key in params:
            result[key] = params[key]
    if "seed" not in result and seed is not None:
        result["seed"] = seed
    if "tools" in params:
        result["tools"] = params["tools"]
    return result


def parse_json(response: httpx.Response) -> dict[str, Any]:
    try:
        value = response.json()
    except (ValueError, json.JSONDecodeError) as exc:
        raise InvalidResponse() from exc
    if not isinstance(value, dict):
        raise InvalidResponse()
    return value


def check_status(response: httpx.Response) -> None:
    code = response.status_code
    if code < 400:
        return
    if code == 429:
        raw = response.headers.get("retry-after") or response.headers.get("x-ratelimit-reset-after")
        retry_after = None
        if raw:
            try:
                retry_after = min(300.0, max(0.0, float(raw)))
            except ValueError:
                retry_after = None
        raise RateLimited(retry_after)
    if code >= 500:
        raise ProviderUnavailable(code)
    raise ProviderRejected(code)


def send_error(exc: Exception) -> None:
    if isinstance(exc, httpx.TimeoutException):
        raise ProviderTimeout() from exc
    if isinstance(exc, httpx.ConnectError):
        raise ProviderUnavailable() from exc


def parse_tool_calls(raw_calls: Any) -> list[CandidateToolCall]:
    if raw_calls is None:
        return []
    if not isinstance(raw_calls, list):
        raise InvalidResponse()
    result: list[CandidateToolCall] = []
    for raw in raw_calls:
        if not isinstance(raw, dict):
            raise InvalidResponse()
        function = raw.get("function", raw)
        if not isinstance(function, dict):
            raise InvalidResponse()
        name = function.get("name")
        arguments = function.get("arguments", {})
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except (ValueError, json.JSONDecodeError) as exc:
                raise InvalidResponse() from exc
        if not isinstance(name, str) or not name or not isinstance(arguments, dict):
            raise InvalidResponse()
        result.append(CandidateToolCall(name, arguments))
    return result


def make_output(
    text: str,
    tool_calls: list[CandidateToolCall],
    model: str,
    provider: str,
    latency_ms: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> CandidateOutput:
    if (
        not isinstance(text, str)
        or not isinstance(input_tokens, int)
        or not isinstance(output_tokens, int)
    ):
        raise InvalidResponse()
    if input_tokens < 0 or output_tokens < 0:
        raise InvalidResponse()
    cited = list(dict.fromkeys(re.findall(r"\[([A-Za-z0-9_.:-]{1,128})\]", text)))
    structured = None
    try:
        candidate = json.loads(text)
    except (ValueError, json.JSONDecodeError):
        pass
    else:
        if isinstance(candidate, dict):
            structured = candidate
    return CandidateOutput(
        text=text,
        tool_calls=tool_calls,
        cited_doc_ids=cited,
        structured=structured,
        latency_ms=round(latency_ms, 3),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        provider=provider,
        model=model,
    )


def sse_data(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    done = False
    for line in lines:
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            done = True
            return
        try:
            value = json.loads(data)
        except (ValueError, json.JSONDecodeError) as exc:
            raise InvalidResponse() from exc
        if not isinstance(value, dict):
            raise InvalidResponse()
        yield value
    if not done:
        raise InvalidResponse()


def elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000
