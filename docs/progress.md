# Progress ledger

Work is delegated to Codex agents through gaffer task briefs (`.gaffer/tasks/*.md`, local only); every result below was re-verified by running the commands listed. "Verified" means a command was run on this machine and its output observed.

## Status by milestone (2026-12-22)

| Milestone | State | Evidence |
| --- | --- | --- |
| 1. Trace end to end | Done, verified | Demo exit 0 against live API on port 8010; `uv run pytest tests -q` 31 passed at M1 close |
| 2. Trace explorer | API done + verified (filters, tied-timestamp cursors, sessions, seed: 29 API tests). Web built (vitest/lint/typecheck/build pass); 3 Playwright specs being fixed | `.gaffer/logs/m2-*.verdict.txt` |
| 3. Accounts, analytics | Auth API in progress (isolated checkout `g:\TracePilot-m3`, merged back when green); analytics API + web queued | |
| 4. Datasets, evaluation | Evaluation library done: 530 synthetic cases (seed 20261222), 14 evaluators, judge rubrics, simulated judge, agreement maths, mock provider: 74 tests. Dataset + runs API queued | `datasets/synthetic/MANIFEST.json` |
| 5. Prompts, experiments, CI | Queued | |
| 6. Instrumentation, incidents, replay | SDK batching/retry/sampling/OTel allowlist done (27 SDK tests); 3 example apps + integrations done (35 tests); live-capable adapters in progress; server batch/OTLP brief written | |
| 7. Release, benchmarks | Terraform example validated (`terraform fmt/init/validate` in Docker); benchmark tooling done (10 tests, no measured numbers yet) | `infrastructure/terraform`, `benchmarks/` |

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

Fix the 3 failing M2 Playwright specs (`m2-web-fix`), merge M3 auth API from the isolated checkout, then M3 analytics API + M3 web.
