# Local operations

Run these commands from the repository root. The scripts keep PostgreSQL and Redis named volumes; none of the normal commands deletes a volume.

## Windows PowerShell

```powershell
./scripts/setup.ps1
./scripts/seed.ps1
./scripts/start.ps1
./scripts/smoke.ps1
./scripts/validate.ps1
./scripts/validate.ps1 -SkipE2E
./scripts/shutdown.ps1             # stop containers; data remains
./scripts/shutdown.ps1 -Remove     # remove containers/network; volumes remain
```

`setup.ps1` checks uv, Docker, and npm, verifies that Docker is running, creates `.env` only when absent with a random local PostgreSQL password, installs locked Python and npm dependencies, starts PostgreSQL and Redis, and applies migrations. It never prints the generated password. `seed.ps1` creates the idempotent synthetic data implemented by `tracepilot_api.seed`. `start.ps1` builds and starts the complete Compose stack. `smoke.ps1` checks API liveness/readiness, the web login, a worker, and a real support demo ingest/read; it creates a throwaway project key, does not print it, and revokes it afterward. `validate.ps1` prints a step summary; mypy for `tracepilot_api` is reported as a non-blocking warning. Use `-SkipE2E` to omit Playwright.

Expected start URLs are `http://127.0.0.1:3000/` and `http://127.0.0.1:8000/docs`. Setup/start respect `TRACEPILOT_WEB_PORT` and `TRACEPILOT_API_PORT` from `.env`; smoke accepts `-WebPort` and `-ApiPort`. The running Compose stack binds published ports to loopback.

## macOS and Linux

The stdlib-only equivalent is:

```text
uv run python scripts/tasks.py setup
uv run python scripts/tasks.py seed
uv run python scripts/tasks.py start
uv run python scripts/tasks.py smoke [--api-port 8000] [--web-port 3000]
uv run python scripts/tasks.py validate [--skip-e2e]
uv run python scripts/tasks.py shutdown [--remove]
```

Use `--dry-run` on setup, seed, start, validate, or shutdown to inspect the planned native argument arrays without executing them. Setup preserves an existing `.env`; the generated file receives owner-only permissions where the platform supports them. Shutdown uses `docker compose stop`, or `docker compose down` with `--remove`; both preserve named volumes.

## Backup and restore

Use PostgreSQL's custom archive format. The password is read inside the container from its environment and is not placed in command output:

```powershell
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/tracepilot.dump'
docker compose cp db:/tmp/tracepilot.dump ./tracepilot.dump
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" tracepilot_restore_check'
docker compose cp ./tracepilot.dump db:/tmp/tracepilot.dump
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d tracepilot_restore_check --no-owner /tmp/tracepilot.dump'
docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d tracepilot_restore_check -c "SELECT count(*) FROM projects;"'
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" tracepilot_restore_check'
```

The restore check database is disposable and is separate from the application database. Confirm the row count before dropping only that explicitly named check database. To restore into the configured application database during a recovery window, first stop application writers, then use `pg_restore --clean --if-exists` only against the intended database; validate the archive and backup location before running a destructive restore. Store backups outside the repository and protect them as sensitive project data.

## Upgrade

Back up first, update the checked-out release, then rebuild. Compose runs the migration service before API and worker startup:

```powershell
docker compose up --build -d --wait
docker compose ps
docker compose logs --tail 100 migrate api worker web
```

The operation is repeatable; it does not reset volumes. For a rollback, stop the stack and restore a compatible backup according to the release's migration notes.

## Troubleshooting

- **Port already in use:** set `TRACEPILOT_API_PORT` or `TRACEPILOT_WEB_PORT` in `.env`, then rerun `scripts/start.ps1`. For a host-run smoke check, pass the matching ports.
- **Docker not running:** start Docker Desktop/Engine and confirm `docker info` succeeds, then rerun setup or start.
- **Readiness returns 503:** inspect `docker compose logs migrate api`; migrations may be pending or failed. Run `docker compose up --build -d --wait` to retry the migration dependency chain.
- **Worker is not ready:** inspect `docker compose logs worker redis`, confirm Redis is healthy with `docker compose ps`, and retry `scripts/smoke.ps1` after the worker has started.
- **CSRF or origin errors from another host/port:** add the exact browser origin to `TRACEPILOT_ALLOWED_ORIGINS` in the API environment. Keep local origins explicit; do not use a wildcard.

For deployment boundaries and Compose service details, see [deployment.md](deployment.md).
