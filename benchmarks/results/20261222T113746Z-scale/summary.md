# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 6965 requests | workload dependent |
| Committed unique traces | 6859 traces | |
| Idempotent re-sends (retries answered 200) | 106 requests | deliberate retry workload |
| Persisted duplicate traces / spans | 0 / 0 | must be 0 |
| Committed spans | 86080 span events | 1,000,000 target for scale profile |
| Persisted throughput | 702.42 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 650 / 950 / 1100 ms | measured successful requests |

API uvicorn workers: 1 (benchmarks/compose.bench.yaml, TRACEPILOT_API_WORKERS=1).

