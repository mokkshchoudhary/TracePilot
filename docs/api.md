# API reference

The live generated reference is served by FastAPI at `/docs`; the OpenAPI document is `/openapi.json`. Export the current schema from the repository root with:

```powershell
uv run python -m tracepilot_api.openapi --output apps/web/openapi.json
```

Omit `--output` to print JSON. Frontend API types are generated from the checked-in OpenAPI file by `npm --prefix apps/web run gen:api`; `npm --prefix apps/web run check:api` compares it with the current server schema.

## Authentication and project selection

### Project keys

Send `Authorization: Bearer <project-key>` for SDK and CLI calls. Keys belong to a project and have one or more scopes: `traces:write`, `traces:read`, `prompts:read`, and `evaluations:run`. The server stores a digest and returns plaintext only when a key is created or rotated. Revoke or rotate keys in project settings or via the local admin command. A key identifies its project; a payload cannot choose another project.

### Browser sessions

The web app forwards its HttpOnly `tp_session` cookie server-side through the same-origin proxy. Mutations also need `tp_csrf` plus matching `X-CSRF-Token`, and an allowed `Origin`. Configure `TRACEPILOT_ALLOWED_ORIGINS` as an explicit comma-separated list. Session expiry and role/project membership are checked by the API.

### Project selection header

Authenticated session endpoints that support a project selector accept `X-TracePilot-Project: <project UUID>`. The value must still be accessible to the current user and role. Some endpoints instead take `project_id` as a path or query parameter and perform the same authorization check. Project keys do not use this header to switch projects.

## Errors and pagination

Errors use a stable JSON envelope:

```json
{"error":{"code":"validation_error","message":"Request validation failed.","details":[]}}
```

The API uses normal HTTP status codes with machine-readable codes, including `400` for invalid state or input, `401` for absent/invalid credentials, `403` for insufficient permission or demo write attempts, `404` for inaccessible/missing resources, `409` for conflicts/idempotency mismatches, `413` for size limits, `422` for schema/structure validation, `429` for rate limits, and `503` for unavailable readiness/dependencies. Trace and case validation responses suppress submitted raw values.

List APIs bound page size and return cursor-bearing page objects where applicable; individual endpoints may use bounded `limit`/`offset` parameters. Cursor validation is tied to supported filters. See each operation in `/docs` for its exact query names and response shape; the index below avoids implying a single pagination shape for all APIs.

## Endpoint index

Paths below are grouped from the routers in `src/tracepilot_api/routes`. Use `/openapi.json` for exact methods, schemas, status codes, and parameters.

### Health and traces (`health.py`, `traces.py`, `ingest_extensions.py`)

- `GET /health/live`, `GET /health/ready`, `GET /metrics` (metrics is not in OpenAPI).
- `POST /v1/traces`, `GET /v1/traces`, `GET /v1/traces/{trace_id}`.
- `GET /v1/sessions`, `GET /v1/sessions/{session_id}`, `GET /v1/project`.
- `POST /v1/traces/batch`, `POST /v1/otlp/v1/traces`.

### Identity and project administration (`identity.py`)

- Auth: `GET /v1/auth/status`, `POST /v1/auth/demo`, `POST /v1/auth/setup`, `POST /v1/auth/login`, `POST /v1/auth/logout`, `GET /v1/auth/me`.
- Organisations: `GET/POST /v1/organizations`; members under `GET /v1/organizations/{organization_id}/members` and `PATCH/DELETE /v1/organizations/{organization_id}/members/{user_id}`; invitations under `GET/POST /v1/organizations/{organization_id}/invitations` and `DELETE /v1/organizations/{organization_id}/invitations/{invitation_id}`.
- Projects and keys: `GET/POST /v1/projects`, `GET/POST /v1/projects/{project_id}/keys`, `POST /v1/projects/{project_id}/keys/{key_id}/rotate`, `DELETE /v1/projects/{project_id}/keys/{key_id}`.
- Audit: `GET /v1/audit`.
- Invitations: `GET /v1/invitations/{token}`, `POST /v1/invitations/{token}/accept`.

### Analytics and pricing (`analytics.py`, `pricing.py`)

- `GET /v1/analytics/overview`, `/timeseries`, `/models`, `/costs`.
- `GET/POST /v1/pricing`, `POST /v1/pricing/{price_id}/close`.

### Alerts, incidents, notifications (`alerts.py`)

- Alert rules: `GET/POST /v1/alerts`, `GET/PATCH/DELETE /v1/alerts/{rule_id}`, `POST /v1/alerts/{rule_id}/mute`, plus rule evaluation history under `/v1/alerts/{rule_id}/evaluations`.
- Incidents: `GET /v1/incidents`, `GET /v1/incidents/{incident_id}`, `POST /v1/incidents/{incident_id}/acknowledge`, `POST /v1/incidents/{incident_id}/resolve`.
- Notifications: `GET /v1/notifications`, `POST /v1/notifications/{notification_id}/read`.

### Datasets, evaluators, snapshots (`datasets.py`)

- Datasets: `GET/POST /v1/datasets`, `GET/PATCH/DELETE /v1/datasets/{dataset_id}`, `GET/POST /v1/datasets/{dataset_id}/cases`, `GET/PUT/DELETE /v1/datasets/{dataset_id}/cases/{case_id}`, and `GET /v1/datasets/{dataset_id}/export`, `POST /v1/datasets/{dataset_id}/import`.
- Frozen data: `GET/POST /v1/datasets/{dataset_id}/snapshots`, `GET /v1/snapshots/{snapshot_id}`, and `GET /v1/snapshots/{snapshot_id}/cases` plus `/export`.
- Helpers/catalogues: `GET /v1/traces/{trace_id}/case-template`, `GET /v1/evaluators`, `GET /v1/judge-rubrics`.

### Evaluation runs and review (`runs.py`)

- `POST/GET /v1/runs`, `GET /v1/runs/{run_id}`, `GET /v1/runs/{run_id}/items`, `GET /v1/runs/{run_id}/items/{item_id}`.
- `POST /v1/runs/{run_id}/cancel`, `POST /v1/runs/{run_id}/retry-failed`, `GET /v1/runs/{run_id}/events`, `GET /v1/runs/{run_id}/review-queue`, `GET /v1/runs/{run_id}/agreement`.
- Review label operations: `POST /v1/review-labels`.

### Prompts and experiments (`prompts_experiments.py`)

- Prompts and immutable versions: `/v1/prompts`, `/v1/prompts/{name}`, and `/versions`, `/versions/{number}`, `/diff`, `/resolve` subroutes.
- Labels and history: `/v1/prompts/{name}/labels/{label}`, `/rollback`, `/history` subroutes.
- Experiments: `POST /v1/experiments/preview`, `POST/GET /v1/experiments`, `GET /v1/experiments/{experiment_id}`, `/comparison`, `/export.json`, `/export.csv`; `POST` actions `/cancel` and `/rerun`.

### Replay, snapshots, and policies (`replay_snapshots.py`)

- Project policy: `GET/PUT /v1/projects/{project_id}/snapshot-policy`, `GET/PUT /v1/projects/{project_id}/retention`.
- Trace snapshots: `POST /v1/trace-snapshots/preview`, `POST /v1/trace-snapshots`, `GET /v1/trace-snapshots/{snapshot_id}`.
- Replay: `POST /v1/traces/{trace_id}/replays`, `GET /v1/traces/{trace_id}/replays`, `GET /v1/replays/{replay_id}`.
