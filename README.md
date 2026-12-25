# TracePilot

[![CI](https://github.com/mokkshchoudhary/TracePilot/actions/workflows/ci.yml/badge.svg)](https://github.com/mokkshchoudhary/TracePilot/actions/workflows/ci.yml)

TracePilot is a local, self-hostable developer workspace for tracing and evaluating AI applications: inspect a slow or failed request, turn it into a sanitised test case, compare prompt versions, and run a CI quality gate. The included examples and seeded workspace use synthetic data. The default demo works offline and needs no LLM account, cloud credentials, or GPU.

![Overview dashboard with request, latency, cost and quality metrics](docs/screenshots/readme-overview.png)

| Find the span that failed | See which cases a prompt change broke |
| --- | --- |
| ![Trace waterfall with a failed order lookup selected](docs/screenshots/readme-trace.png) | ![Side-by-side comparison of two prompt versions](docs/screenshots/readme-comparison.png) |

Screenshots show the [read-only demo](docs/demo.md), which contains synthetic data only.

The demo uses a simulated model. In a [run on a real local model](docs/real-model-comparison.md) (`qwen2.5:1.5b`, 210 synthetic cases), the gate failed a weaker prompt: task completion fell from 86% to 58%.

## Architecture

```text
Python application -> SDK / OpenTelemetry -> API (FastAPI) -> PostgreSQL
Web browser -> Next.js same-origin proxy -> API (session forwarded)
CLI / CI -> API -> durable job records (PostgreSQL) -> Redis -> Celery worker
Celery worker -> evaluators / model adapters -> PostgreSQL results -> dashboard
Scheduler -> alerts, retention and staged OTLP finalisation -> PostgreSQL
Prometheus <- API metrics -> Grafana (optional Compose monitoring profile)
```

PostgreSQL is the source of truth; Redis brokers background work. The Compose stack runs API, web, worker, scheduler, PostgreSQL, Redis and a one-shot migration service. Prometheus and Grafana are optional.

## Five-minute local quickstart

Prerequisites: Docker with Compose v2, `uv`, Node/npm for setup, and a current PowerShell (or POSIX shell). From the repository root:

```powershell
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` and change only `POSTGRES_PASSWORD` to a private local password. Do not overwrite an existing `.env`. Start the complete stack; Compose runs the migration once before API and worker startup:

```powershell
docker compose up --build -d --wait
# Equivalent setup/start helpers: ./scripts/setup.ps1; ./scripts/start.ps1
```

Open <http://127.0.0.1:3000> and complete **first-run setup** to create the owner account and organisation. Then seed synthetic development data and open the API reference:

```powershell
uv run python -m tracepilot_api.seed
# Or: ./scripts/seed.ps1
```

Web: <http://127.0.0.1:3000> · API docs: <http://127.0.0.1:8000/docs> · OpenAPI JSON: <http://127.0.0.1:8000/openapi.json>.

On macOS/Linux, equivalent commands are `uv sync --locked`, `test -f .env || cp .env.example .env` (then edit `POSTGRES_PASSWORD`), `docker compose up --build -d --wait`, and `uv run python -m tracepilot_api.seed`. The cross-platform operations wrapper is `uv run python scripts/tasks.py setup`, then `uv run python scripts/tasks.py seed` and `uv run python scripts/tasks.py start`.

### Ports

Compose publishes services on loopback. Change `TRACEPILOT_API_PORT` and/or `TRACEPILOT_WEB_PORT` in `.env` if host ports are busy. Compose builds `TRACEPILOT_ALLOWED_ORIGINS` from the configured web port for `127.0.0.1` and `localhost`; if you use a different hostname or origin, set `TRACEPILOT_ALLOWED_ORIGINS` in the API environment to the exact browser origin(s), comma-separated. The browser uses the internal Compose API URL, so the external API port does not need to be placed in browser code. See [deployment](docs/deployment.md).

## Developer workflow (host processes)

The host workflow is useful for changing Python or web code. Configure `.env` as above, then in PowerShell:

```powershell
uv sync --locked
docker compose up -d --wait db redis
uv run alembic upgrade head
uv run python -m tracepilot_api.admin create-project --name demo
uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port 8000
```

The admin command prints the project key once. In a second terminal, paste it at the secure prompt and run the Milestone 1 support demo:

```powershell
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000"
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
uv run python examples/support_demo.py
Remove-Item Env:TRACEPILOT_API_KEY
```

For background evaluations, run `uv run celery -A tracepilot_api.worker worker --loglevel=info --concurrency=2` in another terminal. On Windows use `uv run celery -A tracepilot_api.worker worker --loglevel=info --pool=solo`. Run the scheduler in another terminal with `uv run python -m tracepilot_api.scheduler`. Run the web development server with `npm --prefix apps/web run dev -- --hostname 127.0.0.1 --port 3000`. Host processes read the same `.env`; change `TRACEPILOT_API_URL` if Uvicorn uses another port. The support demo writes and reads through the authenticated API and prints both persisted trees.

## Demo walkthrough and read-only mode

The [offline walkthrough](docs/walkthrough.md) describes inspecting the synthetic failed order lookup, creating a synthetic case, comparing prompt versions, and checking a CLI gate. The [read-only demo guide](docs/demo.md) starts the seeded demo with `compose.demo.yaml`; demo mode blocks API mutations server-side and keeps demo sessions scoped to demo projects. The default private development mode remains writable. All demo traces, cases, prompts, and results are synthetic examples, not customer traffic or measured usage.

## Feature tour

- **Milestones 1–2: traces and sessions.** Metadata-only tracing, filters, trace details, waterfall, and session views. Start at [SDK quickstart](docs/sdk.md) and [screenshots](docs/screenshots/).
- **Milestone 3: accounts, roles, keys, analytics, and costs.** First-run owner setup, organisations, project selection, scoped project keys, overview/model/cost views, and fictional mock pricing. See [API and auth](docs/api.md) and [decisions](docs/decisions.md).
- **Milestone 4: datasets, evaluations, and human review.** Versioned evaluators, frozen snapshots, Celery-backed runs, simulated judge labels, and review workflow. See [evaluation](docs/evaluation.md).
- **Milestone 5: prompts, experiments, CLI gate, and CI.** Immutable prompt versions and labels, comparisons, budget reservations, CLI reports, and offline GitHub Actions checks. See [CLI](docs/cli.md) and [CI](docs/ci.md).
- **Milestone 6: OTLP, batching, examples, and adapters.** SDK batching and optional OTel export; batch and OTLP/HTTP protobuf ingestion; deterministic mock and local-fixture adapters; three traced applications plus the support demo. See [SDK](docs/sdk.md) and [examples](examples/README.md).
- **Alerts and incidents.** Rules, notifications, incident history, scheduler evaluation, and recovery. See [operations](docs/operations.md) and [API](docs/api.md).
- **Replay, snapshots, and retention.** Safe synthetic replay, policy-gated encrypted snapshots, and scheduled expiry. See [data retention](docs/data-retention.md).
- **Monitoring.** Optional local Prometheus and provisioned Grafana profile. See [monitoring](docs/monitoring.md).
- **Packaging and deployment.** Local Compose release, scripts, upgrades, and recovery guidance: [deployment](docs/deployment.md), [operations](docs/operations.md), and [backup and restore](docs/backup-restore.md).
- **Benchmarks.** Workload definitions and results are in [benchmarks](benchmarks/README.md) and [`benchmarks/results/`](benchmarks/results/). Measured numbers live only in result files; targets are not measurements.
- **Terraform example.** Optional AWS example in [infrastructure/terraform](infrastructure/terraform/README.md): not applied; no live deployment.

## Testing and validation

The unit suite runs offline. Integration tests use the separate disposable `tracepilot_test` PostgreSQL database and Redis DB 15; fixtures guard against a development database name. Web Vitest and Playwright use their own commands. Playwright starts services on API port 8010 and web port 3010, uses Redis DB 13, and explicitly resets only `tracepilot_e2e` after verifying that exact database name. Ensure PostgreSQL and Redis are available before running integration or browser tests.

```powershell
uv run ruff check .
uv run ruff format --check .
uv run mypy src/tracepilot src/tracepilot_eval src/tracepilot_api
uv run pytest tests/unit -q
uv run pytest tests/integration -q
npm --prefix apps/web run format:check
npm --prefix apps/web run lint
npm --prefix apps/web run typecheck
npm --prefix apps/web run test
npm --prefix apps/web run check:api
npm --prefix apps/web run build
npm --prefix apps/web run e2e
./scripts/validate.ps1
```

`scripts/validate.ps1 -SkipE2E` runs the same validation sequence without Playwright. The CI workflow is documented in [ci.md](docs/ci.md). Coverage and benchmark measurements should be read from the generated command output and linked evidence, not inferred from targets.

## Privacy and security

Normal ingestion is metadata-only. TracePilot does not collect function arguments or results, prompts, model input/output, tool arguments/results, request headers, exception messages, or stack traces. Use short static operation names and treat model names and token counts as potentially sensitive metadata. Project API keys are high-entropy bearer credentials; only SHA-256 digests are stored, and plaintext is shown once. Browser sessions are server-side with HttpOnly cookies; mutating requests require CSRF protection and exact allowed origins. Project keys use explicit scopes and project ownership is checked server-side. Snapshot content is separate, disabled by default, redacted and encrypted with AES-GCM when configured. Live-capable providers are disabled by default; included demos use deterministic local fixtures. See [architecture](docs/architecture.md) and [data retention](docs/data-retention.md).

## Troubleshooting

If a port is occupied, change the corresponding `TRACEPILOT_*_PORT` value and update the browser origin when needed. If API readiness fails, inspect `docker compose logs migrate api`; if worker-backed jobs stall, inspect `docker compose logs worker redis`. Docker must be running for Compose operations. More recovery steps are in [operations.md](docs/operations.md).

## Evidence and known limitations

The [progress ledger](docs/progress.md) records repository verification evidence; [screenshots](docs/screenshots/) show synthetic UI states. Benchmark measurements are linked above and are distinct from synthetic data and proposed targets. See [known limitations](docs/limitations.md) for release boundaries and unverified areas.

## License

[MIT](LICENSE)
