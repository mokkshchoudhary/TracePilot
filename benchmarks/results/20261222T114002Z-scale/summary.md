# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 15698 requests | workload dependent |
| Committed unique traces | 15401 traces | |
| Idempotent re-sends (retries answered 200) | 297 requests | deliberate retry workload |
| Persisted duplicate traces / spans | 0 / 0 | must be 0 |
| Committed spans | 195372 span events | 1,000,000 target for scale profile |
| Persisted throughput | 1591.22 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 290 / 510 / 640 ms | measured successful requests |

API uvicorn workers: 4 (benchmarks/compose.bench.yaml, TRACEPILOT_API_WORKERS=4).

