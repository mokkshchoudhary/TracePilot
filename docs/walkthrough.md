# Offline developer walkthrough

This walkthrough uses local synthetic order and prompt data. It does not call an external model or service. Run the stack and finish first-run owner setup as described in the root [README](../README.md), then run the seed command if the workspace is empty:

```powershell
uv run python -m tracepilot_api.seed
```

## Inspect a failed order lookup

To create a fresh support-agent failure trace with the SDK, use a project key from the selected project:

```powershell
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000"
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
uv run python examples/support_agent.py --scenario failure
```

The example is synthetic. Open `/traces`, filter for failed traces or search for the static operation `orders.lookup`, and open the failed trace. In the trace detail view, inspect the parent/child tree and span table. The safe error type is visible; the fake order contents and exception message are not collected. Seeded traces are also synthetic fixtures and can be inspected without running the app.

## Create a synthetic case and compare prompt versions

From a trace detail page choose **Create test case** (the route is `/traces/{id}/create-case`). Supply a manually written synthetic input and expected behaviour. A trace contains metadata only; the form does not recover a missing prompt, order payload, or model answer from telemetry.

Open **Datasets**, create or select a support dataset, and create a frozen snapshot. In **Experiments**, select the snapshot and a prompt comparison. The built-in mock provider is deterministic and offline. Compare `support` prompt version 1 with weaker version 3 (`support-v1` versus `support-v3` in the seeded prompt fixture). Inspect the comparison's case rows and identify the failed case IDs. Output and scores are synthetic evaluation examples, not human judgements or provider measurements.

## Run the CLI quality gate

Use `tracepilot.yaml.example` as the configuration template. It names the mock provider and support smoke fixture. With a key scoped for evaluation and prompt/trace reads, run:

```powershell
uv run tracepilot evaluate --config tracepilot.yaml.example --output reports --timeout 900
```

For this walkthrough, make a temporary copy of the YAML in your working directory and set `candidate: support-v3`. The weaker synthetic prompt should fail its configured quality gate with exit code `1`; the report lists the failing evidence/cases. Then set the candidate to `support-v2` and rerun. The good synthetic candidate should pass with exit code `0`. Exit code `2` means the CLI could not make a valid decision (for example invalid config, missing evidence, authentication, or infrastructure failure), and is not a pass. The CLI details and config fields are in [cli.md](cli.md). Never use production data for this walkthrough.

The root README links [desktop and mobile screenshots](screenshots/) made with synthetic data. See [examples/README.md](../examples/README.md) for the other local apps and both scenarios.

## Automated developer story

Run the automated story with the API and worker running and the synthetic support dataset seeded. `TRACEPILOT_API_KEY` must contain a project key allowed to read traces and run evaluations. Dataset/case creation is an owner-only operation; when the key cannot create the story dataset, the script records the owner-session step for manual completion and continues using the seeded support smoke dataset.

```powershell
$env:TRACEPILOT_API_KEY = [System.Net.NetworkCredential]::new("", (Read-Host "Project key" -AsSecureString)).Password
uv run python scripts/developer_story.py --api-url http://127.0.0.1:8000
Remove-Item Env:TRACEPILOT_API_KEY
```

The script runs `support_agent.py --scenario failure`, checks the failed trace, attempts to create an explicitly synthetic case, runs the weaker `support-v3` CLI gate (expected exit `1` with regression case IDs), then runs the good `support-v2` gate (expected exit `0`). It writes `artifacts/story/report.md`; temporary CLI report/config files are created in a temporary directory. The report labels all data synthetic and excludes the key. The successful story is an expected behavior description; it is not a claim that the command was run during this documentation task.

## Recorded walkthrough

Run the Playwright browser capture with the usual E2E prerequisites: disposable PostgreSQL and Redis available, and the web dependencies installed. The runner starts its API, worker, and web services on the Playwright-configured ports and uses the disposable `tracepilot_e2e` database.

```powershell
npm --prefix apps/web run build
npm --prefix apps/web run walkthrough
```

The recorded video and Playwright output go under `artifacts/walkthrough/`; generated video is ignored by Git and must never be committed. The test includes optional-step annotations when seeded content is missing. Do not describe a skipped step as completed or a video as captured unless the run produced it.
