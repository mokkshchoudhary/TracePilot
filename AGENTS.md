# TracePilot | Build guide for the coding agent

TracePilot is a self-hostable developer tool for tracing and evaluating AI applications. Start with one question a developer might ask after a slow request. **Which operation took the time, and what happened inside it?**

This file is the implementation brief for a fresh project. All features and commands below are planned until demonstrated by running code. Keep this file in the root of the new repository.

## Start here in VS Code

Open the folder containing this file. Give the coding agent this single instruction.

> Read AGENTS.md and execute the entire project, Milestones 1 through 7, now. Build the working product, run it, test it, fix failures, and deliver the documented local release. Continue automatically between milestones without waiting for approval. Follow the recovery and completion rules in this file.

### Execution contract

- This is one implementation assignment. A plan, a scaffold, a working SDK or a dashboard alone is incomplete. Inspect existing files and tools, state a brief implementation plan, then immediately start coding.
- Work in milestone order, keeping the integrated system usable. Each milestone includes implementation, migrations, UI where relevant, tests, fixes and documentation. Run its checks, record the evidence, then immediately continue. No intermediate sign-off is needed. The final requirements supersede temporary development shortcuts.
- Maintain a concise progress ledger in docs/progress.md with completed requirements, files changed, commands, actual results, blockers and the next unfinished action. Update it after each milestone and before context compaction. When resuming, inspect the ledger and working tree, verify previous results and continue automatically. Never reset unrelated work.
- Make routine technical choices independently. Use compatible maintained releases, pin dependencies in lockfiles and record consequential decisions. Keep edits in this project. Do not publish, push, buy services, use paid APIs, provision remote resources or expose the demo publicly.
- If a check fails, diagnose and retry it. If Docker is unavailable, try the installed local runtime, then build all independent components and run offline tests. Retry blocked checks before the final report. A blocked integration check never justifies skipping later implementation. Report unresolved issues accurately. Do not substitute mocks for real persistence in the delivered application.
- Complete every required feature in this file. Optional optimisations are explicitly identified. Finish with one consolidated report after the final verification pass.

## Product and architecture

Build a developer workspace that connects production traces to reproducible tests. Its main workflow is **inspect a failed request → create a sanitised test case → compare two versions → prevent the regression in CI**.

~~~text
Python application → SDK / OpenTelemetry → FastAPI → PostgreSQL
Next.js dashboard → same-origin API proxy → FastAPI
CLI / CI → FastAPI → durable job records → Redis → Celery workers
Workers → evaluators / model adapters → results and progress → dashboard
Alert scheduler → incident records → local notifications
Prometheus → service metrics → Grafana
~~~

Use a modular FastAPI application with separate web, worker and scheduler processes. PostgreSQL is the source of truth. Redis brokers jobs. Add a Next.js App Router application in apps/web using TypeScript, Tailwind CSS, accessible components and ECharts or an equivalent chart library. Use npm with a committed lockfile. Keep Python modules under src, independent examples under examples, operational assets under infrastructure and benchmarks under benchmarks. Keep the SDK and CLI installable without FastAPI, Celery or database dependencies.

All persistent changes need versioned migrations. Use stable IDs, UTC timestamps, explicit project ownership, bounded pagination, typed request and response schemas and machine-readable errors. Use project-scoped foreign keys where relationships cross tables. Generate or validate frontend API types against OpenAPI in CI. Use real server data for every chart, button and detail view. Include loading, empty, unavailable, validation and retry states.

## Project boundaries

- Build an independent codebase. Leave DeMiNH and all dissertation code, data, prompts, experiments and results untouched. Do not import or adapt them. Use newly written synthetic examples.
- Keep the resume workspace outside the project. Use TracePilot as a working name. Package and domain availability are unverified.
- Use local development by default. The first end-to-end demo must work without an LLM account, cloud credentials, an external model or a GPU.
- Prefer a small working system. Introduce additional services only when a milestone uses them. Do not scaffold empty future modules or dashboards with hard-coded metrics.
- Keep measurements honest. Distinguish synthetic examples, test results, benchmark targets and actual usage throughout the product and README.

## What success looks like

A developer instruments a support application, runs a synthetic order lookup, then opens a trace. They see an order lookup and a model call under the same request. They can identify the slow operation, see a failed dependency and verify that sensitive order details were never collected. Later they can turn a failure into a test case and compare two prompt versions before release.

## Milestone 1 | Prove the trace works end to end

**Deliver one working path:** Python demo → local SDK → FastAPI → PostgreSQL → authenticated read API → terminal trace tree. Use FastAPI's interactive API docs as the first inspection UI. Leave the web dashboard for Milestone 2.

### 1. Set up the smallest useful repository

Use Python 3.11+, uv with a committed lockfile, FastAPI, Pydantic, SQLAlchemy 2, psycopg 3, Alembic, HTTPX, pytest and Ruff. Use one root Python project initially. Keep the SDK free of server imports so it can be packaged separately later. Use Docker Compose for PostgreSQL only. Run the API and demo on the host.

~~~text
AGENTS.md
README.md
.env.example
.gitignore
compose.yaml
pyproject.toml
uv.lock
alembic.ini
migrations/
src/
  tracepilot/           # SDK public API and HTTP transport
  tracepilot_api/       # App factory, routes, schemas, persistence, admin CLI
examples/
  support_demo.py
tests/
  unit/
  integration/
~~~

Use a src layout with both packages installed by uv. Bind local services to loopback. Read configuration from the environment or an ignored local .env. Document how to choose a different port. Keep real keys, database credentials, generated telemetry and virtual environments out of Git. Do not require Bash or Make on Windows.

### 2. Establish a project boundary

Implement a local admin command to create a project and issue a high-entropy API key. Show the plaintext once to the operator, store only a digest, support revocation, and never log the key. Use the Authorization Bearer header for both SDK writes and local developer reads in this milestone. Derive the project from the key, never from the payload. Use a separate key per project.

Create an Alembic migration for these records. Use UTC timestamps and database constraints.

| Record | Required fields and constraints |
| --- | --- |
| Project | UUID primary key, name, created_at |
| API key | id, project_id, key_digest unique, created_at, revoked_at nullable |
| Trace | project_id, trace_id, environment, root name, start, end, status, payload digest. Unique by project_id and trace_id |
| Span | project_id, trace_id, span_id, parent_span_id nullable, name, kind, start, end, status, allowed metadata. Unique within the trace |

Use a composite foreign key from spans to their owning trace. Index traces by project and descending start time with trace ID as a tie-breaker. Use migrations for schema creation. Do not rely on create_all at application startup.

### 3. Freeze the first wire contract

Use lowercase nonzero hexadecimal IDs compatible with OpenTelemetry identifier sizes. Trace IDs are 32 characters and span IDs are 16. This is a custom JSON endpoint. Native OTLP ingestion comes later.

~~~http
POST /v1/traces
Authorization: Bearer <project-key>
Content-Type: application/json
~~~

~~~json
{
  "trace_id": "11111111111111111111111111111111",
  "environment": "development",
  "spans": [
    {
      "span_id": "aaaaaaaaaaaaaaaa",
      "parent_span_id": null,
      "name": "support.request",
      "kind": "internal",
      "started_at": "2026-01-01T12:00:00.000Z",
      "ended_at": "2026-01-01T12:00:00.450Z",
      "status": "ok"
    },
    {
      "span_id": "bbbbbbbbbbbbbbbb",
      "parent_span_id": "aaaaaaaaaaaaaaaa",
      "name": "orders.lookup",
      "kind": "tool",
      "started_at": "2026-01-01T12:00:00.010Z",
      "ended_at": "2026-01-01T12:00:00.060Z",
      "status": "ok"
    },
    {
      "span_id": "cccccccccccccccc",
      "parent_span_id": "aaaaaaaaaaaaaaaa",
      "name": "reply.generate",
      "kind": "llm",
      "started_at": "2026-01-01T12:00:00.070Z",
      "ended_at": "2026-01-01T12:00:00.440Z",
      "status": "ok",
      "model": "mock-support-v1",
      "input_tokens": 120,
      "output_tokens": 28
    }
  ]
}
~~~

- Accept one completed trace per request, 1–100 spans and at most 256 KiB per body. Enforce the byte limit before parsing. Reject unknown fields. Allow kinds internal, tool, retrieval and llm. Status is ok or error. Optional metadata is limited to model, nonnegative integer token counts and a short error_type identifier. Missing counts mean unknown.
- Require timezone-aware times, end at or after start, unique span IDs, exactly one root and a connected acyclic tree. Accept any span order. Derive trace time and status from the root. Do not add child durations to calculate total time because siblings can overlap.
- Use short, bounded operation labels. Never send raw input, output, prompts, function arguments, headers, exception messages or stack traces. Suppress raw request data in validation errors and logs. Explain that callers must use static names without personal data.
- Save the complete trace in one transaction. For idempotency, digest a canonical validated payload with normalised UTC times and stable span ordering. Enforce uniqueness in PostgreSQL even for concurrent submissions.

| Endpoint | Expected behaviour |
| --- | --- |
| GET /health/live | 200 if the process is alive |
| GET /health/ready | 200 with a working database and current schema, otherwise 503 |
| POST /v1/traces | 201 on first insert, 200 on identical retry, 409 on same ID with changed data. Return trace_id and created boolean |
| GET /v1/traces | Newest first. Return items with trace ID, root name, environment, status, start, duration_ms and span_count. Support limit 1–100, default 20 |
| GET /v1/traces/{trace_id} | Return the stored trace with parent IDs and computed durations. Use 404 for missing or other-project traces |

Use 401 for missing, invalid or revoked keys on protected endpoints, 413 for oversized bodies and 422 for invalid trace structure. Keep errors useful without echoing submitted values.

### 4. Build the SDK and demo

Support synchronous and asynchronous functions with a client-bound decorator and nested span context manager. Use contextvars with proper token reset to keep concurrent requests isolated. Use fresh IDs on each execution. Collect spans in memory per root. Record failures and propagate the original application exception unchanged.

~~~python
from tracepilot import TracePilot

client = TracePilot.from_env()

@client.trace("support.request")
async def answer():
    with client.span("orders.lookup", kind="tool"):
        order = await fake_lookup()
    with client.span("reply.generate", kind="llm") as span:
        reply = await fake_generate(order)
        span.set_usage(model="mock-support-v1", input_tokens=120, output_tokens=28)
    return reply
~~~

Implement the fake functions in the example. Queue completed traces for a background sender with bounded memory, HTTP timeouts and a bounded flush at shutdown. Use a nonblocking enqueue. On export failure or overflow, expose safe drop counters and diagnostics. Telemetry failures must never change the wrapped application's result. Do not create a thread per trace. Document best-effort delivery and explicit flush behaviour.

Run two scenarios in support_demo.py. First run the successful lookup and reply. Then simulate a lookup timeout, skip generation, mark the root and lookup as errors and catch the expected exception in the demo. Flush, fetch both traces from the API and print the persisted tree with measured durations. Make a failed verification return a nonzero demo exit code. Never print the key.

~~~text
support.request  ok     <duration>
  orders.lookup  ok     <duration>
  reply.generate ok     <duration>  mock-support-v1  148 tokens

support.request  error  <duration>
  orders.lookup  error  <duration>  TimeoutError
~~~

### 5. Make it reproducible

Implement and verify this command sequence from the repository root in Windows PowerShell. These are target commands for the agent to make functional. Write the final tested instructions in README.md. Never overwrite an existing .env.

~~~powershell
# Terminal 1, first setup
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Set the local database password as explained in the README
docker compose up -d --wait db
uv run alembic upgrade head
uv run python -m tracepilot_api.admin create-project --name demo
uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port 8000
~~~

~~~powershell
# Terminal 2, paste the key at the prompt
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000"
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
uv run python examples/support_demo.py
uv run ruff check .
uv run ruff format --check .
uv run pytest tests/unit -q
uv run pytest tests/integration -q
Remove-Item Env:TRACEPILOT_API_KEY
~~~

Document the docs URL, project key revocation, service shutdown with docker compose stop, and how to restart with stored data intact. Use a separate disposable PostgreSQL test database with an explicit guard against using development or production data. Automate test database setup in the integration fixture or document the additional command. No destructive volume resets in the normal workflow.

### 6. Acceptance checklist

- [ ] A fresh setup from the README succeeds. The migration works on an empty PostgreSQL database.
- [ ] The demo retrieves both trees from the API. The traces still exist after restarting the API.
- [ ] Concurrent async calls and exceptions leave no parent context behind. Sync functions retain their original return values.
- [ ] A stopped API, timeout or full queue does not break the example application. Test the application result separately from the demo verifier.
- [ ] Duplicate requests, concurrent retries and changed payloads produce the documented outcomes without duplicate rows.
- [ ] Invalid trees, negative durations, excessive body sizes, unknown fields and invalid counts leave no partial records.
- [ ] Project B cannot list or fetch project A's traces. Both may use the same trace ID independently. Revoked keys fail.
- [ ] A unique test secret passed as a function argument and exception message is absent from exported payloads, API responses and captured logs.
- [ ] Unit tests run offline. Integration tests exercise real PostgreSQL. Report skipped or blocked tests separately.
- [ ] README includes a small architecture diagram, exact demo commands, known limitations and a sample tree clearly labelled as an example.

## Milestone 2 | Build the trace explorer

Implement the browser experience in apps/web. During this phase only, a server-side development proxy may read a local project key. Replace it with the session model in Milestone 3. Never expose the key to browser JavaScript, HTML or client bundles.

### Navigation and interaction

- Provide an application shell with project switcher, environment and time filters, breadcrumb navigation and links to implemented pages. Use clear typography, consistent units, accessible contrast and status text alongside colour. Support keyboard navigation and a narrow-screen layout.
- Build /traces with cursor pagination, search by trace ID or operation name, status, model, minimum duration, environment and UTC time range. Persist filter and selection state in the URL. Sort by descending root start and ID. Validate cursors against the selected filters. Add server-side filtering and indexes based on observed queries.
- Build /traces/[id] with summary information, copyable ID, expandable nested spans and a waterfall aligned to the root start. Show overlapping siblings on separate rows. Selecting a span reveals timing, parent, model, token counts, status and safe error type. Provide an accessible tabular alternative. Handle zero-duration spans.
- Add an optional session_id to the ingestion contract and SDK. Require opaque identifiers. Group traces into ordered sessions with duration, known tokens and failures. Link sessions and traces both ways.
- Provide an idempotent synthetic seed command for nested, concurrent, failed and successful traces across multiple environments. Keep demo fixtures identifiable and isolated from user projects.

**Verify** with component tests and Playwright. Start from seeded data, filter failures, inspect the timeout, reload a deep link, change project and confirm isolation. Check pagination across tied timestamps and confirm that an empty project shows an actionable empty state. Capture desktop and mobile screenshots using synthetic data.

## Milestone 3 | Accounts, projects and analytics

### Identity and isolation

Implement first-run owner setup, sign-in, sign-out, organisation creation, expiring single-use invitations, membership changes, project creation and project key creation, rotation and revocation. Show invite links locally. No email service is required. Use maintained authentication libraries, Argon2id password hashing, expiring server-side sessions with HttpOnly SameSite cookies, Secure cookies under HTTPS, CSRF protection on mutations, restricted origins and login rate limits. Remove the temporary shared-key proxy.

| Role | Permissions within an organisation |
| --- | --- |
| Owner | Manage membership, settings, projects, keys and all developer operations |
| Developer | Read traces, manage datasets and prompts, run experiments, replays and alert rules |
| Viewer | Read sanitised project data only |

Enforce permissions on every API operation including exports, background jobs and event streams. Issue scoped project keys for traces:write, traces:read, prompts:read and evaluations:run. Limit CI result access to the authorised project. Keep the original demo functional with an explicitly scoped read/write key. Record changes to membership, keys, labels, retention and replay in a redacted audit log. Prevent removal of the last owner.

### Overview, costs and models

- Add overview, models, costs and settings pages. Implement /v1/projects, /v1/analytics/overview, /v1/analytics/timeseries, /v1/analytics/models and /v1/analytics/costs. Use the same project, environment and time filters throughout. Link chart segments to matching traces.
- Calculate request count from roots, error percentage from failed roots, p50/p95/p99 from root durations and token totals from individual model spans. Group by model, service, session, prompt version and environment. Return null where a metric is unavailable. Show the denominator for sampled quality scores.
- Store versioned pricing with provider, model, effective UTC interval, currency and per-million input, cached-input and output rates. Use decimal arithmetic and the rate active at span time. Treat cached tokens as a subset of input. Reject invalid counts and overlapping price intervals. Preserve historical estimates and identify unknown or partial costs. Seed clearly marked fictional prices for the mock provider.
- Add optional, bounded, validated SDK fields for provider, service, prompt version and cached tokens. Preserve compatibility with Milestone 1. Extend the schema, SDK, OpenAPI and tests together.

**Verify** two organisations cannot access each other's data using URLs, keys, sessions, aggregate queries or background jobs. Test every role, expired sessions, revoked keys, CSRF rejection and a known pricing fixture including missing rates, zero traffic and overlapping spans.

## Milestone 4 | Datasets and automated evaluation

Add Datasets, Evaluations and Run details pages with corresponding /v1/datasets, /v1/evaluators and /v1/runs endpoints. Support dataset creation, bounded JSONL import with row errors, export, editing, immutable snapshots, run submission, per-case drill-down, cancellation and retry of failed cases.

### Data and scoring

- A case has an external ID, synthetic input, optional reference answer, expected tool sequence and arguments, optional supporting documents with IDs, tags and optional source trace ID. Separate case content from telemetry. Never infer missing raw inputs from traces. When creating a case from a trace, show safe metadata and require a manually supplied sanitised example or an explicitly authorised snapshot.
- Generate at least 500 reproducible synthetic cases split across customer support, document retrieval and invoice extraction. Include positive and negative fixtures, seeded randomness, expected labels and a documented train-free evaluation split. Keep a small smoke subset for fast tests.
- Implement a versioned evaluator registry. Include JSON schema, required fields, keyword, constrained pattern matching with bounded execution, length, tool choice, tool arguments, repeated calls, task completion, retrieval precision@k, recall@k and citation validity. Define inputs, score range, pass threshold, explanation and examples for each. Skip unsupported cases explicitly and exclude them from denominators.
- Add a structured judge adapter with versioned rubrics for relevance, groundedness, completeness, instruction following and tone. Keep candidate text separate from instructions. Validate score and explanation schema. Track failed judge calls separately from low scores. Supply a deterministic offline judge fixture clearly labelled simulated. Include a human-review screen and agreement report. Never describe generated labels as human judgements. If no human labels exist, display that limitation.

### Reliable jobs

Use Redis and Celery for queued evaluation. Persist run configuration, case outcomes, attempts and progress in PostgreSQL. Enqueue after commit with a recovery mechanism for missed dispatches. Use an idempotent result key per run, case, configuration and evaluator. Support queued, running, succeeded, failed and cancelled states. Implement bounded retries for transient failures, timeouts, worker recovery, per-provider concurrency limits and cooperative cancellation. Stream progress with authenticated Server-Sent Events and allow polling after disconnects.

**Verify** run a smoke dataset through the real worker and database, compare exact expected scores, interrupt a worker and recover without duplicate results, cancel a run and confirm isolation. Run the full synthetic suite locally and record actual counts, failures, skipped cases and elapsed time.

## Milestone 5 | Prompt management, experiments and CI

Build the Prompts, Experiments and Comparison pages with /v1/prompts and /v1/experiments APIs.

1. Store named prompts with immutable numbered versions, declared variables, author, timestamps and change notes. Validate missing variables and use plain substitution without arbitrary code execution. Provide a side-by-side diff, mutable development and production labels, atomic promotion and rollback with audit history. Add client.prompts.get(name, label) with bounded local caching, a documented stale fallback and explicit version IDs in resulting spans.
2. Let users select a frozen dataset, model configurations, prompt versions, evaluator versions and spending limits. Preview the case × model × prompt work count, expected additional judge calls and estimated cost. Require an explicit ceiling for any paid configuration. Reserve budget atomically before dispatch, count retries and judge calls, stop when remaining budget is insufficient and block unknown paid prices. Keep live providers disabled by default.
3. Persist a manifest with exact prompt text references, provider and model identifiers, parameters, dataset and evaluator versions, random seed where supported, application version and pricing snapshot. Show progress, raw case outcomes subject to access permissions, score distributions, latency, cost, failed cases, skipped cases and paired changes from baseline. Compare matching case IDs only and report unmatched counts. Provide downloadable JSON and CSV summaries with spreadsheet-safe text fields.
4. Implement a packaged CLI using the same API as the UI. Support tracepilot evaluate --config tracepilot.yaml, --baseline, --output and --timeout. Load credentials from the environment. Validate the config, wait for completion and emit a readable table plus JSON and JUnit reports. Return 0 for pass, 1 for quality regression and 2 for invalid configuration, missing required evidence or infrastructure failure. Missing results must never silently pass a gate.
5. Add a GitHub Actions workflow for pull requests that launches an isolated local stack, migrates, seeds, runs offline gates and uploads sanitised reports. Include linting, type checks, tests and builds. Use least-privilege permissions and no repository secrets for forked pull requests.

~~~yaml
dataset: support-smoke-v1
baseline: support-v1
candidate: support-v2
provider: mock
thresholds:
  min_task_completion: 0.90
  max_error_rate: 0.05
  max_p95_latency_ms: 3000
  max_quality_drop: 0.02
~~~

**Verify** a known good candidate passes, a deliberately weaker mock prompt fails with identifiable case IDs, and a missing dataset returns code 2. Exercise a two-prompt by three-mock-model experiment on 500 cases. Check 3,000 primary case configurations before retries and judge calls. Verify rollback restores the prior prompt version and rerunning a frozen mock experiment reproduces scores.

## Milestone 6 | Instrumentation, incidents and safe replay

### SDK and integrations

- Package the SDK and CLI as local wheels. Test installation in a clean environment. Document sync and async decorators, context propagation, bounded queues, flush, sampling, retry policy, drop counters and shutdown. Batch exports with bounded size and delay, preserve the single-trace API and return per-trace results for partial batch failures. Retry transient failures with bounded backoff and jitter.
- Implement OpenTelemetry integration via a Python span processor/exporter and authenticated OTLP/HTTP protobuf trace ingestion. Map supported fields into the internal schema using an allowlist. Handle out-of-order and partial span batches in bounded staging storage, deduplicate, finalise after a documented grace period and flag incomplete trees separately. Keep the strict complete-trace endpoint unchanged. Test with a real local OpenTelemetry producer.
- Implement a deterministic mock provider, an OpenAI-compatible chat adapter and an Ollama adapter. Add opt-in instrumentation for model calls, retrieval and agent tools. Test both live-capable adapters against local HTTP fixtures for success, streamed responses, rate limits, invalid responses, usage and timeout. Clearly state which live providers were actually exercised. Resolve provider secrets from server environment references. Keep them out of telemetry and the browser.
- Include three runnable example applications under examples. A support agent uses a fake order service, a knowledge assistant retrieves local synthetic documents, and an invoice extractor returns structured JSON. Each must support a normal and a controlled failing scenario, feed the same dashboard and run offline. Use these applications for screenshots, experiments and end-to-end tests.

### Incidents and operations

Implement /v1/alerts and /v1/incidents with rule CRUD, evaluation history, mute, acknowledge and resolve actions. A single scheduler evaluates rolling windows for error percentage, p95 latency, daily spend, evaluation quality and repeated tool calls. Make minimum sample size, cooldown, window and threshold configurable. Deduplicate by project and rule, resolve after recovery and retain state through worker restarts. Deliver in-app notifications and an optional signed webhook to an allowlisted destination with bounded retries. Test with a local receiver only. Include example Slack and email adapters disabled by default with fixture tests.

### Replay and privacy

- Add replay from trace details. Default to synthetic test cases and recorded mock tool responses. Show original and candidate outcomes, models, prompts, timings, score changes and costs side by side. Never replay real writes, payments, messages or external tool actions. Record the new trace with a link to the original.
- Keep normal ingestion metadata-only. Implement a separate opt-in snapshot endpoint, disabled by default, with explicit project policy, SDK opt-in, preview, redaction, size limits, access checks, encryption using a maintained library and expiration. If encryption keys are unavailable, disable snapshot storage and keep manual synthetic replay functional. Never accept credentials or persist unredacted sensitive fields.
- Add project retention settings and scheduled deletion for expired content, with audit events and documented behaviour for linked records. Restrict replay to authorised roles. Show a clear reason when content is missing or expired.

**Verify** overlapping alerts generate a single incident and a single initial notification, recovery resolves it, and a later breach can reopen it. Test disabled capture, expiry, redaction and tenant separation. Run a replay with a mock tool spy and assert zero external side effects. Check exporter failures leave application behaviour intact.

## Milestone 7 | Package, measure and deliver

### Self-hosted release

- Supply Dockerfiles, health checks, persistent volumes and Docker Compose services for PostgreSQL, Redis, migrations, API, web, worker and scheduler. Provide optional monitoring services for Prometheus and Grafana with provisioned dashboards. Export request rate, ingestion latency, queue depth, job failures, dropped events and worker health. Avoid high-cardinality or sensitive metric labels.
- Provide one documented local startup command after configuration, preferably docker compose up --build -d --wait. Make migrations run once before dependent services start. Provide idempotent PowerShell scripts for setup, synthetic seeding, smoke checks, full validation and clean shutdown without data loss. Include equivalent platform-neutral commands. Test startup on a clean isolated Compose project and restart with persistent data.
- Provide a local read-only demo mode with seeded synthetic data. Enforce read-only restrictions server-side, including direct API mutations. Keep demo sessions segregated from owner access. Do not publish credentials. Include a private development mode for changing data.
- Build local developer documentation covering SDK quickstart, examples, CLI reference, OpenAPI, deployment, upgrades, backup and restore, troubleshooting, data retention, architecture diagram, decisions and known limitations. Add an offline demo walkthrough, screenshots and a short recorded browser walkthrough using Playwright with synthetic data. Keep generated videos out of Git and link the local artefact in the report.
- Prepare an optional AWS deployment example in infrastructure/terraform with a cost warning, secret references, least-privilege roles, private data services and managed TLS configuration. Format and validate locally where tooling permits. Do not apply it or claim a live deployment. Local Compose is the required release.

### Reproducible benchmarks

Create a repeatable Locust or k6 workload and a Python SDK microbenchmark. Start with a smoke run, then run a bounded local scale test with a configurable concurrency ramp, duration, event cap and safe disk limit. Target one million synthetic span events and 100 concurrent clients if resources permit. Define spans, traces and requests separately. Record hardware, software versions, payload distribution, warm-up, measured window, attempted and committed counts, duplicates, drops, errors and p50/p95/p99. Compare uninstrumented calls with enqueue overhead. Measure query performance on populated data.

| Proposed goal | Measurement |
| --- | --- |
| 1,000 persisted spans/s | Unique committed spans divided by measured ingestion time including drain |
| SDK p95 below 5 ms | Added synchronous enqueue time relative to baseline |
| Ingestion p95 below 100 ms | Client-observed response time for successful requests, with errors reported alongside |
| Dashboard query p95 below 500 ms | Fixed filter and dataset size, separate cold and warm runs |
| Zero persisted duplicates on retry | Reconcile submitted IDs against stored rows |

These are targets. Save raw results, exact commands and a short engineering report with actual numbers, constraints, bottlenecks, one measured optimisation and a same-workload comparison. If scale is limited, report the achieved workload. Do not extrapolate. ClickHouse and Kafka or Redpanda are optional optimisations only if profiling demonstrates a need. Keep the baseline runnable.

### Final acceptance run

Execute the complete test matrix after integrating all milestones. Repair regressions and rerun affected checks. Maintain an evidence table mapping each milestone to the actual commands, test names, results and artefact paths.

- [ ] Clean setup, migration, SDK wheel install, CLI help, API readiness, worker readiness and browser startup succeed with no paid credentials.
- [ ] Python lint, formatting, type checking, unit tests, real PostgreSQL and Redis integration tests, frontend lint, TypeScript checks, UI tests and production build pass. Report measured coverage and target at least 85% for critical application logic.
- [ ] Playwright completes first-run setup, project creation, trace inspection, evaluation, experiment comparison, prompt rollback, incident acknowledgement and safe replay. Exercise data isolation and narrow layouts.
- [ ] Run the complete developer story. Generate a failed order lookup, inspect its trace, create a synthetic case, evaluate two prompt versions, identify the failing case, demonstrate a failing CLI gate, fix the candidate and verify a passing gate.
- [ ] The three example applications populate real UI views. No sample chart is hard-coded into a live page. A viewer cannot mutate data. Secrets are absent from reports, screenshots, logs and client bundles.
- [ ] Restart the stack, confirm data persists, verify backup and restore on a disposable database and exercise a worker outage. Run the benchmark suite and record actual limitations.
- [ ] README includes a five-minute quickstart, tested URLs, demo walkthrough, troubleshooting and links to evidence. Document any skipped checks and remaining operational risks.

## Final response from the coding agent

Give one concise delivery report covering implemented features by milestone, how to start and open the product, how to run the demo and tests, verified counts and measurements, artefact locations and any blockers. Distinguish implemented, locally verified and externally unverified work. Never claim a public deployment, real users or live-provider results without evidence. If a required check remains blocked, mark that item incomplete and give the exact recovery command. Do not end by asking whether to begin another milestone.

