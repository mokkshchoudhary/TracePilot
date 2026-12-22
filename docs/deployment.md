# Local self-hosted deployment

This Compose deployment runs TracePilot on the local machine. Published application and data ports bind to `127.0.0.1`; it is not configured for public exposure or TLS termination.

## Prerequisites

- Docker Desktop or Docker Engine with the Compose v2 plugin
- Enough disk space to build the Python and Next.js images
- A local `.env` file based on `.env.example`

From the repository root, create `.env` only if it does not already exist, then set a private database password:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Compose requires `POSTGRES_PASSWORD`. The initial database user and database default to `tracepilot`. PostgreSQL and Redis keep their state in the named `pgdata` and `redisdata` volumes.

## Start

After configuring `.env`, build and start the complete local stack:

```powershell
docker compose up --build -d --wait
```

The one-shot `migrate` service waits for healthy PostgreSQL and runs `alembic upgrade head`. The API and worker wait for that migration to finish and for Redis to become healthy; the web app waits for the API readiness check.

Open the web app at <http://127.0.0.1:3000>. The API docs are at <http://127.0.0.1:8000/docs>.

## Configuration and ports

Set `POSTGRES_PASSWORD` in `.env` before the first database start. The Compose file also reads `POSTGRES_USER` and `POSTGRES_DB`, defaulting to `tracepilot` if omitted. Existing developer setup commands remain available: `docker compose up -d --wait db` and `docker compose up -d --wait redis` start only the named service requested.

The published ports default to loopback port 8000 for the API, 3000 for web, 5432 for PostgreSQL, and 6379 for Redis. To move the API or web port, set `TRACEPILOT_API_PORT` or `TRACEPILOT_WEB_PORT` in `.env`. For example, `TRACEPILOT_WEB_PORT=3100` publishes web on <http://127.0.0.1:3100>; the allowed browser origins follow that setting. To change database or Redis host ports, set `TRACEPILOT_DB_PORT` or `TRACEPILOT_REDIS_PORT`.

## Stop, restart, and upgrade

Stop the containers while retaining data:

```powershell
docker compose stop
```

Start them again with the existing volumes:

```powershell
docker compose up -d --wait
```

`docker compose down` also removes containers and the Compose network but keeps named volumes. Do not add `-v` when you want to preserve database data.

After updating the working tree, rebuild and restart the application images; the migration service runs automatically before API and worker startup:

```powershell
docker compose up --build -d --wait
```

Inspect service status and logs with:

```powershell
docker compose ps
docker compose logs --tail 100 api web worker migrate
```

## Isolated verification stack

Use a separate env file with a distinct project database name, ports, and password. Keep it outside tracked files if it contains secrets. The Compose project name isolates container and volume names:

```powershell
docker compose -p tracepilot-verify --env-file .env.verify up --build -d --wait
```

Stop that stack without deleting its data using the same `-p` and `--env-file` options with `stop` or `down`.

## Scope and limitations

This is a local self-hosted configuration. It does not configure TLS certificates, a reverse proxy, public DNS, firewall rules, or safe public exposure. Keep it on a trusted local machine; do not publish these ports to the internet.
