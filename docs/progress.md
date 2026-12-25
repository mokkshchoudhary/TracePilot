# Progress ledger

Work was delegated to Codex agents through gaffer task briefs (local, untracked `.gaffer/`). Every result below was re-verified on this machine by running the listed command and reading its output. "Verified" means locally verified. Nothing here was deployed publicly, and no paid or live model provider was used.

Machine: AMD Ryzen 7 5800H (8C/16T), 32 GB RAM, Windows 11, Docker Desktop 29.9, Python 3.12 (uv), Node 24. Ports 8000/3000 were occupied by unrelated software, so host verification used 8010/3010 (API/web, the Playwright defaults). The isolated Compose verification used 8020/3020.

## Status

All seven milestones are implemented and locally verified. The open items are listed under "Not verified / limitations" below.

## Evidence table

| Milestone | Commands (run 2026-12-22) | Result | Artefacts / tests |
| --- | --- | --- | --- |
| 1. Trace end to end | `uv run python examples/support_demo.py` against host API and against the clean Compose stack | Both trees printed, exit 0 | `tests/integration/test_traces.py`, `test_sdk_e2e.py`, `test_database_lifecycle.py`; `artifacts/acceptance/stack-smoke.txt` |
| 2. Trace explorer | `npm --prefix apps/web run e2e` (spec 01) | Filters, span deep link survives reload, tied-timestamp cursor paging (no duplicates or gaps), project isolation, no key in HTML/JS | `apps/web/e2e/01-identity-explorer.spec.ts`; `docs/screenshots/m2-*.png` |
| 3. Accounts, analytics | Python suite + Playwright specs 01-02 | Setup, sessions, CSRF/origin, rate limit, roles, invitations, scoped keys, audit; Decimal pricing with interval exclusion; overview/timeseries/models/costs | `tests/integration/test_identity.py`, `test_analytics_pricing.py`; `docs/screenshots/m3-*.png` |
| 4. Datasets, evaluation | Python suite (real Celery worker + Redis) + spec 03 | 530 synthetic cases (seed 20261222); smoke run with exact scores, redelivery without duplicate results, recovery, cancel/retry, SSE; human review + agreement | `tests/integration/test_runs.py`, `test_datasets.py`, `tests/unit/eval/*`; `datasets/synthetic/MANIFEST.json`; `docs/screenshots/m4-*.png` |
| 5. Prompts, experiments, CI | Python suite incl. `test_slow_three_thousand_real_worker_items` (2 prompts x 3 mock models x 500 cases = 3,000 run items through the worker); `tracepilot evaluate` gates; spec 04 | Rollback restores the prior version; a frozen rerun reproduces scores; budget reservations never overspend; CLI exits 1 for the weaker `support-v3` (regressed ids listed), 0 for `support-v2`, 2 for a missing dataset | `tests/integration/test_prompts_experiments.py`, `tests/unit/cli/*`; `.github/workflows/ci.yml` (actionlint clean); `artifacts/acceptance/developer-story.md` |
| 6. Instrumentation, incidents, replay | Python suite + specs 05-06 | Batch + OTLP/HTTP protobuf with a real OTel producer (allowlist, out-of-order staging, incomplete flagging); one incident and one notification for overlapping breaches, recovery resolves, a later breach reopens; signed webhook to a local receiver; replay with a tool spy records 0 external calls; snapshots off by default, redacted + AES-GCM, expiry; retention job; adapters tested against local HTTP fixtures only | `tests/integration/test_ingest_extensions.py`, `test_alerts.py`, `test_replay_snapshots_retention.py`; `examples/*.py`; `docs/screenshots/m6-*.png` |
| 7. Release, benchmarks | `docker compose -p tracepilot-verify --env-file artifacts/acceptance/verify.env up --build -d --wait` on clean volumes; smoke, restart, backup/restore, worker outage; benchmark suite; wheels | See "Final acceptance run" | `artifacts/acceptance/*` (local, gitignored), `benchmarks/REPORT.md`, `benchmarks/results/*` |

## Final acceptance run

| Checklist item (AGENTS.md) | Evidence |
| --- | --- |
| Clean setup, migration, SDK wheel install, CLI help, API readiness, worker readiness, browser startup, no paid credentials | The clean isolated Compose project came up in 67 s: `migrate` exited 0 once, then api, worker, scheduler, web, db and redis were all healthy. `/health/live` and `/health/ready` returned 200, web `/login` returned 200, `/metrics` exposed 13 `tracepilot_*` families, and `worker_health` reported ready. `scripts/build_wheels.py --verify` passed: the SDK wheel (19 KB) installed into a clean venv without fastapi/sqlalchemy/celery/psycopg, and `tracepilot --help`, `--version` and `evaluate --help` all worked. |
| Lint, format, type checking, unit, PostgreSQL + Redis integration, frontend lint, TypeScript, UI tests, production build; coverage | `ruff check .` and `ruff format --check .` are clean. `mypy src/tracepilot src/tracepilot_eval src/tracepilot_api`: Success on 60 files, with no `type: ignore` in the API. **`pytest tests`: 433 passed, 0 failed, 0 skipped (15m35s). Coverage 86% total.** Selected critical modules: ingest 93%, traces routes 97%, security 89%, evaluators 94%, prompts/experiments 92%, alerts 94%, SDK core 84%. `jobs.py` shows 50% because it runs inside the Celery worker subprocess, which in-process coverage does not measure; the worker tests exercise it. Web: prettier, eslint, `tsc`, check:api, vitest 46/46 and `next build` all pass. |
| Playwright: setup, project creation, trace inspection, evaluation, experiment comparison, prompt rollback, incident acknowledgement, safe replay, isolation, narrow layouts | **7/7 passed** (specs 01-06 plus the walkthrough spec). Mobile 390x844 screenshots are in `docs/screenshots/`. The recorded walkthrough video is `artifacts/walkthrough/.../video.webm` (local, not committed). |
| Complete developer story | `scripts/developer_story.py` against the clean stack: failed order lookup (TimeoutError) -> trace inspected -> case-creation step (owner-only UI step, covered by specs 03/06) -> weaker `support-v3` gate **exit 1** with regressed case ids -> `support-v2` gate **exit 0**. |
| Example apps populate real UI views; no hard-coded charts; viewer cannot mutate; secrets absent | All three examples ran in both scenarios against the stack, each with the expected exit 0. Viewer mutations return 403 (specs 01, 03-06; `test_identity.py`). A secret scan of reports, benchmark results, docs and `.next/static` found 0 hits for any issued key, database password or `tp_` key pattern. |
| Restart persists data; backup/restore on a disposable database; worker outage; benchmarks | Restart: `down` (volumes kept) then `up` gave 8 traces before and 8 after, with identical ids. Backup/restore: `pg_dump -Fc` restored into disposable `tracepilot_restore_check` with matching counts (158 traces, 592 spans, 3 projects, revision 0014), which was then dropped. Worker outage: with the worker stopped, the experiment stayed `queued`; after restart it completed and the CLI returned its gate result. Benchmarks: see below. |
| README: quickstart, URLs, walkthrough, troubleshooting, evidence | `README.md`, `docs/walkthrough.md`, `docs/operations.md`, this ledger. |

### Benchmarks (measured; details in `benchmarks/REPORT.md`)

- Scale: **1,003,216 span events committed from 100 concurrent clients**, 1,532 persisted spans/s, 0 errors, 0 stored duplicates (1,438 re-sends, inferred as attempted minus committed). p95 was 1,100 ms because the server was saturated.
- Measured optimisation, same workload: 4 API workers instead of 1 raised throughput from **702 to 1,591 spans/s (2.27x)** and cut p95 from 950 to 510 ms.
- SDK added time: p95 **0.13 to 0.16 ms** over three runs with no dropped traces (re-measured 2026-12-25; the original run dropped 16,063 traces without saying so). Dashboard queries: worst warm p95 **75.6 ms** on 1.49 M spans.
- Against the goals: 1,000 spans/s met (with 4 workers); SDK p95 < 5 ms met; query p95 < 500 ms met; zero duplicates met. **Ingestion p95 < 100 ms is met only at light load (70 ms at 2 clients), not under saturation.**

### Bugs found and fixed during final acceptance

- `judge_rubrics: null` sent by the CLI was rejected by the API. A regression test now sends the CLI's own request body.
- The mock model's failures depended on the prompt hash, so equally good prompts showed phantom regressions.
- The developer story looked up the wrong field name.
- Benchmark runner problems: Locust pipe deadlock, unenforced span cap, epoch timestamps deleted by retention, and mislabelled duplicates.

## Not verified / limitations

- The OpenAI-compatible provider was exercised only against local HTTP fixtures. Ollama was run for real on 2026-12-25: see [the real-model comparison](real-model-comparison.md).
- The Terraform example is validated (`fmt`, `init -backend=false`, `validate`) but has never been applied; no live deployment exists.
- Prometheus counters are per process when the API runs with several workers (no multiprocess mode).
- Celery workers on Windows hosts use `--pool=solo`; containers use prefork.
- More known limitations are listed in `docs/limitations.md`.

## CI and follow-up fixes (2026-12-22, after the acceptance run)

An earlier version of this ledger said the GitHub Actions runs could not be checked because `gh` was not logged in. That was wrong: `gh` was logged in, and all 17 runs up to that point had failed. The causes and the other problems found while fixing them:

| Problem | Fix |
| --- | --- |
| The test job used one name for the development and test databases, so the safety guard stopped every run. Integration tests had never run on Linux. | Separate names. |
| `tsc` needs types that Next.js generates, which a fresh clone does not have. | `npm run typecheck` generates them first. |
| Two tests wrote to `.tmp/`, which only existed on the original machine. | They use pytest's temporary directory. |
| `docker compose ... compose.demo.yaml up --wait` exited 1 although the stack was up. | `web` waits for the one-shot seed. |
| The demo's "finished experiment" had no arms or results, so its comparison page never loaded. | The seed runs a real offline experiment (24 cases x 2 prompts). |
| One unpriced span blanked a whole bucket of the cost chart. | The bucket shows its priced total and is marked partial. |
| `validate.ps1` and `smoke.ps1` used PowerShell's reserved `$Args`; `tasks.py` could not start npm on Windows. These scripts had only been parsed, never run. | Fixed, then run from a fresh copy. |

**Result:** run [51063198986](https://github.com/mokkshchoudhary/TracePilot/actions/runs/51063198986) on commit `883ea72` passed all four jobs on GitHub's Ubuntu runners: `python` (433 passed, 87% coverage), `web` (46 passed, build), `gate` (good prompt exits 0, weak prompt exits 1, missing dataset exits 2) and `e2e` (7 passed).

`setup.ps1` (twice), `start.ps1`, `seed.ps1`, `smoke.ps1`, `shutdown.ps1` and `validate.ps1 -SkipE2E` (11 steps) were each run on Windows from a fresh copy in an isolated Compose project, and all exited 0.

## Follow-up on 2026-12-25

| Problem | Fix |
| --- | --- |
| A run could stay `running` forever when two workers finished its last items together, or when a queued experiment was cancelled. | The run row is locked and items are counted in SQL before closing. |
| The worker accepted only the mock provider. | It also runs local Ollama models when enabled. |
| A real model would have been sent the expected answer, and `required_fields` gave full marks to prose. | Both fixed before the real run. |
| A dropped Redis connection failed an item for good. | It is retried. |
| The experiment export listed a case once per evaluator, so rows were duplicated. | One row per case. |
| The SDK benchmark had dropped traces without saying so. | Re-measured with no drops; the report explains the change. |

The suite now has 442 Python tests. The real run is described in [the real-model comparison](real-model-comparison.md).

## Next unfinished action

None required by AGENTS.md.
