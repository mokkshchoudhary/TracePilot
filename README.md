# TracePilot

TracePilot is a local developer tool for capturing metadata-only traces from AI applications and inspecting them after a slow or failed request. Milestone 1 provides the Python SDK, authenticated FastAPI ingestion and read APIs, PostgreSQL persistence, and a terminal demo; it is an early local development release.

```text
Python app → SDK → FastAPI → PostgreSQL
                         ↑
              read API → terminal tree
```

## Prerequisites

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/)
- Docker Desktop (for local PostgreSQL)
- Windows PowerShell works for all commands below; Bash and Make are not required.

## Run the demo

Terminal 1, from the repository root:

```powershell
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Edit `.env` and replace `POSTGRES_PASSWORD=change-me-local-only` with a local password. Compose reads this file when it first creates the database.

```powershell
docker compose up -d --wait db
uv run alembic upgrade head
uv run python -m tracepilot_api.admin create-project --name demo
uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port 8000
```

Copy the printed project key privately; it is shown once. The interactive API docs are at <http://127.0.0.1:8000/docs>.

Terminal 2:

```powershell
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000"
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
uv run python examples/support_demo.py
```

The demo runs a successful order lookup and a controlled timeout, flushes traces, reads both back from the API, and prints their trees. Its example data is synthetic. To use another API port, start Uvicorn with `--port 8010` and set `$env:TRACEPILOT_API_URL = "http://127.0.0.1:8010"`. To change the database port, set `TRACEPILOT_DB_PORT` in `.env` and update Compose's published port to match.

## Project keys

`create-project` creates a project and initial key. For later keys use `uv run python -m tracepilot_api.admin create-key --project-id <id>`. List metadata with `list-keys --project-id <id>` and revoke with `revoke-key --key-id <id>`. Only the digest is stored; listing never reveals key material. Remove a shell key after use with `Remove-Item Env:TRACEPILOT_API_KEY`.

## Checks and persistence

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pytest tests/unit -q
uv run pytest tests/integration -q
```

Unit tests run offline. Integration tests need PostgreSQL and use the disposable `tracepilot_test` database; the fixture refuses a database name that does not end in `_test` or matches the configured development database. The readiness migration test uses and removes `tracepilot_ready_test` with the same suffix guard.

Stop PostgreSQL with `docker compose stop`. Restart with `docker compose up -d --wait db`; the named volume retains data. Do not use `docker compose down -v` for normal shutdown. To stop the API, press Ctrl+C in Terminal 1.

## Privacy and SDK delivery

Use static operation names such as `orders.lookup`; callers must not put personal data in span names. The SDK records timing, status, operation kind, optional model name and token counts, and a safe exception type. It never collects function arguments, return values, prompts, model input/output, headers, exception messages, or stack traces. Keep exception type names static and free of user data.

Export is best effort. Completed traces enter a bounded in-memory queue and a background sender uses HTTP timeouts. Queue overflow or export failures do not change application results. Call `client.flush(timeout)` to wait a bounded time, `client.shutdown(timeout)` to stop the sender, and `client.stats()` to inspect safe counters including dropped spans and traces. A process crash can lose queued traces.

## Example output (synthetic; your durations will differ)

```text
support.request  ok     452.1 ms
  orders.lookup  ok      50.2 ms
  reply.generate ok     370.0 ms  mock-support-v1  148 tokens

support.request  error   21.4 ms
  orders.lookup  error   20.1 ms  TimeoutError
```

## Known limitations

- The API accepts the custom JSON trace endpoint only; OTLP is not implemented.
- There is no browser dashboard yet.
- Ingestion accepts one complete trace per request.
- The exporter is best effort and does not persist its queue locally.
