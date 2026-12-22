# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 936 requests | workload dependent |
| Committed unique traces | 916 traces | duplicates must be 0 |
| Committed spans | 11223 span events | 1,000,000 target for scale profile |
| Persisted throughput | 485.00 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 37 / 70 / 91 ms | measured successful requests |
