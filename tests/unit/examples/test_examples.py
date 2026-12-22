import importlib
import importlib.util
import json

import httpx
import pytest

from tracepilot import TracePilot
from tracepilot.integrations import instrument_model_call, instrument_retrieval, instrument_tool


def capture_client(payloads):
    def handler(request):
        if request.url.path == "/v1/traces":
            payloads.append(json.loads(request.content))
        return httpx.Response(404 if request.url.path.endswith("/batch") else 201)

    return TracePilot("http://local", "test-key", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "module_name,secret,normal_names,failure_names,error_type",
    [
        (
            "support_agent",
            "Synthetic customer Casey asks about order TP-2048",
            {
                "support.request": "internal",
                "orders.lookup": "tool",
                "policy.search": "retrieval",
                "reply.generate": "llm",
            },
            {"support.request": "error", "orders.lookup": "error"},
            "TimeoutError",
        ),
        (
            "knowledge_assistant",
            "Synthetic shipping policy says delivery takes three days.",
            {"knowledge.request": "internal", "kb.search": "retrieval", "answer.generate": "llm"},
            {"knowledge.request": "error", "kb.search": "error"},
            "IndexUnavailableError",
        ),
        (
            "invoice_extractor",
            "Synthetic invoice INV-9001 from Example Parts dated 2026-01-03 total USD 42.50",
            {"invoice.request": "internal", "invoice.extract": "llm"},
            {"invoice.request": "error", "invoice.extract": "error"},
            "ExtractionValidationError",
        ),
    ],
)
def test_normal_and_failure_export_expected_safe_traces(
    module_name, secret, normal_names, failure_names, error_type
):
    spec = importlib.util.spec_from_file_location(module_name, f"examples/{module_name}.py")
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    payloads = []
    client = capture_client(payloads)
    result, expected = example.run(client, "normal")
    assert expected and result is not None
    assert client.flush(2)
    client.shutdown()
    normal = payloads.pop()
    actual = {span["name"]: span["kind"] for span in normal["spans"]}
    assert actual == normal_names
    assert all(span["status"] == "ok" for span in normal["spans"])
    assert secret not in json.dumps(normal)

    payloads.clear()
    client = capture_client(payloads)
    result, expected = example.run(client, "failure")
    assert expected
    assert client.flush(2)
    client.shutdown()
    failed = payloads.pop()
    spans = {span["name"]: span for span in failed["spans"]}
    assert {name: spans[name]["status"] for name in failure_names} == failure_names
    assert (
        spans[
            "support.request"
            if module_name == "support_agent"
            else "knowledge.request"
            if module_name == "knowledge_assistant"
            else "invoice.request"
        ]["error_type"]
        == error_type
    )
    assert error_type in [span.get("error_type") for span in spans.values()]
    assert secret not in json.dumps(failed)


@pytest.mark.parametrize(
    "shape,expected",
    [
        ({"usage": {"prompt_tokens": 3, "completion_tokens": 2}}, (3, 2)),
        ({"usage": {"input_tokens": 8, "output_tokens": 5}}, (8, 5)),
    ],
)
def test_model_helper_reads_both_usage_shapes(shape, expected):
    payloads = []
    client = capture_client(payloads)

    @client.trace("root")
    def invoke():
        @instrument_model_call(client, provider="mock", model="fixture")
        def model_call():
            return {**shape, "secret": "never telemetry"}

        model_call()

    invoke()
    assert client.flush(2)
    client.shutdown()
    item = next(span for span in payloads[0]["spans"] if span["kind"] == "llm")
    assert (item["input_tokens"], item["output_tokens"]) == expected
    assert "never telemetry" not in json.dumps(payloads)


@pytest.mark.parametrize(
    "helper,kind", [(instrument_tool, "tool"), (instrument_retrieval, "retrieval")]
)
def test_operation_helpers_propagate_original_exception(helper, kind):
    payloads = []
    client = capture_client(payloads)
    error = RuntimeError("sensitive synthetic message")

    @client.trace("root")
    def invoke():
        @helper(client, "operation")
        def operation():
            raise error

        operation()

    with pytest.raises(RuntimeError) as caught:
        invoke()
    assert caught.value is error
    assert client.flush(2)
    client.shutdown()
    child = next(span for span in payloads[0]["spans"] if span["name"] == "operation")
    assert (
        child["kind"] == kind
        and child["status"] == "error"
        and child["error_type"] == "RuntimeError"
    )
    assert "sensitive synthetic message" not in json.dumps(payloads)


def test_model_helper_propagates_original_exception():
    payloads = []
    client = capture_client(payloads)
    error = LookupError("private output")

    @client.trace("root")
    def invoke():
        @instrument_model_call(client, provider="mock", model="fixture")
        def model_call():
            raise error

        model_call()

    with pytest.raises(LookupError) as caught:
        invoke()
    assert caught.value is error
    assert client.flush(2)
    client.shutdown()
    assert {span["name"]: span["error_type"] for span in payloads[0]["spans"]}[
        "model.call"
    ] == "LookupError"
    assert "private output" not in json.dumps(payloads)
