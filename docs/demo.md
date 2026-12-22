# Local read-only demo

The local demo uses the same TracePilot services and PostgreSQL database as the private development setup. All content is synthetic. No credentials are created or printed by the demo seed.

## Run it

Configure the local database password in `.env` as described in the main README, then start the compose stack with the override:

```powershell
docker compose -f compose.yaml -f compose.demo.yaml up --build -d --wait
```

Open `http://127.0.0.1:3000`, choose **Explore the read-only demo**, and browse the seeded workspace. The seed is idempotent and creates synthetic projects in **Synthetic demo organization**, with a viewer account used only for demo sessions.

## Contents and limits

The seed includes synthetic traces across environments, sessions, evaluation datasets, a finished evaluation run with results, prompt versions and labels, a finished experiment, and an alert rule with a resolved incident. Demo mode blocks every API mutation with `demo_read_only`, including trace ingestion and changes attempted outside the web interface. First-run setup is disabled. Read endpoints and event streams continue to work. A demo session can only resolve projects marked as demo, regardless of membership.

Private development mode remains the default (`TRACEPILOT_MODE=private`) and retains the normal writable account and project behavior. The demo mode is local and read-only so the seeded data stays fixed. It is not a hosted service or a production account mode. All displayed data is synthetic and must not be interpreted as actual customer traffic or measured product usage.

Stop services without deleting stored data with `docker compose -f compose.yaml -f compose.demo.yaml stop`.
