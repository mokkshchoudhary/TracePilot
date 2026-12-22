# Decisions

Consequential technical choices, newest last.

| # | Date (UTC) | Decision | Why |
| --- | --- | --- | --- |
| 1 | 2026-12-22 | Python 3.12 (pinned in `.python-version`), uv with committed `uv.lock`, hatchling build. | AGENTS.md requires 3.11+; 3.12 is installed locally and supported by every dependency. |
| 2 | 2026-12-22 | One root Python project. `project.dependencies` holds only `httpx` (SDK + CLI); server deps live in the default `server` dependency group. | `uv sync --locked` installs everything for development, while the published wheel metadata keeps the SDK/CLI free of FastAPI, Celery and database packages. |
| 3 | 2026-12-22 | Database URL is assembled from `POSTGRES_*` / `TRACEPILOT_DB_*` variables unless `DATABASE_URL` is set. | The operator sets one password in `.env`; Compose and the API read the same value. |
| 4 | 2026-12-22 | Trace primary key `(project_id, trace_id)`; span primary key `(project_id, trace_id, span_id)` with a composite FK to traces. | Same trace ID may exist in two projects; every cross-table relation stays project-scoped. |
| 5 | 2026-12-22 | API keys are `tp_` + 256-bit URL-safe random strings; only SHA-256 digests are stored. | High-entropy keys make a fast digest safe; no plaintext at rest. |
| 6 | 2026-12-22 | Idempotency via SHA-256 of a canonical payload (sorted keys, spans sorted by ID, UTC microsecond timestamps) plus `INSERT … ON CONFLICT DO NOTHING`. | PostgreSQL's unique constraint resolves concurrent retries; the digest distinguishes retries (200) from conflicting reuse (409). |
| 7 | 2026-12-22 | Web: Next.js 16 App Router, React 19, Tailwind 4, ECharts 6, Vitest + Testing Library, Playwright, `openapi-typescript` for API types. | Current maintained releases, pinned via `apps/web/package-lock.json`. |
| 8 | 2026-12-22 | Default API port stays 8000 as documented; any port can be chosen with `--port` and `TRACEPILOT_API_URL`. | The developer machine used for verification had 8000/3000 occupied, so local verification ran on 8010/3010. |
