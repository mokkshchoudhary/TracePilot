# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 13957 requests | workload dependent |
| Committed unique traces | 13286 traces | duplicates must be 0 |
| Committed spans | 167683 span events | 1,000,000 target for scale profile |
| Persisted throughput | 1375.16 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 320 / 560 / 700 ms | measured successful requests |

**Post-run SQL reconciliation (added after the run):** stored traces | distinct trace ids | duplicate span rows = 13136|13136|0. In this run's raw.json the `duplicates` field counted idempotent re-sends (attempted minus committed), not stored duplicates; the runner now reports both separately.

**Superseded.** This run's payloads used epoch-era timestamps, so the scheduler's 30-day retention deleted rows during the run and committed counts are understated. Rerun with run-anchored timestamps; see the later results.

