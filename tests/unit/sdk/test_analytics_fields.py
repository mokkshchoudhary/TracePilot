from tracepilot import TracePilot


def test_new_fields_are_collected_and_bad_values_are_nonfatal():
    captured = []
    client = TracePilot("http://example.test", "key", service="support-api", enabled=False)
    client._complete_root = lambda state: captured.append(state)  # type: ignore[method-assign]
    with client.span("request"):
        with client.span("generate", kind="llm") as span:
            span.set_usage(
                model="mock-v2",
                input_tokens=100,
                output_tokens=12,
                provider="Mock",
                cached_input_tokens=25,
            )
            span.set_prompt_version("support-v2")
            span.set_usage(input_tokens=-1, cached_input_tokens=101)
    trace = captured[0]
    assert trace.service == "support-api"
    item = next(value for value in trace.spans if value["kind"] == "llm")
    assert item["provider"] == "mock"
    assert item["prompt_version"] == "support-v2"
    assert "cached_input_tokens" not in item
    assert "input_tokens" not in item
    assert client.stats()["invalid_fields"] == 2
    client.shutdown()


def test_service_is_read_from_environment(monkeypatch):
    monkeypatch.setenv("TRACEPILOT_API_KEY", "example-key")
    monkeypatch.setenv("TRACEPILOT_SERVICE", "kb-assistant")
    client = TracePilot.from_env()
    assert client.service == "kb-assistant"
    client.shutdown()
