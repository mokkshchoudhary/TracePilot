# TracePilot web

The Next.js dashboard uses the FastAPI account session. The browser never receives project keys or the `tp_session` cookie; writes include the readable `tp_csrf` token. `tp_project` stores only the selected project UUID.

## Local development

From this directory, run `npm ci`, then `npm run dev -- --port 3010`. Run the API from the repository root with `TRACEPILOT_ALLOWED_ORIGINS=http://127.0.0.1:3010` and port 8010. On a fresh database open `http://127.0.0.1:3010/setup` to create the first owner. Later visits use `/login`.

## Browser tests

`npm run e2e` connects to local PostgreSQL, creates a dedicated `tracepilot_e2e` database, drops and recreates only that explicitly named database, applies migrations, and seeds synthetic demo traces. The API and web test servers use ports 8010 and 3010. The runner does not start or stop PostgreSQL and does not read `.tracepilot/dev-projects.json` or use project API keys.

The E2E database name is hard-coded and guarded in `e2e/global-setup.ts`; do not change it to a development or production database. `POSTGRES_USER` and `POSTGRES_PASSWORD` must be configured as for the repository Compose database.

Run frontend checks with `npm run format`, `npm run test`, `npm run lint`, `npm run typecheck`, `npm run check:api`, `npm run build`, then `npm run e2e`.
