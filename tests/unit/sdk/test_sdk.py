import asyncio
import json
import threading
import time

import httpx
import pytest

from tracepilot import TracePilot


def _legacy_response(request):
    return httpx.Response(404 if request.url.path.endswith("/batch") else 201)


def _capture_single(payloads, request, status=201):
    if request.url.path == "/v1/traces":
        payloads.append(json.loads(request.content))
    return httpx.Response(404 if request.url.path.endswith("/batch") else status)


def test_payload_shape_and_sync_return_value():
    payloads = []
    client = TracePilot(
        "http://local",
        "secret",
        transport=httpx.MockTransport(lambda request: _capture_single(payloads, request)),
    )

    @client.trace("root")
    def work(value):
        with client.span("child", kind="tool"):
            return value

    assert work("private") == "private"
    assert client.flush()
    payload = payloads[0]
    assert set(payload) == {"trace_id", "environment", "spans"}
    assert len(payload["trace_id"]) == 32 and payload["trace_id"] != "0" * 32
    root = next(span for span in payload["spans"] if span["parent_span_id"] is None)
    child = next(span for span in payload["spans"] if span["parent_span_id"] is not None)
    assert root["span_id"] == child["parent_span_id"]
    assert root["started_at"].endswith("Z") and root["ended_at"].endswith("Z")
    assert root["ended_at"] >= root["started_at"]
    assert set(root) == {
        "span_id",
        "parent_span_id",
        "name",
        "kind",
        "started_at",
        "ended_at",
        "status",
    }
    client.shutdown()


@pytest.mark.asyncio
async def test_async_concurrency_and_context_reset():
    payloads = []
    client = TracePilot(
        "http://local",
        "k",
        transport=httpx.MockTransport(lambda request: _capture_single(payloads, request, 200)),
    )

    @client.trace("root")
    async def work():
        await asyncio.sleep(0)
        with client.span("child"):
            await asyncio.sleep(0)

    await asyncio.gather(*(work() for _ in range(50)))
    assert client.current_trace_id() is None
    assert client.flush()
    assert len(payloads) == 50
    assert len({p["trace_id"] for p in payloads}) == 50
    assert all(len(p["spans"]) == 2 for p in payloads)
    client.shutdown()


def test_exception_identity_and_metadata_only():
    payloads = []
    logs = []
    marker = "secret-marker-391"
    client = TracePilot(
        "http://local",
        "k",
        transport=httpx.MockTransport(
            lambda request: payloads.append(request.content.decode()) or httpx.Response(201)
        ),
    )
    exc = RuntimeError(marker)

    @client.trace("safe.root")
    def fail(arg):
        with client.span("safe.child"):
            raise exc

    with pytest.raises(RuntimeError) as caught:
        fail(marker)
    assert caught.value is exc
    assert client.flush()
    assert marker not in payloads[0]
    assert marker not in repr(client.stats())
    assert logs == []
    client.shutdown()


def test_threads_are_isolated():
    payloads = []
    client = TracePilot(
        "http://local",
        "k",
        transport=httpx.MockTransport(lambda request: _capture_single(payloads, request)),
    )

    @client.trace("root")
    def run():
        with client.span("child"):
            return client.current_trace_id()

    ids = []
    threads = [threading.Thread(target=lambda: ids.append(run())) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert client.current_trace_id() is None
    assert len(set(ids)) == 20
    assert client.flush()
    assert len(payloads) == 20
    client.shutdown()


def test_invalid_decorator_name_and_runtime_sanitizing():
    client = TracePilot("http://local", "k", enabled=False)
    with pytest.raises(ValueError):
        client.trace("bad name")
    with client.span("bad name"):
        pass
    assert client.stats()["invalid_names"] == 1
    client.shutdown()


def test_stopped_api_and_timeout_are_diagnostics_only():
    stopped = TracePilot("http://127.0.0.1:1", "k", timeout=0.1, max_queue=2)

    @stopped.trace("root")
    def result():
        return "still returned"

    assert result() == "still returned"
    assert stopped.flush(2)
    assert stopped.stats()["dropped_export_error"] == 1
    assert stopped.stats()["last_error"] in {"connect_error", "timeout"}
    stopped.shutdown()

    timed_out = TracePilot(
        "http://local",
        "k",
        transport=httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ReadTimeout("private diagnostic"))
        ),
    )
    with timed_out.span("root"):
        pass
    assert timed_out.flush()
    assert timed_out.stats()["last_error"] == "timeout"
    assert "private diagnostic" not in repr(timed_out.stats())
    timed_out.shutdown()


def test_full_queue_does_not_change_result_and_flush_is_bounded():
    entered = threading.Event()
    release = threading.Event()

    def handler(_request):
        entered.set()
        release.wait(2)
        return httpx.Response(201)

    client = TracePilot(
        "http://local",
        "k",
        max_queue=1,
        batch_max_delay=0.02,
        transport=httpx.MockTransport(handler),
    )

    @client.trace("root")
    def result(value):
        return value

    assert result(1) == 1
    assert entered.wait(1)
    assert result(2) == 2
    assert result(3) == 3
    assert client.stats()["dropped_queue_full"] == 1
    started = time.monotonic()
    assert not client.flush(0.03)
    assert time.monotonic() - started < 0.5
    release.set()
    assert client.flush(1)
    client.shutdown()


def test_root_with_many_children_caps_at_100_and_counts_drops():
    payloads = []
    client = TracePilot(
        "http://local",
        "k",
        transport=httpx.MockTransport(lambda request: _capture_single(payloads, request)),
    )

    @client.trace("root")
    def many():
        for _ in range(150):
            with client.span("child"):
                pass

    many()
    assert client.flush()
    assert len(payloads[0]["spans"]) == 100
    assert sum(span["parent_span_id"] is None for span in payloads[0]["spans"]) == 1
    assert client.stats()["dropped_spans"] == 51
    client.shutdown()
