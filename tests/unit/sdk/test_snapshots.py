import httpx

from tracepilot import TracePilot
from tracepilot.snapshots import SnapshotClient


def _client(handler, max_bytes=16384):
    transport = httpx.MockTransport(handler)
    tracepilot = TracePilot("http://tracepilot.test", "tp_test", transport=transport, timeout=0.2)
    return tracepilot, SnapshotClient(tracepilot, max_bytes=max_bytes)


def test_snapshot_preview_posts_with_auth_and_returns_json():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(
            200, json={"content": {"email": "[EMAIL_REDACTED]"}, "redactions": ["email"]}
        )

    client, snapshots = _client(handler)
    result = snapshots.preview("a" * 32, {"email": "sample@example.test"})
    assert result.ok
    assert result.data["redactions"] == ["email"]
    assert seen == {"path": "/v1/trace-snapshots/preview", "auth": "Bearer tp_test"}
    client.shutdown()


def test_snapshot_capture_is_explicit_and_posts_opt_in():
    captured = []

    def handler(request):
        captured.append(request.read())
        return httpx.Response(201, json={"id": "snapshot"})

    client, snapshots = _client(handler)
    declined = snapshots.capture("a" * 32, {"input": {"x": 1}}, confirm=False)
    assert not declined.ok and declined.error == "opt_in_required"
    result = snapshots.capture("a" * 32, {"input": {"x": 1}})
    assert result.ok
    assert b'"opt_in":true' in captured[0]
    client.shutdown()


def test_snapshot_client_returns_http_and_transport_errors_without_raising():
    client, snapshots = _client(
        lambda _: httpx.Response(503, json={"error": {"code": "snapshot_storage_disabled"}})
    )
    response = snapshots.capture("a" * 32, {})
    assert (
        not response.ok
        and response.error == "snapshot_storage_disabled"
        and response.status_code == 503
    )
    client.shutdown()

    client, snapshots = _client(lambda _: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    response = snapshots.preview("a" * 32, {})
    assert not response.ok and response.error == "ConnectError"
    client.shutdown()


def test_snapshot_client_enforces_size_and_optional_raise_errors():
    client, snapshots = _client(lambda _: httpx.Response(200, json={}), max_bytes=8)
    result = snapshots.capture("a" * 32, {"value": "too large"})
    assert not result.ok and result.error == "ValueError"
    try:
        snapshots.capture("a" * 32, {"value": "too large"}, raise_errors=True)
    except ValueError as exc:
        assert "size limit" in str(exc)
    else:
        raise AssertionError("raise_errors=True must propagate")
    client.shutdown()
