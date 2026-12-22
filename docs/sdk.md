# Python SDK

## Install

Build the local SDK wheel with `uv run python scripts/build_wheels.py`; install `dist/tracepilot_sdk-0.1.0-py3-none-any.whl` into an application environment with `uv pip install <wheel>`. For editable development in this repository use `uv sync` and import from `src/tracepilot`. The standalone distribution is named `tracepilot-sdk`; its import package is `tracepilot` and it does not install the API server. Install the `otel` extra dependencies to enable the optional OpenTelemetry adapter.

## Quickstart

```python
from tracepilot import TracePilot

client = TracePilot.from_env()


@client.trace("support.request")
async def answer():
    with client.span("orders.lookup", kind="tool"):
        order = await lookup_order()
    with client.span("reply.generate", kind="llm") as span:
        reply = await generate_reply(order)
        span.set_usage(model="mock-support-v1", input_tokens=120, output_tokens=28)
    return reply
```

The decorator supports synchronous and asynchronous functions. Nested `client.span()` contexts attach to the active root. A span can also be used directly in a sync or async function. Exceptions are recorded as status and a safe exception type, then re-raised unchanged.

## Context, naming and privacy

The active trace is held in `contextvars`, with tokens reset when each context exits. Async tasks inherit context according to Python's normal context propagation. New OS threads do not automatically inherit it; use `contextvars.copy_context()` when deliberately transferring work. Keep names static, short operation labels such as `orders.lookup`; never include user IDs, emails, prompts, arguments, or other personal data.

Normal tracing never captures function arguments, return values, prompts, model input/output text, tool arguments/results, request headers, exception messages, or stack traces. Only timing, parentage, status, operation name, environment and explicitly opted-in metadata are exported. Token counts and model identifiers should also be treated as potentially sensitive metadata.

## Queue, sender and delivery

Each client has a bounded in-memory queue and one background sender. `max_queue` controls queued traces. Enqueue is nonblocking; queue overflow increments `dropped_queue_full`. Exports are grouped up to `batch_max_traces` and `batch_max_bytes`, with `batch_max_delay` controlling the collection window. The sender uses bounded HTTP timeouts. Transient failures use bounded exponential backoff with jitter and honor `Retry-After` when available. Partial batch failures are split/retried so successful traces can still be delivered; the single trace endpoint remains a compatibility fallback.

This is best-effort telemetry, not a durable outbox. A process crash, full queue, permanent rejection, or exhausted retry budget can lose traces. Telemetry errors do not alter application results. `client.stats()` returns a snapshot with these keys:

| Key | Meaning |
| --- | --- |
| `enqueued`, `sent` | Traces queued and acknowledged by the API |
| `dropped_queue_full`, `dropped_export_error`, `dropped_rejected`, `dropped_auth` | Traces lost due to queue, transport, rejection, or authorization failures |
| `dropped_spans` | Spans omitted after the per-trace span bound |
| `invalid_names`, `invalid_fields` | Metadata replaced or omitted by SDK validation |
| `batches_sent`, `retries` | Successful batch requests and retry attempts |
| `sampled_out` | Traces omitted by sampling |
| `last_error` | Sanitised category of the most recent exporter issue, or `None` |

`sample_rate` is between 0 and 1 and sampling is deterministic for each trace ID. Errors are kept by default (`always_sample_errors=True`). `flush(timeout=5.0)` requests prompt sending and waits up to the given number of seconds, returning whether the queue drained. `shutdown(timeout=5.0)` flushes and stops the sender. An `atexit` hook makes a one-second best-effort flush; explicit shutdown is preferred because interpreter teardown can limit delivery.

## Prompt client

`client.prompts.get(name, label="production", version=None)` resolves a prompt and returns its immutable version reference and text. Rendering uses plain declared-variable substitution and rejects missing variables. A bounded local cache uses a 60-second default TTL; on server outage it returns a matching cached prompt with `stale=True`. Pin a returned version ID with `span.set_prompt_version(prompt.version_id)` so traces identify the exact prompt used.

## OpenTelemetry

Install the optional OTel dependencies, then use `configure_opentelemetry(provider, api_url=..., api_key=...)` from `tracepilot.otel`. The integration adds an allowlist processor before OTLP/HTTP batch export. It strips events and links and retains only approved attributes:

| OTel attribute | TracePilot field |
| --- | --- |
| `gen_ai.request.model`, `gen_ai.response.model` | `model` (response preferred) |
| `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` | Token counts |
| `gen_ai.system`, `gen_ai.provider.name` | Provider identifier |
| `tracepilot.kind`, `tracepilot.session_id`, `tracepilot.prompt_version`, `tracepilot.error_type` | Corresponding metadata |
| `deployment.environment`, `service.name` | Environment and service |

Span name, parentage, timing and status come from OTel. The allowlist is configurable, so keep it limited to safe metadata.

## Instrumentation helpers

`instrument_model_call(client, name, provider, model, prompt_version=None)` instruments sync/async functions or a `with` block and records only model/provider/prompt identifiers and usage counts. `instrument_retrieval(client, name)` and `instrument_tool(client, name)` are decorators that record operation timing and status; they do not capture documents, arguments, or results. See `tracepilot.integrations` for signatures.

For evaluation commands and report behavior, see [CLI reference](cli.md).
