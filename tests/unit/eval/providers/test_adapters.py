"""Adapters are verified against local HTTP fixtures only, not live services."""

from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tracepilot_eval.cases import Document, EvaluationCase
from tracepilot_eval.providers.errors import (
    InvalidResponse,
    ProviderRejected,
    ProviderTimeout,
    ProviderUnavailable,
    RateLimited,
)
from tracepilot_eval.providers.ollama import OllamaProvider
from tracepilot_eval.providers.openai_compatible import OpenAICompatibleProvider


class FixtureServer:
    def __init__(self, responder):
        self.responder = responder
        self.last_body = b""
        self.last_headers = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                outer.last_body = self.rfile.read(length)
                outer.last_headers = dict(self.headers.items())
                status, headers, body, content_type = outer.responder(self)
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                if body:
                    self.wfile.write(body)

            def log_message(self, _format, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)


@pytest.fixture
def case():
    return EvaluationCase(
        "synthetic-case",
        "document_retrieval",
        {"question": "synthetic question"},
        documents=(Document("policy-1", "synthetic document"),),
    )


def adapter(kind, url, timeout=1, api_key=None):
    if kind == "openai_compatible":
        return OpenAICompatibleProvider(url, api_key=api_key, timeout=timeout)
    return OllamaProvider(url, timeout=timeout)


def response_for(kind, *, text="answer [policy-1]", calls=None, stream=False):
    calls = calls or []
    if kind == "openai_compatible":
        if stream:
            chunks = [
                {"choices": [{"delta": {"content": "answer "}}]},
                {"choices": [{"delta": {"content": "[policy-1]"}}]},
                {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 3}},
            ]
            return (
                200,
                {},
                (
                    "".join(f"data: {json.dumps(x)}\n\n" for x in chunks) + "data: [DONE]\n\n"
                ).encode(),
                "text/event-stream",
            )
        value = {
            "choices": [{"message": {"content": text, "tool_calls": calls}}],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 3,
                "prompt_tokens_details": {"cached_tokens": 2},
            },
        }
    else:
        if stream:
            lines = [
                {"message": {"content": "answer "}, "done": False},
                {"message": {"content": "[policy-1]"}, "done": False},
                {
                    "message": {"content": ""},
                    "done": True,
                    "prompt_eval_count": 12,
                    "eval_count": 3,
                },
            ]
            return (
                200,
                {},
                ("".join(json.dumps(x) + "\n" for x in lines)).encode(),
                "application/x-ndjson",
            )
        value = {
            "message": {"content": text, "tool_calls": calls},
            "prompt_eval_count": 12,
            "eval_count": 3,
        }
    return 200, {}, json.dumps(value).encode(), "application/json"


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_success_maps_text_usage_citations_structured_and_latency(kind, case):
    text = '{"ok":true}'
    with FixtureServer(lambda _: response_for(kind, text=text)) as server:
        output = adapter(kind, server.url).generate(
            case, "Use docs", "fixture-model", {"temperature": 0.1}
        )
    assert output.text == text
    assert output.provider == kind and output.model == "fixture-model"
    assert output.input_tokens == 12 and output.output_tokens == 3
    assert output.cited_doc_ids == [] and output.structured == {"ok": True}
    assert output.latency_ms > 0


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_streamed_response_is_assembled_with_usage(kind, case):
    with FixtureServer(lambda _: response_for(kind, stream=True)) as server:
        output = adapter(kind, server.url).generate(
            case, "Use docs", "fixture-model", {"stream": True}
        )
    assert output.text == "answer [policy-1]"
    assert output.input_tokens == 12 and output.output_tokens == 3
    assert output.cited_doc_ids == ["policy-1"]


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_rate_limit_retry_after_is_transient_and_capped(kind, case):
    with FixtureServer(
        lambda _: (429, {"Retry-After": "12"}, b"private body", "text/plain")
    ) as server:
        with pytest.raises(RateLimited) as caught:
            adapter(kind, server.url).generate(case, "secret prompt", "model")
    assert caught.value.transient and caught.value.retry_after == 12
    assert "private body" not in str(caught.value) and "secret prompt" not in str(caught.value)


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_rate_limit_provider_header_is_parsed_and_capped(kind, case):
    with FixtureServer(
        lambda _: (429, {"X-RateLimit-Reset-After": "999"}, b"", "text/plain")
    ) as server:
        with pytest.raises(RateLimited) as caught:
            adapter(kind, server.url).generate(case, "prompt", "model")
    assert caught.value.retry_after == 300


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
@pytest.mark.parametrize("status", [500, 503])
def test_server_failures_are_unavailable(kind, status, case):
    with FixtureServer(lambda _: (status, {}, b"private", "text/plain")) as server:
        with pytest.raises(ProviderUnavailable) as caught:
            adapter(kind, server.url).generate(case, "secret prompt", "model")
    assert caught.value.transient and f"HTTP {status}" in str(caught.value)
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_bad_request_is_permanent_rejection(kind, case):
    with FixtureServer(lambda _: (400, {}, b"api-key-secret prompt", "text/plain")) as server:
        with pytest.raises(ProviderRejected) as caught:
            adapter(kind, server.url).generate(case, "secret prompt", "model")
    assert not caught.value.transient and "HTTP 400" in str(caught.value)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
@pytest.mark.parametrize("bad_kind", ["json", "missing"])
def test_invalid_json_and_missing_fields_are_invalid_response(kind, bad_kind, case):
    def responder(_):
        if bad_kind == "json":
            return 200, {}, b"not-json", "application/json"
        payload = {"choices": []} if kind == "openai_compatible" else {"message": {}}
        return 200, {}, json.dumps(payload).encode(), "application/json"

    with FixtureServer(responder) as server:
        with pytest.raises(InvalidResponse) as caught:
            adapter(kind, server.url).generate(case, "prompt", "model")
    assert not caught.value.transient


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_malformed_stream_chunk_is_invalid_response(kind, case):
    content_type = "text/event-stream" if kind == "openai_compatible" else "application/x-ndjson"
    line = b"data: {broken}\n\ndata: [DONE]\n" if kind == "openai_compatible" else b"{broken}\n"
    with FixtureServer(lambda _: (200, {}, line, content_type)) as server:
        with pytest.raises(InvalidResponse):
            adapter(kind, server.url).generate(case, "prompt", "model", {"stream": True})


def test_openai_stream_assembles_fragmented_tool_call(case):
    chunks = [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "look"}}]}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "up", "arguments": '{"id":'}}
                        ]
                    }
                }
            ]
        },
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"x"}'}}]}}]},
        {"choices": [], "usage": {"prompt_tokens": 2, "completion_tokens": 1}},
    ]
    payload = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    with FixtureServer(lambda _: (200, {}, payload.encode(), "text/event-stream")) as server:
        output = adapter("openai_compatible", server.url).generate(
            case, "Use the tool", "model", {"stream": True}
        )
    assert [(call.name, call.arguments) for call in output.tool_calls] == [("lookup", {"id": "x"})]


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_connection_failure_is_transient_provider_unavailable(kind, case):
    provider = adapter(kind, "http://127.0.0.1:1", timeout=0.1)
    with pytest.raises((ProviderUnavailable, ProviderTimeout)) as caught:
        provider.generate(case, "prompt", "model")
    assert caught.value.transient


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_timeout_is_bounded_and_classified(kind, case):
    def responder(_):
        time.sleep(0.25)
        return response_for(kind)

    with FixtureServer(responder) as server:
        started = time.monotonic()
        with pytest.raises(ProviderTimeout):
            adapter(kind, server.url, timeout=0.05).generate(case, "prompt", "model")
        assert time.monotonic() - started < 0.2


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_tool_calls_are_parsed(kind, case):
    calls = [
        {
            "id": "call-1",
            "type": "function",
            "function": {"name": "lookup", "arguments": '{"id":"x"}'},
        }
    ]
    with FixtureServer(lambda _: response_for(kind, text="", calls=calls)) as server:
        output = adapter(kind, server.url).generate(case, "prompt", "model")
    assert [(call.name, call.arguments) for call in output.tool_calls] == [("lookup", {"id": "x"})]


def test_openai_cached_tokens_are_reported_as_total_input(case):
    with FixtureServer(lambda _: response_for("openai_compatible")) as server:
        output = adapter("openai_compatible", server.url).generate(case, "prompt", "model")
    assert output.input_tokens == 12


@pytest.mark.parametrize("kind", ["openai_compatible", "ollama"])
def test_invalid_tool_argument_json_is_rejected(kind, case):
    calls = [{"function": {"name": "lookup", "arguments": "{broken"}}]
    with FixtureServer(lambda _: response_for(kind, text="", calls=calls)) as server:
        with pytest.raises(InvalidResponse):
            adapter(kind, server.url).generate(case, "prompt", "model")


def test_openai_request_contains_prompt_case_and_generation_options(case):
    with FixtureServer(lambda _: response_for("openai_compatible")) as server:
        adapter("openai_compatible", server.url).generate(
            case,
            "system guidance",
            "fixture-model",
            {"temperature": 0.3, "max_tokens": 44, "seed": 7, "tools": [{"type": "function"}]},
        )
        received = json.loads(server.last_body)
    assert received["model"] == "fixture-model"
    assert received["messages"][0] == {"role": "system", "content": "system guidance"}
    assert "synthetic question" in received["messages"][1]["content"]
    assert received["temperature"] == 0.3 and received["max_tokens"] == 44
    assert received["seed"] == 7 and received["tools"] == [{"type": "function"}]


def test_openai_api_key_only_in_authorization_and_never_in_error_or_logs(case, caplog):
    key = "fixture-secret-key-never-log"
    seen = {}

    def responder(handler):
        seen["authorization"] = handler.headers.get("Authorization")
        return 400, {}, key.encode(), "text/plain"

    caplog.set_level(logging.DEBUG)
    with FixtureServer(responder) as server:
        with pytest.raises(ProviderRejected) as caught:
            adapter("openai_compatible", server.url, api_key=key).generate(
                case, "private prompt", "model"
            )
    assert seen["authorization"] == f"Bearer {key}"
    assert key not in str(caught.value) and key not in caplog.text
    assert "private prompt" not in str(caught.value) and "private prompt" not in caplog.text
