# Continuous integration

`.github/workflows/ci.yml` runs four jobs on pull requests and pushes to `main`. Each job has a timeout, and a newer run for the same ref cancels the older run. The workflow grants only `contents: read`; it uses no repository secrets and is safe to run for fork pull requests.

## Jobs

- **python** starts disposable PostgreSQL 17 and Redis 7.4 services, syncs the locked uv environment, runs Ruff, mypy, Alembic, the complete Python test suite with coverage, and checks that the committed web OpenAPI document matches the generated schema. API mypy is visible but temporarily non-blocking because the current codebase reports existing type errors; SDK and evaluator mypy remain blocking.
- **web** installs the npm lockfile with Node 24, then runs formatting, ESLint, TypeScript, Vitest, API type generation consistency, and the production build.
- **gate** starts the real API and Celery worker against local PostgreSQL and Redis, seeds synthetic data, and issues an ephemeral key scoped to `evaluations:run,prompts:read,traces:read`. The configured provider is `mock`, so evaluation uses deterministic local fixtures and makes no paid or external model calls. The `support-v2` candidate must pass; a second run with `support-v3` must return quality regression exit code 1. No credentials are read from GitHub settings.
- **e2e** installs Chromium and runs Playwright against its own disposable `tracepilot_e2e` database and Redis database 13. The suite uses synthetic data. Its browser traces are uploaded only when the job fails.

The workflow key is created by `scripts/ci/issue-ci-key.py`, masked before being written to the runner environment, and exists only in that job. Evaluation output is summary-only and the CLI writes sanitised `report.json` and `junit.xml` files.

## Exit codes and artifacts

The positive CLI gate expects exit code **0**. The weaker candidate check expects **1**, which means a configured quality threshold failed. CLI exit code **2** means invalid configuration, missing evidence, unavailable infrastructure, authentication failure, or another inability to make a valid decision; it fails either check. Other job command failures also fail CI.

- `python-coverage`: `coverage.xml`
- `offline-evaluation-reports`: sanitised `report.json` and `junit.xml`
- `playwright-report`: Playwright HTML report, uploaded on E2E failure only

## Reproduce locally

Run commands from the repository root. First start local PostgreSQL and Redis using the project's normal development setup, then set these disposable CI-equivalent values.

PowerShell:

```powershell
$env:POSTGRES_USER = "tracepilot"
$env:POSTGRES_PASSWORD = "ci-only-password"
$env:POSTGRES_DB = "tracepilot_test"
$env:TRACEPILOT_DB_HOST = "127.0.0.1"
$env:TRACEPILOT_DB_PORT = "5432"
$env:TEST_DATABASE_URL = "postgresql+psycopg://tracepilot:ci-only-password@127.0.0.1:5432/tracepilot_test"
$env:REDIS_URL = "redis://127.0.0.1:6379/15"
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy src/tracepilot src/tracepilot_eval
uv run mypy src/tracepilot_api # currently reports baseline errors
uv run alembic upgrade head
uv run pytest tests -q --cov=src --cov-report=xml --cov-report=term
uv run python -m tracepilot_api.openapi --output "$env:TEMP/openapi.json"
Compare-Object (Get-Content apps/web/openapi.json) (Get-Content "$env:TEMP/openapi.json")
```

POSIX shell:

```sh
export POSTGRES_USER=tracepilot POSTGRES_PASSWORD=ci-only-password POSTGRES_DB=tracepilot_test
export TRACEPILOT_DB_HOST=127.0.0.1 TRACEPILOT_DB_PORT=5432
export TEST_DATABASE_URL=postgresql+psycopg://tracepilot:ci-only-password@127.0.0.1:5432/tracepilot_test
export REDIS_URL=redis://127.0.0.1:6379/15
uv sync --locked
uv run ruff check . && uv run ruff format --check .
uv run mypy src/tracepilot src/tracepilot_eval
uv run mypy src/tracepilot_api # currently reports baseline errors
uv run alembic upgrade head
uv run pytest tests -q --cov=src --cov-report=xml --cov-report=term
uv run python -m tracepilot_api.openapi --output /tmp/openapi.json
diff -u apps/web/openapi.json /tmp/openapi.json
```

To reproduce **web**, run `npm ci`, then `npm run format:check`, `npm run lint`, `npm run typecheck`, `npm run test`, `npm run check:api`, and `npm run build` in `apps/web` (same commands in PowerShell or POSIX).

To reproduce **gate**, use a fresh disposable database named `tracepilot` and Redis database 0, set `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `TRACEPILOT_DB_HOST`, `TRACEPILOT_DB_PORT`, and `REDIS_URL` as above (with DB `tracepilot` and Redis `/0`), then run:

```text
uv sync --locked
uv run alembic upgrade head
uv run python -m tracepilot_api.seed
```

In one terminal start `uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port 8000` and `uv run celery -A tracepilot_api.worker worker --pool=solo`. Confirm both API readiness (`/health/ready`) and `uv run python -m tracepilot_api.worker_health`. For a local key, use the admin command `uv run python -m tracepilot_api.admin create-key --project-id <synthetic-demo-project-uuid> --scopes evaluations:run,prompts:read,traces:read`; find the UUID with `uv run python -m tracepilot_api.admin list-projects` and copy the one named `Synthetic demo`. The CLI displays the one-time plaintext key, so keep it in the local environment only. Set `TRACEPILOT_API_URL=http://127.0.0.1:8000` and `TRACEPILOT_API_KEY`, then run `uv run tracepilot evaluate --config tracepilot.yaml.example --output reports --timeout 900`. Change `candidate` to `support-v3` in a temporary copy of the config and confirm it exits 1. Do not use a production database for this exercise.

To reproduce **e2e**, use a disposable PostgreSQL service with the CI-only password and Redis on port 6379, export `POSTGRES_USER=tracepilot`, `POSTGRES_PASSWORD=ci-only-password`, `POSTGRES_DB=tracepilot`, `TRACEPILOT_DB_HOST=127.0.0.1`, `TRACEPILOT_DB_PORT=5432`, `E2E_API_PORT=8010`, and `E2E_WEB_PORT=3010`. From `apps/web`, run `uv sync --locked`, `npm ci`, `npx playwright install --with-deps chromium`, `npm run build`, and `npm run e2e`. Playwright creates and resets only the database named `tracepilot_e2e`; keep it disposable.
