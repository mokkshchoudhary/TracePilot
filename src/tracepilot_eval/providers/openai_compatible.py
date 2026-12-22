"""OpenAI-compatible adapter; verified against local fixtures, not live services."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from tracepilot_eval.cases import EvaluationCase
from tracepilot_eval.providers._common import (
    check_status,
    elapsed_ms,
    make_output,
    messages_for,
    parse_json,
    parse_tool_calls,
    request_options,
    sse_data,
)
from tracepilot_eval.providers.errors import InvalidResponse, ProviderTimeout, ProviderUnavailable


class OpenAICompatibleProvider:
    def __init__(
        self,
        base_url: str,
        api_key: str | Callable[[], str | None] | None = None,
        timeout: float = 30,
        default_headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.default_headers = dict(default_headers or {})

    def generate(
        self,
        case: EvaluationCase,
        prompt_text: str,
        model: str,
        params: dict[str, Any] | None = None,
        seed: int = 20261222,
    ):
        params = params or {}
        streaming = params.get("stream", False) is True
        body: dict[str, Any] = {
            "model": model,
            "messages": messages_for(case, prompt_text),
            **request_options(params, seed),
        }
        if streaming:
            body["stream"] = True
            body["stream_options"] = {"include_usage": True}
        headers = self.default_headers.copy()
        api_key = self.api_key() if callable(self.api_key) else self.api_key
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout, headers=headers) as client:
                if streaming:
                    with client.stream(
                        "POST", f"{self.base_url}/chat/completions", json=body
                    ) as response:
                        check_status(response)
                        content, calls, input_tokens, output_tokens = self._stream(response)
                else:
                    response = client.post(f"{self.base_url}/chat/completions", json=body)
                    check_status(response)
                    content, calls, input_tokens, output_tokens = self._response(
                        parse_json(response)
                    )
        except httpx.TimeoutException as exc:
            raise ProviderTimeout() from exc
        except httpx.ConnectError as exc:
            raise ProviderUnavailable() from exc
        return make_output(
            content,
            calls,
            model,
            "openai_compatible",
            elapsed_ms(started),
            input_tokens,
            output_tokens,
        )

    @staticmethod
    def _response(value: dict[str, Any]):
        choices = value.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise InvalidResponse()
        message = choices[0].get("message")
        if not isinstance(message, dict):
            raise InvalidResponse()
        content = message.get("content")
        if content is None and message.get("tool_calls"):
            content = ""
        if not isinstance(content, str):
            raise InvalidResponse()
        calls = parse_tool_calls(message.get("tool_calls"))
        usage = value.get("usage") or {}
        if not isinstance(usage, dict):
            raise InvalidResponse()
        details = usage.get("prompt_tokens_details") or {}
        if not isinstance(details, dict):
            raise InvalidResponse()
        input_tokens = usage.get("prompt_tokens", 0) - details.get("cached_tokens", 0)
        output_tokens = usage.get("completion_tokens", 0)
        cached = details.get("cached_tokens", 0)
        if not all(
            isinstance(x, int) and not isinstance(x, bool) and x >= 0
            for x in (input_tokens, output_tokens, cached)
        ):
            raise InvalidResponse()
        return content, calls, input_tokens + cached, output_tokens

    @staticmethod
    def _stream(response: httpx.Response):
        content: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        input_tokens = output_tokens = 0
        for chunk in sse_data(response.iter_lines()):
            choices = chunk.get("choices", [])
            if choices:
                if not isinstance(choices, list) or not isinstance(choices[0], dict):
                    raise InvalidResponse()
                delta = choices[0].get("delta", {})
                if not isinstance(delta, dict):
                    raise InvalidResponse()
                piece = delta.get("content")
                if piece is not None:
                    if not isinstance(piece, str):
                        raise InvalidResponse()
                    content.append(piece)
                raw_calls = delta.get("tool_calls", [])
                if not isinstance(raw_calls, list):
                    raise InvalidResponse()
                for raw in raw_calls:
                    if not isinstance(raw, dict) or not isinstance(raw.get("index", 0), int):
                        raise InvalidResponse()
                    idx = raw.get("index", 0)
                    current = calls.setdefault(idx, {"function": {"name": "", "arguments": ""}})
                    function = raw.get("function", {})
                    if not isinstance(function, dict):
                        raise InvalidResponse()
                    if "name" in function:
                        if not isinstance(function["name"], str):
                            raise InvalidResponse()
                        current["function"]["name"] += function["name"]
                    if "arguments" in function:
                        if not isinstance(function["arguments"], str):
                            raise InvalidResponse()
                        current["function"]["arguments"] += function["arguments"]
            usage = chunk.get("usage")
            if usage is not None:
                if not isinstance(usage, dict):
                    raise InvalidResponse()
                details = usage.get("prompt_tokens_details") or {}
                if not isinstance(details, dict):
                    raise InvalidResponse()
                input_tokens = usage.get("prompt_tokens", 0)
                output_tokens = usage.get("completion_tokens", 0)
                if not all(
                    isinstance(x, int) and not isinstance(x, bool) and x >= 0
                    for x in (input_tokens, output_tokens)
                ):
                    raise InvalidResponse()
        parsed_calls = parse_tool_calls(list(calls.values()))
        return "".join(content), parsed_calls, input_tokens, output_tokens
