# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 80661 requests | workload dependent |
| Committed unique traces | 79223 traces | |
| Idempotent re-sends (retries answered 200) | 1438 requests | deliberate retry workload |
| Persisted duplicate traces / spans | 0 / 0 | must be 0 |
| Committed spans | 1003216 span events | 1,000,000 target for scale profile |
| Persisted throughput | 1532.39 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 780 / 1100 / 1300 ms | measured successful requests |

API uvicorn workers: 4 (benchmarks/compose.bench.yaml). 100 concurrent Locust users.

