import pytest

otel = pytest.importorskip("tracepilot.otel")


def test_allowlist_strips_sensitive_attributes_and_exception_events():
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import Status, StatusCode

    exporter = InMemorySpanExporter()
    provider = TracerProvider(
        resource=Resource.create({"service.name": "synthetic-service", "user.email": "private"})
    )
    provider.add_span_processor(otel.AllowlistSpanProcessor(SimpleSpanProcessor(exporter)))
    tracer = provider.get_tracer("tracepilot-test")
    with tracer.start_as_current_span("operation") as span:
        span.set_attribute("gen_ai.request.model", "mock-v1")
        span.set_attribute("http.request.header.authorization", "Bearer super-secret-marker")
        span.set_attribute("user.email", "person@example.invalid")
        span.set_attribute("private.marker", "secret-marker-unique")
        span.set_status(Status(StatusCode.ERROR, "super-secret-marker"))
        span.record_exception(RuntimeError("super-secret-marker"))
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    result = spans[0]
    assert dict(result.attributes) == {"gen_ai.request.model": "mock-v1"}
    assert result.events == ()
    assert result.status.status_code is StatusCode.ERROR
    assert result.status.description is None
    assert "super-secret-marker" not in repr(result)
    provider.shutdown()


def test_allowlist_processor_accepts_fake_span_exporter():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

    class FakeExporter(SpanExporter):
        def __init__(self):
            self.seen = []

        def export(self, spans):
            self.seen.extend(spans)
            return SpanExportResult.SUCCESS

        def shutdown(self):
            return None

    exporter = FakeExporter()
    provider = TracerProvider()
    provider.add_span_processor(otel.AllowlistSpanProcessor(SimpleSpanProcessor(exporter)))
    with provider.get_tracer("fake").start_as_current_span("root") as span:
        span.set_attribute("tracepilot.kind", "tool")
        span.set_attribute("unique.secret", "secret-marker-unique")
    assert len(exporter.seen) == 1
    assert dict(exporter.seen[0].attributes) == {"tracepilot.kind": "tool"}
    assert "secret-marker-unique" not in repr(exporter.seen[0])
    provider.shutdown()
