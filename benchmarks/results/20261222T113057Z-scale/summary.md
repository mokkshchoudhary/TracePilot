# Ingestion benchmark

**Measured on this machine.** Results are measurements, not targets.

| Metric | Measured | Target / context |
|---|---:|---|
| Attempted requests | 7111 requests | workload dependent |
| Committed unique traces | 6590 traces | duplicates must be 0 |
| Committed spans | 83967 span events | 1,000,000 target for scale profile |
| Persisted throughput | 685.09 span events/s | target depends on machine |
| Errors | 0 requests | reported alongside successful latency |
| Latency p50 / p95 / p99 | 630 / 900 / 1000 ms | measured successful requests |

**Post-run SQL reconciliation (added after the run):** stored traces | distinct trace ids | duplicate span rows = 6440|6440|0. In this run's raw.json the `duplicates` field counted idempotent re-sends (attempted minus committed), not stored duplicates; the runner now reports both separately.

**Superseded.** This run's payloads used epoch-era timestamps, so the scheduler's 30-day retention deleted rows during the run and committed counts are understated. Rerun with run-anchored timestamps; see the later results.

