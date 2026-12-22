# Progress ledger

Work is delegated to Codex agents through gaffer task briefs (`.gaffer/tasks/*.md`, local only); every result below was re-verified by running the commands listed. "Verified" means a command was run on this machine and its output observed.

## Status by milestone (updated 2026-12-22 06:00 UTC)

| Milestone | State | Evidence |
| --- | --- | --- |
| 1. Trace end to end | Done, verified | Demo exit 0 on port 8010; integration tests on real PostgreSQL |
| 2. Trace explorer | Done, verified | 29 API tests; Playwright: filters, span deep link, tied-timestamp pagination, project isolation, no key in page/JS; `docs/screenshots/m2-*.png` |
| 3. Accounts, analytics | Done, verified | Identity API (sessions, CSRF, origins, rate limits, roles, invitations, scoped keys, audit) + pricing/analytics API: 250 Python tests; web: setup/login/invite/settings/overview/models/costs; Playwright 2 specs green; `docs/screenshots/m3-*.png` |
| 4. Datasets, evaluation | Done, verified | 530 synthetic cases; evaluator registry + simulated judge + agreement; datasets/snapshots API; Celery runs with recovery, idempotent results, retries, semaphores, cancellation, SSE (real worker in tests); web datasets/runs/review; Playwright spec 03 green; `docs/screenshots/m4-*.png` |
| 5. Prompts, experiments, CI | Done, verified | Prompts (immutable versions, diff, labels, rollback), experiments (preview, frozen manifest, comparison, CSV/JSON, reruns), atomic budget reservations; real 3,000-configuration run in tests; CLI gate exit codes 0/1/2; web prompts/experiments/compare (Playwright spec 04 green); GitHub Actions workflow (actionlint clean) |
| 6. Instrumentation, incidents, replay | SDK batching/retry/sampling/OTel allowlist done; 3 example apps done; server batch/OTLP brief ready; incidents/replay queued | `examples/README.md` |
| 7. Release, benchmarks | In progress: Terraform validated; benchmark tooling (no numbers yet); Docker images + compose (build verified); monitoring profile (promtool-validated); operations scripts; mypy clean for SDK/eval | `infrastructure/`, `benchmarks/`, `scripts/` |

Git: pushed to https://github.com/mokkshchoudhary/TracePilot (`main`), latest `6e27eeb`.
## Milestone 1

### Completed requirements

- [x] Fresh PostgreSQL schema via Alembic migrations; readiness checks the current schema.
- [x] Demo retrieves both trees from the API (verified manually: `support.request ok 410.2 ms`, `orders.lookup error TimeoutError`, exit 0).
- [x] Concurrent async calls and exceptions leave no parent context; sync return values preserved (unit tests).
- [x] Stopped API, timeout or full queue do not change application results (unit + integration tests, separate from the demo verifier).
- [x] Duplicate requests, concurrent retries (live uvicorn, 8 threads) and changed payloads → 201/200/409 without duplicate rows.
- [x] Invalid trees, negative durations, oversized (incl. chunked) bodies, unknown fields and invalid counts leave no partial records.
- [x] Project isolation incl. same trace ID in two projects; revoked keys fail on read and write.
- [x] Unique secret passed as argument and exception message absent from payloads, API responses and captured logs (`tests/integration/test_sdk_e2e.py`).
- [x] Unit tests offline; integration tests on real PostgreSQL (`tracepilot_test`, guarded by name).
- [x] README with architecture diagram, exact commands, limitations, labelled sample tree.

### Commands run + actual results

- `uv run pytest tests -q` → 31 passed (M1 close); later 140 passed after M2 API, eval library and SDK work.
- `uv run ruff check .` → All checks passed. `uv run ruff format --check .` → clean after excluding the user-provided `AGENTS.md` (ruff now formats Markdown; that file must not be edited).
- `uv run python examples/support_demo.py` (port 8010) → both trees printed, exit 0.

### Blockers

- None. Ports 8000/3000 are occupied by unrelated software on this machine, so local verification uses 8010 (API) and 3010 (web); defaults stay 8000/3000.

## Next unfinished action

Merge M4 runs/Celery API, then M4 web + M5 API in parallel; then M6 server (batch/OTLP, alerts/incidents, replay/snapshots/retention) and M7 operations, benchmarks, docs.
