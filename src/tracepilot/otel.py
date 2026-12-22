"""OpenTelemetry export with a strict metadata allowlist.

Mapping to TracePilot's custom trace fields:

===============================  ================================
OpenTelemetry attribute          TracePilot metadata
===============================  ================================
gen_ai.request.model             model (request model fallback)
gen_ai.response.model            model (response model preferred)
gen_ai.usage.input_tokens         input_tokens
gen_ai.usage.output_tokens        output_tokens
tracepilot.kind                   kind (internal/tool/retrieval/llm)
tracepilot.session_id             session_id
tracepilot.prompt_version         prompt_version
tracepilot.error_type             error_type
deployment.environment            environment
service.name                      resource service name
===============================  ================================

``gen_ai.system`` and ``gen_ai.provider.name`` are retained as provider
identifiers. Span names, parentage, timing, and status come from OTel itself.
Events (including exception messages and stack traces) are removed entirely.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

DEFAULT_ALLOWED = frozenset(
    {
        "gen_ai.request.model",
        "gen_ai.response.model",
        "gen_ai.system",
        "gen_ai.provider.name",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
        "tracepilot.kind",
        "tracepilot.session_id",
        "tracepilot.prompt_version",
        "tracepilot.error_type",
        "deployment.environment",
        "service.name",
    }
)


class _SanitizedSpan:
    """ReadableSpan proxy that exposes only approved attributes and no events."""

    def __init__(self, span: Any, allowed: frozenset[str]):
        from opentelemetry.trace import Status

        self._span = span
        self.attributes = {
            key: value for key, value in (span.attributes or {}).items() if key in allowed
        }
        self.events = ()
        self.links = ()
        self.status = Status(span.status.status_code)
        resource = span.resource
        self.resource = type(resource)(
            attributes={key: value for key, value in resource.attributes.items() if key in allowed},
            schema_url=resource.schema_url,
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._span, name)


class AllowlistSpanProcessor:
    """Sanitize completed spans before forwarding them to another processor."""

    def __init__(self, downstream: Any, allowed_attributes: Iterable[str] = DEFAULT_ALLOWED):
        try:
            from opentelemetry.sdk.trace import SpanProcessor
        except ImportError as exc:  # pragma: no cover - depends on optional extra
            raise RuntimeError("Install tracepilot[otel] to use OpenTelemetry integration") from exc
        if not isinstance(downstream, SpanProcessor):
            raise TypeError("downstream must be an OpenTelemetry SpanProcessor")
        self._downstream = downstream
        self._allowed = frozenset(allowed_attributes)

    def on_start(self, span: Any, parent_context: Any = None) -> None:
        self._downstream.on_start(span, parent_context)

    def on_end(self, span: Any) -> None:
        sanitized = _SanitizedSpan(span, self._allowed)
        # OTel's runtime contract is structural, but its stub requires the concrete
        # SDK ReadableSpan class even though this proxy forwards every other field.
        self._downstream.on_end(sanitized)  # type: ignore[arg-type]  # sanitized proxy implements ReadableSpan's attributes

    def shutdown(self) -> None:
        self._downstream.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._downstream.force_flush(timeout_millis)


def configure_opentelemetry(
    tracer_provider: Any,
    *,
    api_url: str,
    api_key: str,
    allowed_attributes: Iterable[str] = DEFAULT_ALLOWED,
    max_queue_size: int = 2048,
    max_export_batch_size: int = 512,
    schedule_delay_millis: int = 1000,
    export_timeout_millis: int = 30000,
) -> AllowlistSpanProcessor:
    """Add allowlist sanitization and OTLP/HTTP batch export to a provider."""
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError("Install tracepilot[otel] to use OpenTelemetry integration") from exc

    exporter = OTLPSpanExporter(
        endpoint=f"{api_url.rstrip('/')}/v1/otlp/v1/traces",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=export_timeout_millis / 1000,
    )
    batch = BatchSpanProcessor(
        exporter,
        max_queue_size=max_queue_size,
        max_export_batch_size=max_export_batch_size,
        schedule_delay_millis=schedule_delay_millis,
        export_timeout_millis=export_timeout_millis,
    )
    processor = AllowlistSpanProcessor(batch, allowed_attributes)
    tracer_provider.add_span_processor(processor)
    return processor
