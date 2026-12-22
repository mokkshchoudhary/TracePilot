# Reproducible benchmarks

All data is synthetic. The benchmark target of one million span events and 100 concurrent clients is a target from `AGENTS.md`, never a claimed result. Each invocation writes `raw.json`, `environment.json`, and `summary.md` under a UTC-named folder in `benchmarks/results/`. Results contain no API key. Do not commit result folders unless the project explicitly wants machine-specific measurements tracked.

## Definitions

- **Span event**: one span.
- **Trace**: one `POST /v1/traces` body containing 1–100 spans.
- **Request**: one HTTP request. An identical idempotency retry is a request but not a new trace.

Ingestion payloads use a fixed weighted span count distribution: 3 (40%), 8 (30%), 20 (20%), and 50 (10%), with seeded random generation. Every trace has one root and a connected acyclic tree. IDs are deterministic within a run; environment is `bench`, and session is `bench-<run-id>`. The retry fraction defaults to 2%. Change `TRACEPILOT_BENCH_RETRY_RATE` and `TRACEPILOT_BENCH_SEED` to repeat or vary a workload.

## Prerequisites and safety

Use a disposable or explicitly selected local database, a running migrated API, and a project key in `TRACEPILOT_API_KEY`. `DATABASE_URL` takes precedence; otherwise the scripts build the same URL shape as `tracepilot_api.config` from `POSTGRES_USER`, `POSTGRES_PASSWORD`, `TRACEPILOT_DB_HOST`, `TRACEPILOT_DB_PORT`, and `POSTGRES_DB`. The key is passed only through the process environment and never serialized. The ingestion runner polls database size and terminates Locust after growth exceeds `--max-db-growth-mb`. Stop the run if the database is shared or its growth cannot be safely bounded. The runner does not delete data automatically.

Locust ingestion currently uses its headless runner and time limit; `--max-span-events` is recorded as a safety target/configuration cap, while server-side growth limit is enforced. Review observed row counts after each run. Warmup is recorded in config; Locust statistics are not split by warmup in this initial runner, so use `--warmup 0` when requiring a fully isolated measured window. This limitation is preserved in raw output rather than presenting a fabricated exclusion.

## Windows PowerShell

```powershell
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000"
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
$env:DATABASE_URL = "postgresql+psycopg://tracepilot:local-password@127.0.0.1:5432/tracepilot"
uv run --group bench python benchmarks/run_ingest.py --profile smoke
uv run --group bench python benchmarks/run_ingest.py --profile scale --users 100 --spawn-rate 5 --duration 900 --warmup 30 --max-span-events 1000000 --max-db-growth-mb 2048
uv run --group bench python benchmarks/sdk_overhead.py --iterations 20000 --warmup 1000
# Restart the API immediately before this command for the documented cold definition.
uv run --group bench python benchmarks/query_bench.py --repeats 20
uv run python benchmarks/cleanup.py --run-id <run-id>
Remove-Item Env:TRACEPILOT_API_KEY
```

## POSIX shells

```sh
export TRACEPILOT_API_URL=http://127.0.0.1:8000
read -rsp 'Project key: ' TRACEPILOT_API_KEY; export TRACEPILOT_API_KEY; echo
export DATABASE_URL='postgresql+psycopg://tracepilot:local-password@127.0.0.1:5432/tracepilot'
uv run --group bench python benchmarks/run_ingest.py --profile smoke
uv run --group bench python benchmarks/run_ingest.py --profile scale --users 100 --spawn-rate 5 --duration 900 --warmup 30 --max-span-events 1000000 --max-db-growth-mb 2048
uv run --group bench python benchmarks/sdk_overhead.py --iterations 20000 --warmup 1000
# Restart the API immediately before this command for the documented cold definition.
uv run --group bench python benchmarks/query_bench.py --repeats 20
uv run python benchmarks/cleanup.py --run-id <run-id>
unset TRACEPILOT_API_KEY
```

`--profile smoke` means 2 users, 20 seconds, and a 2,000 span-event target. `scale` ramps to at most 100 users and caps the requested target at 1,000,000 span events. The runner includes process launch/stop and drain time in persisted spans/s. Keep `--max-db-growth-mb` conservative on constrained disks. A run id is printed in `raw.json`; pass only that id to cleanup. Cleanup SQL is restricted to `environment='bench'` and the exact `bench-<run-id>` session, with cascading spans.

## SDK overhead

The SDK benchmark compares plain calls with a synchronous `TracePilot.trace` function and two nested spans. `httpx.MockTransport` avoids network access. It measures call-time enqueue overhead; background mock export time is flushed after samples. It records SDK drop counters. The test API key is a synthetic in-memory sentinel and is never written.

## Query latency

The query harness measures no-filter, error, model, minimum duration, environment/time range, and a second page when a cursor exists. It also reports overview when available in a future compatible API. **Cold** means the first request for each filter after an operator restarts the API; no SQL `DISCARD ALL` is possible through HTTP. All later repetitions are warm. Restart immediately before running it for interpretable cold observations. Dataset trace/span counts are read directly from PostgreSQL.

## Reading outputs

`raw.json` is the detailed record, `environment.json` captures hardware and package/server versions, and `summary.md` is a concise measured table. Ingestion reports request and row counts separately. Reconcile duplicates to zero before comparing throughput. Percentiles are client-observed successful request latency; errors are reported separately. Persisted spans/s divides committed unique spans by measured run time including drain. Never compare runs with different payload distributions, database state, machine, software, or safety limits without stating those differences.

