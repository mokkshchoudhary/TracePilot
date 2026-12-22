import logging
import uuid

import httpx
import pytest
from sqlalchemy import select

from tracepilot import TracePilot
from tracepilot_api.models import Trace


def test_sdk_privacy_and_error_round_trip(live_server, caplog):
    url, key, factory = live_server
    marker = "tp-secret-" + uuid.uuid4().hex
    bodies = []
    responses = []

    class RecordingTransport(httpx.BaseTransport):
        def __init__(self):
            self.inner = httpx.HTTPTransport()

        def handle_request(self, request):
            bodies.append(request.content.decode())
            response = self.inner.handle_request(request)
            responses.append(response.read().decode())
            return response

        def close(self):
            self.inner.close()

    caplog.set_level(logging.DEBUG)
    sdk = TracePilot(url, key, transport=RecordingTransport())

    @sdk.trace("privacy.failure")
    def fail(value):
        raise ValueError(value)

    with pytest.raises(ValueError, match=marker):
        fail(marker)
    assert sdk.flush(5)
    with factory() as db:
        stored = db.scalar(select(Trace).where(Trace.name == "privacy.failure"))
        assert stored is not None and stored.status == "error"
        trace_id = stored.trace_id
    h = {"Authorization": f"Bearer {key}"}
    with httpx.Client() as client:
        list_response = client.get(url + "/v1/traces", headers=h)
        detail_response = client.get(url + f"/v1/traces/{trace_id}", headers=h)
    assert list_response.status_code == detail_response.status_code == 200
    assert all(marker not in text for text in bodies + responses)
    assert marker not in list_response.text and marker not in detail_response.text
    assert marker not in caplog.text
    assert detail_response.json()["status"] == "error"
    assert detail_response.json()["spans"][0]["error_type"] == "ValueError"
    sdk.shutdown()


def test_application_result_same_when_api_up_or_down(live_server):
    url, key, _ = live_server
    alive = TracePilot(url, key)
    down = TracePilot("http://127.0.0.1:1", key, timeout=0.2)

    @alive.trace("returns.same")
    def app(value):
        return {"answer": value}

    @down.trace("returns.same")
    def app_down(value):
        return {"answer": value}

    expected = {"answer": "unchanged"}
    assert app("unchanged") == app_down("unchanged") == expected
    assert alive.flush(5) and down.flush(5)
    alive.shutdown()
    down.shutdown()


def test_sdk_analytics_fields_round_trip(live_server):
    url, key, _ = live_server
    sdk = TracePilot(url, key, service="support-api")

    @sdk.trace("support.request")
    def answer():
        with sdk.span("reply.generate", kind="llm") as span:
            span.set_usage(
                model="mock-support-v2",
                input_tokens=100,
                output_tokens=10,
                provider="mock",
                cached_input_tokens=40,
            )
            span.set_prompt_version("support-v2")

    answer()
    assert sdk.flush(5)
    with httpx.Client() as client:
        result = client.get(
            url + "/v1/traces",
            headers={"Authorization": f"Bearer {key}"},
            params={"service": "support-api", "provider": "mock", "prompt_version": "support-v2"},
        )
        detail = client.get(
            url + "/v1/traces/" + result.json()["items"][0]["trace_id"],
            headers={"Authorization": f"Bearer {key}"},
        )
    llm = next(span for span in detail.json()["spans"] if span["kind"] == "llm")
    assert detail.json()["service"] == "support-api"
    assert llm["provider"] == "mock"
    assert llm["prompt_version"] == "support-v2"
    assert llm["cached_input_tokens"] == 40
    sdk.shutdown()
