# Known limitations

These are current release boundaries, not proposed targets:

- The documented release is a single-node local Docker Compose stack bound to loopback. It does not configure public exposure, TLS termination, high availability, or production scaling.
- The Terraform AWS example is optional, has not been applied, and has no live endpoint. Its costs and deployment behavior are not verified by a live environment.
- The deterministic mock provider is the default. The evaluation worker can also run local Ollama models when `TRACEPILOT_ENABLE_LIVE_PROVIDERS=true`; one real run is described in [the real-model comparison](real-model-comparison.md). The OpenAI-compatible adapter is not connected to the worker and has only been tested against local HTTP fixtures. The dashboard forms still offer mock models only, so Ollama runs start from the CLI or API.
- There is no email service. Slack/email notifier flags are disabled by default; webhook delivery is optional and requires an allowlisted local/configured endpoint.
- Windows Celery worker guidance uses `--pool=solo`; parallel worker behavior on Windows is not claimed.
- OTLP ingestion accepts HTTP protobuf. OTLP JSON is not supported. Partial/out-of-order spans use bounded staging and can be marked incomplete after the grace/finalisation path.
- Snapshots are separate opt-in encrypted content. Without configured snapshot encryption material they are unavailable; normal metadata ingestion and manual synthetic replay remain available.
- The local benchmark harness is bounded by local CPU, memory, database, and disk. A run with 100 clients did commit 1,003,216 spans on one laptop, but ingestion p95 was 1,100 ms at that load; the 100 ms goal is met only at light load. See the [benchmark report](../benchmarks/REPORT.md) and raw files in [`benchmarks/results/`](../benchmarks/results/); do not treat benchmark configuration or synthetic provider latency as observed production performance.
- The automated developer story requires a project key, live local API/worker, seeded data, and an owner session to create a dataset/case. Without owner-level case creation it falls back to the seeded support smoke fixture and records the manual step. The Playwright recording walkthrough annotates unavailable seeded pages/actions as skipped; inspect the run output before treating it as complete.
- This is a working-name project and does not claim package/domain availability, public deployment, real users, production certification, or results from a paid model provider.
