import httpx
import pytest

from tracepilot import TracePilot
from tracepilot.prompts import MissingPromptVariables, PromptNotFound


def payload(version=2, text="Hi {{name}}"):
    return {
        "prompt_id": "p",
        "name": "support",
        "version": version,
        "version_id": f"v{version}",
        "label": "production",
        "text": text,
        "variables": ["name"],
        "ref": f"support@{version}",
    }


def client(handler, **kwargs):
    return TracePilot(
        "http://local",
        "secret-key",
        enabled=False,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_prompt_render_and_missing_variables_literal_braces():
    tp = client(lambda request: httpx.Response(200, json=payload()))
    prompt = tp.prompts.get("support")
    assert prompt.render(name="{literal}", ignored="ok") == "Hi {literal}"
    with pytest.raises(MissingPromptVariables) as exc:
        prompt.render()
    assert exc.value.names == ("name",)
    tp.shutdown()


def test_prompt_property_is_lazy_singleton_and_cache_hit_within_ttl():
    calls = []
    tp = client(lambda request: (calls.append(request), httpx.Response(200, json=payload()))[1])
    prompts = tp.prompts
    assert tp.prompts is prompts
    assert prompts.get("support") == prompts.get("support")
    assert len(calls) == 1
    tp.shutdown()


def test_prompt_expiry_refetches():
    now = [0.0]
    calls = []
    tp = client(lambda request: (calls.append(1), httpx.Response(200, json=payload(len(calls))))[1])
    tp.prompts.clock = lambda: now[0]
    tp.prompts.ttl = 5
    assert tp.prompts.get("support").version == 1
    now[0] = 6
    assert tp.prompts.get("support").version == 2
    assert len(calls) == 2
    tp.shutdown()


def test_prompt_stale_fallback_on_server_error():
    calls = [0]

    def handler(request):
        calls[0] += 1
        return httpx.Response(200, json=payload()) if calls[0] == 1 else httpx.Response(503)

    tp = client(handler)
    now = [0.0]
    tp.prompts.clock = lambda: now[0]
    tp.prompts.ttl = 1
    first = tp.prompts.get("support")
    now[0] = 2
    stale = tp.prompts.get("support")
    assert stale.ref == first.ref and stale.stale is True
    tp.shutdown()


def test_prompt_not_found_never_uses_stale_cache():
    calls = [0]

    def handler(request):
        calls[0] += 1
        return httpx.Response(200, json=payload()) if calls[0] == 1 else httpx.Response(404)

    tp = client(handler)
    now = [0.0]
    tp.prompts.clock = lambda: now[0]
    tp.prompts.ttl = 0
    tp.prompts.get("support")
    now[0] = 1
    with pytest.raises(PromptNotFound):
        tp.prompts.get("support")
    tp.shutdown()


def test_prompt_lru_is_bounded():
    tp = client(lambda request: httpx.Response(200, json=payload()))
    tp.prompts.max_entries = 2
    tp.prompts.get("one")
    tp.prompts.get("two")
    tp.prompts.get("three")
    assert len(tp.prompts._cache) == 2
    assert ("one", "production", None) not in tp.prompts._cache
    tp.shutdown()


def test_prompt_lookup_uses_exact_version_query_and_bearer_header():
    def handler(request):
        assert request.url.params["version"] == "3"
        assert "label" not in request.url.params
        assert request.headers["authorization"] == "Bearer secret-key"
        return httpx.Response(200, json=payload(3))

    tp = client(handler)
    assert tp.prompts.get("support", version=3).ref == "support@3"
    tp.shutdown()
