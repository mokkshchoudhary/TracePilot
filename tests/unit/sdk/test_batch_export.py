"""Offline contract tests for the SDK exporter."""

import json
import sys
import threading
import time

import httpx
import pytest

from tracepilot import TracePilot


def _root(client):
    with client.span("root"):
        pass


def _batch_response(request, statuses=None):
    traces = json.loads(request.content)["traces"]
    statuses = (statuses or ["created"] * len(traces))[: len(traces)]
    return httpx.Response(
        200,
        json={
            "results": [
                {
                    "trace_id": trace["trace_id"],
                    "status": status,
                    "error_code": "bad_case" if status in ("invalid", "conflict") else None,
                }
                for trace, status in zip(traces, statuses, strict=True)
            ]
        },
    )


def test_batch_by_count_and_partial_results_update_counters():
    requests = []

    def handler(request):
        requests.append(request)
        return _batch_response(request, ["created", "duplicate", "conflict", "invalid"])

    client = TracePilot(
        "http://local",
        "k",
        batch_max_traces=4,
        batch_max_delay=0.4,
        transport=httpx.MockTransport(handler),
    )
    for _ in range(4):
        _root(client)
    time.sleep(0.03)
    assert client.flush(2)
    assert len(requests) == 1 and requests[0].url.path == "/v1/traces/batch"
    stats = client.stats()
    assert stats["sent"] == 2
    assert stats["batches_sent"] == 1
    assert stats["dropped_rejected"] == 2
    assert stats["last_error"] == "bad_case"
    client.shutdown()


def test_batch_by_bytes_and_oversize_trace_uses_single_endpoint():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("batch"):
            return _batch_response(request)
        return httpx.Response(201)

    client = TracePilot(
        "http://local", "k", batch_max_bytes=1, transport=httpx.MockTransport(handler)
    )
    _root(client)
    assert client.flush()
    assert paths == ["/v1/traces"]
    assert client.stats()["sent"] == 1
    client.shutdown()


def test_byte_limit_starts_a_second_batch_for_pending_trace():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return _batch_response(request)

    client = TracePilot(
        "http://local",
        "k",
        batch_max_bytes=500,
        batch_max_delay=0.2,
        transport=httpx.MockTransport(handler),
    )
    _root(client)
    _root(client)
    time.sleep(0.02)
    assert client.flush()
    assert paths == ["/v1/traces/batch", "/v1/traces/batch"]
    client.shutdown()


def test_delay_sends_without_explicit_flush():
    sent = threading.Event()

    class AdvancingClock:
        value = 0.0

        def __call__(self):
            self.value += 0.02
            return self.value

    client = TracePilot(
        "http://local",
        "k",
        batch_max_delay=0.03,
        _clock=AdvancingClock(),
        transport=httpx.MockTransport(lambda request: sent.set() or _batch_response(request)),
    )
    _root(client)
    assert sent.wait(1)
    assert client.flush()
    client.shutdown()


def test_413_splits_once_and_404_fallback_is_remembered():
    calls = []

    def too_large_then_ok(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(413)
        return _batch_response(request)

    client = TracePilot(
        "http://local", "k", batch_max_traces=3, transport=httpx.MockTransport(too_large_then_ok)
    )
    for _ in range(3):
        _root(client)
    time.sleep(0.03)
    assert client.flush()
    assert calls == ["/v1/traces/batch", "/v1/traces/batch", "/v1/traces/batch"]
    client.shutdown()

    calls.clear()

    def legacy(request):
        calls.append(request.url.path)
        return httpx.Response(404 if request.url.path.endswith("batch") else 201)

    client = TracePilot(
        "http://local", "k", batch_max_delay=0.2, transport=httpx.MockTransport(legacy)
    )
    _root(client)
    _root(client)
    time.sleep(0.02)
    assert client.flush()
    assert calls[0] == "/v1/traces/batch" and calls.count("/v1/traces") == 2
    _root(client)
    assert client.flush()
    assert calls[-1] == "/v1/traces"
    client.shutdown()


def test_auth_drops_without_retry():
    calls = []
    client = TracePilot(
        "http://local",
        "k",
        _sleep=lambda _: pytest.fail("unexpected retry"),
        transport=httpx.MockTransport(lambda req: calls.append(req) or httpx.Response(401)),
    )
    _root(client)
    assert client.flush()
    assert len(calls) == 1
    assert client.stats()["dropped_auth"] == 1
    assert client.stats()["retries"] == 0
    client.shutdown()


def test_transient_retry_uses_bounded_full_jitter_and_succeeds():
    calls, delays = [], []

    def handler(request):
        calls.append(request)
        return httpx.Response(503) if len(calls) == 1 else _batch_response(request)

    client = TracePilot(
        "http://local",
        "k",
        retry_base_delay=0.2,
        retry_max_delay=1,
        _random=lambda: 0.5,
        _sleep=delays.append,
        transport=httpx.MockTransport(handler),
    )
    _root(client)
    assert client.flush()
    assert len(calls) == 2 and delays == [0.1]
    assert client.stats()["retries"] == 1 and client.stats()["sent"] == 1
    client.shutdown()


def test_retry_after_is_honoured_and_capped():
    delays, calls = [], []

    def handler(request):
        calls.append(request)
        return (
            httpx.Response(429, headers={"Retry-After": "90"})
            if len(calls) < 2
            else _batch_response(request)
        )

    client = TracePilot(
        "http://local",
        "k",
        retry_max_delay=2,
        _random=lambda: 0,
        _sleep=delays.append,
        transport=httpx.MockTransport(handler),
    )
    _root(client)
    assert client.flush()
    assert delays == [2]
    client.shutdown()


def test_retries_exhausted_are_dropped():
    client = TracePilot(
        "http://local",
        "k",
        retry_max_attempts=2,
        _sleep=lambda _: None,
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )
    _root(client)
    assert client.flush()
    assert client.stats()["dropped_export_error"] == 1
    assert client.stats()["last_error"] == "http_503"
    client.shutdown()


def test_sampling_zero_one_and_stable_half_rate():
    def run(rate, count=1000):
        payloads = []
        client = TracePilot(
            "http://local",
            "k",
            sample_rate=rate,
            enabled=True,
            transport=httpx.MockTransport(lambda req: payloads.append(req) or _batch_response(req)),
        )
        for _ in range(count):
            _root(client)
        client.flush(3)
        stats = client.stats()
        client.shutdown()
        return payloads, stats

    payloads, stats = run(0, 10)
    assert not payloads and stats["sampled_out"] == 10 and stats["enqueued"] == 0
    payloads, _ = run(1, 10)
    assert sum(len(json.loads(req.content)["traces"]) for req in payloads) == 10
    payloads, _ = run(0.5)
    selected = sum(len(json.loads(req.content)["traces"]) for req in payloads)
    assert 400 <= selected <= 600


def test_error_roots_are_kept_at_zero_sample_rate():
    payloads = []
    client = TracePilot(
        "http://local",
        "k",
        sample_rate=0,
        always_sample_errors=True,
        transport=httpx.MockTransport(lambda req: payloads.append(req) or _batch_response(req)),
    )
    with pytest.raises(ValueError):
        with client.span("root"):
            raise ValueError("private")
    assert client.flush()
    assert len(payloads) == 1 and client.stats()["sampled_out"] == 0
    client.shutdown()


def test_flush_immediately_sends_partial_and_is_bounded():
    started, release = threading.Event(), threading.Event()

    def handler(request):
        started.set()
        release.wait(1)
        return _batch_response(request)

    client = TracePilot(
        "http://local", "k", batch_max_delay=5, transport=httpx.MockTransport(handler)
    )
    _root(client)
    assert not client.flush(0.02)
    assert started.wait(0.5)
    release.set()
    assert client.flush(1)
    client.shutdown()


def test_application_result_unchanged_when_batch_api_is_down():
    client = TracePilot(
        "http://local",
        "k",
        retry_max_attempts=1,
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )

    @client.trace("root")
    def result():
        return {"ok": True}

    assert result() == {"ok": True}
    assert client.flush()
    assert client.stats()["dropped_export_error"] == 1
    client.shutdown()


def test_from_env_batch_delay_and_sample_rate(monkeypatch):
    monkeypatch.setenv("TRACEPILOT_API_KEY", "k")
    monkeypatch.setenv("TRACEPILOT_SAMPLE_RATE", "0.25")
    monkeypatch.setenv("TRACEPILOT_BATCH_MAX_DELAY", "0.07")
    client = TracePilot.from_env()
    assert client.sample_rate == 0.25 and client.batch_max_delay == 0.07
    client.shutdown()


def test_import_tracepilot_does_not_import_opentelemetry():
    code = (
        "import sys, tracepilot; assert not any("
        "m == 'opentelemetry' or m.startswith('opentelemetry.') for m in sys.modules)"
    )
    import subprocess

    subprocess.run([sys.executable, "-c", code], check=True)
