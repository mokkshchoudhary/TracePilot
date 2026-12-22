# Architecture

TracePilot connects metadata-only application traces to offline evaluation, prompt comparison, and CI gates. PostgreSQL is the durable source of truth. Redis transports Celery work; the API, worker, scheduler, and Next.js web process are separate services in `compose.yaml`.

## Components

| Component | Responsibility | Runtime |
| --- | --- | --- |
| Python SDK | Creates nested spans, bounds and batches export, and optionally integrates with OpenTelemetry. | Application process or example |
| FastAPI API | Authenticates project keys and browser sessions, validates requests, enforces project/role scope, and serves OpenAPI. | `api` Compose service or Uvicorn |
| PostgreSQL | Stores identity, traces/spans, datasets/snapshots, runs/results, prompts/experiments, alerts/incidents, audit events, and retention state. | `db` service with named `pgdata` volume |
| Redis | Celery broker and queue transport. | `redis` service with named `redisdata` volume |
| Celery worker | Evaluates cases and experiments and performs queued work. | `worker` service or host Celery process |
| Scheduler | Evaluates alert windows, finalises staged OTLP traces, prunes evaluation history, runs retention cleanup, and delivers configured notifications. PostgreSQL advisory locking prevents multiple active leaders. | `scheduler` service |
| Next.js web | Server-rendered dashboard and same-origin `/api/tp/*` proxy. It forwards session cookies, CSRF token, origin, and selected project header to the API. | `web` service or `npm run dev` |
| Prometheus/Grafana | Optional local metrics scrape and provisioned dashboard. | Compose `monitoring` profile |
| `migrate` | Runs Alembic before API and worker start. | One-shot Compose service |

## Request flows

### Trace ingestion

1. An application uses `TracePilot` decorators/context managers or an OpenTelemetry span processor. The SDK creates IDs and records timing, parentage, status, and allowlisted metadata; it does not collect function values or prompt text.
2. The SDK exports authenticated JSON to `POST /v1/traces` or `POST /v1/traces/batch`. The optional OTLP/HTTP protobuf endpoint is `POST /v1/otlp/v1/traces`.
3. The API resolves the bearer key to a project and checks its scope. It validates and writes complete traces in a transaction. Batch results are per trace. OTLP partial spans enter bounded project/trace staging and the scheduler attempts finalisation after the configured grace period; incomplete trees are reported as such.
4. PostgreSQL constraints enforce project-scoped identity, uniqueness, and relationships. The web explorer reads through the API.

### Browser reads and mutations

The browser calls its same-origin Next.js proxy. The proxy forwards `tp_session`, `tp_csrf`, `X-CSRF-Token`, the browser origin, and (when selected) `X-TracePilot-Project`. API authorization still checks the session membership, role, and project; the header is a selection hint, not an authorization credential. Project keys remain server-side and are not placed in browser JavaScript. In demo mode, API middleware rejects write methods directly.

### Evaluations and experiments

The API checks role and project access, freezes the requested dataset/configuration, persists the run/experiment and budget reservation, commits, then dispatches Celery work through Redis. PostgreSQL retains case outcomes, attempts, progress, manifests, and results. Workers are idempotent by run/configuration/case/evaluator identity; the API provides polling and authenticated event streams. Redis is transport, not the source of truth.

### Scheduler jobs

The scheduler holds a PostgreSQL advisory lock while it runs periodic work. It evaluates alert rules and incident recovery, processes staged OTLP finalisation, prunes alert history, deletes expired retained data, and delivers eligible notifications/webhooks. Demo mode skips scheduler mutations.

## Data model overview

Principal tables include `organizations`, `users`, `memberships`, `sessions`, `invitations`, `projects`, `api_keys`, and `audit_events`; `traces`, `spans`, and `otlp_staged_spans`; datasets/cases/snapshots; runs/items/results/review records; prompts/versions/labels; experiments and budget reservations; model prices; alert rules/evaluations/incidents/notifications; trace snapshots/replays; project policies and scheduler state. Foreign keys and uniqueness constraints include project ownership for cross-record relationships (for example spans to traces, cases to source traces, run items/results, prompt versions/labels, incidents, and snapshots). Schema changes are versioned in `migrations/`; the app does not create schema on startup.

## Security boundaries

- Project keys are scoped to a project and allowed operations; the database stores SHA-256 digests, not plaintext. Keys are displayed once.
- Browser sessions are opaque server-side records with HttpOnly cookies and idle/absolute expiry. Unsafe session requests use CSRF checks and exact allowed origins.
- Route authorization checks organisation membership/role and project association. Cross-project IDs do not grant access.
- Trace ingestion and default SDK export are metadata-only. Snapshot content is a separate opt-in path requiring policy, preview/redaction, limits, access checks, encryption configuration, and expiry.
- Demo mode is a server-enforced read-only mode with synthetic demo projects and a demo login path; it is not a credential-free writable owner mode.
- Services publish local ports to loopback. This Compose configuration does not provide TLS or public deployment hardening.
