# Query benchmark

**Measured on this machine.** Cold means the first request per filter after an API restart (operator action); warm reports repeated requests.

| Query | Cold ms | Warm p50 ms | Warm p95 ms | Warm p99 ms |
|---|---:|---:|---:|---:|
| no_filter | 36.859 | 29.527 | 39.244 | 39.928 |
| error | 12.737 | 15.370 | 16.744 | 16.763 |
| model | 26.448 | 34.187 | 75.570 | 84.233 |
| min_duration | 32.319 | 29.454 | 32.850 | 34.151 |
| environment_time | 30.355 | 33.180 | 45.046 | 46.764 |
| second_page | 15.963 | 17.548 | 19.516 | 21.168 |

Dataset: 117919 traces, 1492788 span events.
