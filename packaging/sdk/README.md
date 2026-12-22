# TracePilot SDK

Install this standalone SDK wheel from the repository's `dist` directory:

```powershell
uv pip install .\dist\tracepilot_sdk-0.1.0-py3-none-any.whl
```

The distribution includes the metadata-only Python SDK and `tracepilot` CLI. It does not require the TracePilot API server. For OpenTelemetry support, install the wheel with the `otel` extra when building from a package index, or install the two optional dependencies alongside a local wheel.

## Quickstart

```python
from tracepilot import TracePilot

client = TracePilot.from_env()


@client.trace("support.request")
async def answer():
    with client.span("orders.lookup", kind="tool"):
        return await lookup_order()
```

Set `TRACEPILOT_API_URL` and `TRACEPILOT_API_KEY` in the environment. Use `with` for synchronous functions and `async def` for asynchronous functions. Always call `client.shutdown()` during orderly application shutdown when possible.

## CLI

```powershell
tracepilot --help
tracepilot evaluate --config tracepilot.yaml --output artifacts
```

See the repository's `docs/cli.md` for configuration, report formats and exit codes.

## Delivery and privacy

Completed traces are queued in bounded memory and sent by a background worker. Delivery is best effort: queue overflow, process termination, or exhausted retries can drop telemetry. `flush()` provides a bounded wait; it is not durable storage. Failures never change the wrapped application's result.

Only static operation names and explicitly set metadata are recorded. Do not put personal or confidential data in names. Function arguments, return values, prompts, headers, exception messages and stack traces are never captured by normal tracing.
