# Benchmark engineering report (2026-12-22, corrected 2026-12-25)

All numbers below were **measured on one developer laptop** with the commands shown. They are not projections, and they should not be extrapolated to other hardware. Raw data for every run is in `benchmarks/results/<timestamp>-<profile>/` (`raw.json`, `environment.json`, `summary.md`).

## Environment

| Item | Value |
| --- | --- |
| Machine | AMD Ryzen 7 5800H (8 cores / 16 threads), 32 GB RAM, Windows 11 (build 26300) |
| Stack under test | Isolated Docker Compose project `tracepilot-verify` (Docker Desktop, WSL 2): API container (Python 3.12, uvicorn), PostgreSQL 17.10 (Alpine), Redis 7.4, worker and scheduler running |
| Load generator | Locust 2.48 on the host (Python 3.12), same machine as the stack, so client and server compete for CPU |
| Code | git `11ee9a1` (ingestion path unchanged afterwards) |

## Definitions

- **span event**: one span. **trace**: one `POST /v1/traces` body (1–100 spans). **request**: one HTTP request.
- Payload mix: spans per trace drawn from a fixed, seeded distribution (3/8/20/50, about 12.6 spans per trace on average), nested trees, mixed kinds, LLM spans with token counts.
- Re-sends: about 2% of requests deliberately re-send an already accepted payload to exercise idempotency. The API answers these with HTTP 200, and they must not create rows.
- **Persisted throughput** = unique committed spans ÷ measured wall time, including the drain after load stops.
- Warm-up: the first 30 s (15 s in the comparison runs) is excluded from latency statistics.

## Results

| Run (results folder) | Workload | Committed | Persisted spans/s | Client p50 / p95 / p99 | Errors | Stored duplicates |
| --- | --- | --- | --- | --- | --- | --- |
| Smoke (`20261222T065503Z-smoke`) | 2 users, 20 s, 1 API worker | 916 traces / 11,223 spans | 485 (load-limited) | 37 / 70 / 91 ms | 0 | not measured (older runner) |
| Comparison A (`20261222T113746Z-scale`) | 40 users, 120 s, **1 API worker** | 6,859 traces / 86,080 spans | **702** | 650 / 950 / 1,100 ms | 0 | 0 traces / 0 spans |
| Comparison B (`20261222T114002Z-scale`) | 40 users, 120 s, **4 API workers** | 15,401 traces / 195,372 spans | **1,591** | 290 / 510 / 640 ms | 0 | 0 / 0 |
| Scale (`20261222T115142Z-scale`) | **100 users**, 4 API workers, stopped at the 1,000,000-span cap | 79,223 traces / **1,003,216 spans** | **1,532** | 780 / 1,100 / 1,300 ms | 0 | 0 / 0 |

The scale run sent 80,661 requests. The other 1,438 are counted as idempotent re-sends. That number is attempted minus committed, not a separate count of 200 responses; no request failed. Reconciliation against PostgreSQL found 0 stored duplicate traces and 0 duplicate span rows.

### SDK overhead (`20261225T174225Z-sdk`, `20261225T174238Z-sdk`, `20261225T174251Z-sdk`)

20,000 measured calls after 1,000 warm-up calls. Each call is a traced function with two nested spans, compared with the same function uninstrumented. A no-network transport is used, so only the synchronous enqueue cost is measured. The queue is drained every 500 calls, outside the timed section.

| Run | p50 | p95 | p99 | mean | Dropped traces |
| --- | --- | --- | --- | --- | --- |
| 1 | 50.6 µs | 157.7 µs | 550.4 µs | 145.0 µs | 0 of 21,000 |
| 2 | 46.8 µs | 132.5 µs | 295.4 µs | 119.0 µs | 0 of 21,000 |
| 3 | 45.9 µs | 162.9 µs | 424.3 µs | 118.9 µs | 0 of 21,000 |

**Correction:** the first version of this report quoted p95 161.8 µs from `20261222T115206Z-sdk` without saying that the run dropped 16,063 traces. It called the function in a tight loop, faster than the background sender could empty the 1,000-trace queue, so most calls took the queue-full path. The result was close to the runs above, but it did not measure what it claimed to. The drops themselves are the documented behaviour: when the queue is full the SDK discards telemetry and never blocks the application.

### Dashboard query latency (`20261222T115231Z-query`)

Populated dataset: 117,919 traces and 1,492,788 span events in one project. Cold means the first request per filter after an API restart. Warm figures are 20 repeats.

| Query | Cold | Warm p50 | Warm p95 | Warm p99 |
| --- | --- | --- | --- | --- |
| no filter | 36.9 ms | 29.5 ms | 39.2 ms | 39.9 ms |
| status = error | 12.7 ms | 15.4 ms | 16.7 ms | 16.8 ms |
| model | 26.4 ms | 34.2 ms | 75.6 ms | 84.2 ms |
| min duration | 32.3 ms | 29.5 ms | 32.9 ms | 34.2 ms |
| environment + time range | 30.4 ms | 33.2 ms | 45.0 ms | 46.8 ms |
| second page (cursor) | 16.0 ms | 17.5 ms | 19.5 ms | 21.2 ms |

## Against the AGENTS.md goals

| Goal | Result on this machine |
| --- | --- |
| 1,000 persisted spans/s | **Met with 4 API workers**: 1,591 spans/s (40 users) and 1,532 spans/s (100 users). **Not met with 1 worker** (702 spans/s). |
| SDK p95 below 5 ms | **Met**: 0.13 to 0.16 ms over three runs with no dropped traces. |
| Ingestion p95 below 100 ms | **Met only at light load** (smoke: 70 ms). **Not met under saturation**: 510 ms at 40 users and 1,100 ms at 100 users. These loads exceed the server's capacity on this laptop, so requests queue. |
| Dashboard query p95 below 500 ms | **Met**: worst warm p95 is 75.6 ms on 1.49 M spans. |
| Zero persisted duplicates on retry | **Met**: 0 stored duplicate traces and spans after about 1,400 re-sends. A database uniqueness constraint on project and trace ID guarantees this; the benchmark confirms it. |

## Measured optimisation

**Change:** the API ran with 4 uvicorn worker processes instead of 1. This uses the benchmark-only override `benchmarks/compose.bench.yaml`, which sets `WEB_CONCURRENCY`. No code was changed.

**Same workload** (40 users, 120 s, same seed and payload mix): persisted throughput rose from **702 to 1,591 spans/s (2.27×)**, and client p95 fell from **950 to 510 ms**. Error rate (0) and duplicates (0) were unchanged.

## Bottlenecks and constraints observed

- With one worker, the API process is CPU-bound: one Python process does request validation, tree checks, digest computation and ORM inserts. Going from 1 to 4 processes gave 2.27× the throughput, about 57% of perfect scaling. The load generator, PostgreSQL and Docker Desktop's VM compete for the same cores.
- At 100 users, throughput stayed about the same as at 40 users (1,532 vs 1,591 spans/s) while latency rose. This is queueing, not failure. The load generator, Docker Desktop's VM, PostgreSQL and the API all share the same 8 cores.
- PostgreSQL ran inside Docker Desktop's WSL 2 VM with default settings, untuned.
- With more than one worker, Prometheus counters are per process, because multiprocess mode is not configured. This is noted in `docs/monitoring.md` and `benchmarks/compose.bench.yaml`.

## Issues found and fixed while benchmarking

- The Locust output pipe was never read, so the runner hung. Output now goes to a log file.
- The span cap was recorded but not enforced. The runner now stops at the cap and records `stop_reason`.
- Benchmark payloads used epoch-era timestamps, so the scheduler's 30-day retention deleted rows during runs. Runs are now anchored one hour before start. The two affected runs (`20261222T113057Z`, `20261222T113323Z`) are kept and marked superseded in their summaries.
- The `duplicates` field counted idempotent re-sends. The runner now reports re-sends and SQL-verified stored duplicates separately.
- The SDK benchmark overflowed its own queue without reporting it (found on 2026-12-25). It now drains the queue between batches and prints the number of dropped traces.

## Exact commands

```powershell
# Stack under test (isolated Compose project, separate ports and volumes)
docker compose -p tracepilot-verify --env-file artifacts/acceptance/verify.env up --build -d --wait
# API worker count for the comparison (1 or 4)
$env:TRACEPILOT_API_WORKERS = "4"
docker compose -p tracepilot-verify --env-file artifacts/acceptance/verify.env -f compose.yaml -f benchmarks/compose.bench.yaml up -d --wait api
# Runner environment: DATABASE_URL points at the stack's PostgreSQL for reconciliation; TRACEPILOT_API_KEY is a traces:write key
uv run --group bench python -m benchmarks.run_ingest --profile scale --api-url http://127.0.0.1:8020 --users 40 --spawn-rate 10 --duration 120 --warmup 15 --max-span-events 1000000 --max-db-growth-mb 2048
uv run --group bench python -m benchmarks.run_ingest --profile scale --api-url http://127.0.0.1:8020 --users 100 --spawn-rate 10 --duration 900 --warmup 30 --max-span-events 1000000 --max-db-growth-mb 4096
uv run --group bench python -m benchmarks.sdk_overhead --iterations 20000 --warmup 1000
uv run --group bench python -m benchmarks.query_bench --api-url http://127.0.0.1:8020 --repeats 20
```
