"""Ollama chat adapter. Tests use local fixtures; docs/real-model-comparison.md has a real run."""

from __future__ import annotations

import json
import time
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
)
from tracepilot_eval.providers.errors import InvalidResponse, ProviderTimeout, ProviderUnavailable


class OllamaProvider:
    def __init__(self, base_url: str = "http://127.0.0.1:11434", timeout: float = 60) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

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
        options = {"seed": params.get("seed", seed)}
        options.update(
            {key: params[key] for key in ("temperature", "num_predict") if key in params}
        )
        if "max_tokens" in params:
            options["num_predict"] = params["max_tokens"]
        body = {
            "model": model,
            "messages": messages_for(case, prompt_text),
            "stream": streaming,
            "options": options,
        }
        if "tools" in params:
            body["tools"] = params["tools"]
        started = time.perf_counter()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                if streaming:
                    with client.stream("POST", f"{self.base_url}/api/chat", json=body) as response:
                        check_status(response)
                        content, calls, input_tokens, output_tokens = self._stream(response)
                else:
                    response = client.post(f"{self.base_url}/api/chat", json=body)
                    check_status(response)
                    content, calls, input_tokens, output_tokens = self._response(
                        parse_json(response)
                    )
        except httpx.TimeoutException as exc:
            raise ProviderTimeout() from exc
        except httpx.ConnectError as exc:
            raise ProviderUnavailable() from exc
        return make_output(
            content, calls, model, "ollama", elapsed_ms(started), input_tokens, output_tokens
        )

    @staticmethod
    def _response(value: dict[str, Any]):
        message = value.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise InvalidResponse()
        tokens = (value.get("prompt_eval_count", 0), value.get("eval_count", 0))
        if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in tokens):
            raise InvalidResponse()
        return message["content"], parse_tool_calls(message.get("tool_calls")), *tokens

    @classmethod
    def _stream(cls, response: httpx.Response):
        chunks = response.iter_lines()
        content: list[str] = []
        calls: list[dict[str, Any]] = []
        final = None
        for line in chunks:
            if not line:
                continue
            try:
                value = json.loads(line)
            except (ValueError, json.JSONDecodeError) as exc:
                raise InvalidResponse() from exc
            if not isinstance(value, dict) or not isinstance(value.get("message"), dict):
                raise InvalidResponse()
            message = value["message"]
            piece = message.get("content", "")
            if not isinstance(piece, str):
                raise InvalidResponse()
            content.append(piece)
            if message.get("tool_calls"):
                if not isinstance(message["tool_calls"], list):
                    raise InvalidResponse()
                calls.extend(message["tool_calls"])
            if value.get("done") is True:
                final = value
        if final is None:
            raise InvalidResponse()
        tokens = (final.get("prompt_eval_count", 0), final.get("eval_count", 0))
        if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in tokens):
            raise InvalidResponse()
        return "".join(content), parse_tool_calls(calls), *tokens
