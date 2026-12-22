# Optional local monitoring

Prometheus and Grafana are optional services in the `monitoring` Compose profile. Start the application stack and monitoring with:

```powershell
docker compose --profile monitoring up -d --wait
```

Prometheus is available at <http://127.0.0.1:9090> and Grafana at <http://127.0.0.1:3001>. Grafana's username is `admin`; set `GRAFANA_ADMIN_PASSWORD` in `.env` before starting the profile. If unset, Compose uses the clearly local-only fallback `local-only-change-this-password`; replace it for any shared machine. Anonymous access and sign-up are disabled. Port overrides are `TRACEPILOT_PROMETHEUS_PORT` and `TRACEPILOT_GRAFANA_PORT`.

The provisioned **TracePilot service** dashboard uses Prometheus datasource UID `tracepilot-prometheus`. It shows HTTP rate and latency percentiles, 5xx ratio, ingestion throughput and latency, queue depth, job outcomes, dropped events, worker health, scheduler age, and open incidents. Prometheus retains up to seven days or 2 GB, whichever limit is reached first. Data is stored in named volumes `prometheusdata` and `grafanadata`.

## Metric catalogue

The API exposes the following metrics from `GET /metrics`. Histogram `_bucket`, `_sum`, and `_count` series are generated for histogram metrics. Labels are limited to the listed bounded dimensions: route templates, HTTP methods, status classes, fixed endpoint/result/kind/status/reason enums and queue names. Never add trace IDs, project IDs, user IDs, keys, emails, raw paths, or other high-cardinality or sensitive values as labels.

| Metric | Type | Labels / meaning |
| --- | --- | --- |
| `tracepilot_http_requests_total` | counter | `method`, `route`, `status_class` (2xx/3xx/4xx/5xx) |
| `tracepilot_http_request_duration_seconds` | histogram | `method`, `route` |
| `tracepilot_ingest_traces_total` | counter | `endpoint` (single/batch/otlp), `result` (created/duplicate/conflict/invalid/rejected) |
| `tracepilot_ingest_spans_total` | counter | `endpoint` |
| `tracepilot_ingest_duration_seconds` | histogram | `endpoint` |
| `tracepilot_queue_depth` | gauge | `queue` (Celery queue length from Redis) |
| `tracepilot_jobs_total` | counter | `kind` (evaluation_item/webhook/retention/otlp_finalize), `status` (succeeded/failed/retried/skipped) |
| `tracepilot_dropped_events_total` | counter | `reason` (otlp_staging_full/span_limit/body_too_large/invalid_payload) |
| `tracepilot_worker_up` | gauge | 1 when a Celery worker answered the last ping |
| `tracepilot_scheduler_last_run_timestamp_seconds` | gauge | Unix timestamp of last scheduler run |
| `tracepilot_open_incidents` | gauge | Current open incident count |

Metrics contain operational measurements only; they never include trace contents, prompts, inputs, outputs, exception text, credentials, or personal data. This stack is local monitoring and does not configure alert delivery; Prometheus evaluates the example rules in `infrastructure/monitoring/prometheus/rules.yml`.
