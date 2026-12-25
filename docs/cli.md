# TracePilot CLI

The CLI submits an evaluation to TracePilot, waits for completion, then applies quality gates to the candidate arm. It uses the same API as the dashboard and does not run model calls locally.

## Usage

```powershell
$env:TRACEPILOT_API_URL = "http://127.0.0.1:8000" # optional; this is the default
$env:TRACEPILOT_API_KEY = "<project key with evaluations:run scope>"
uv run tracepilot evaluate --config tracepilot.yaml --output artifacts
```

`tracepilot --help` lists commands; `tracepilot evaluate --help` lists command options.

| Option | Meaning |
| --- | --- |
| `--config PATH` | Required YAML configuration |
| `--baseline REF` | Override the baseline prompt reference in YAML |
| `--output DIR` | Write sanitised `report.json` and `junit.xml` |
| `--timeout SECONDS` | Overall poll timeout (default 600) |
| `--poll-interval SECONDS` | Delay between status requests (default 2) |
| `--api-url URL` | Override `TRACEPILOT_API_URL` |

The API key is read from `TRACEPILOT_API_KEY`. It is not printed, included in the request body, or written to reports. The service must authorize the key for evaluation runs and results.

## Configuration

Unknown keys are rejected. `dataset`, `baseline`, and `candidate` are required nonempty strings. Dataset may name the latest snapshot (`support-smoke-v1`) or pin one (`support-smoke-v1@3`). Prompt references can use the server's supported version or label forms.

```yaml
dataset: support-smoke-v1
baseline: support-v1
candidate: support-v2
provider: mock                 # defaults to mock
models: [mock-support-v1]      # optional; first model is used for CLI comparison
evaluators: null               # optional evaluator objects
judge_rubrics: null            # optional rubric objects
seed: 1234                     # integer, defaults to 1234
spending_limit:                # optional; required by server for paid runs
  currency: USD
  amount: "1.00"
params: {temperature: 0, max_tokens: 256} # optional provider parameters; default {}
thresholds:
  min_task_completion: 0.90    # 0..1, candidate must be at least this
  max_error_rate: 0.05         # 0..1, candidate must be at most this
  max_p95_latency_ms: 3000     # 0..3,600,000, candidate must be at most this
  max_quality_drop: 0.02       # 0..1, baseline quality - candidate quality
```

For a local Ollama model, use `provider: ollama`, `models: [qwen2.5:1.5b]`, and `params: {temperature: 0, max_tokens: 256}`. The server must have `TRACEPILOT_ENABLE_LIVE_PROVIDERS=true`.

Thresholds are optional. For every configured threshold, unavailable metrics or zero matched cases are missing evidence and fail closed with exit code 2. Any server `missing_evidence` also fails closed.

## Exit codes and reports

- `0`: every configured gate passed.
- `1`: one or more gates failed. The CLI prints regressed case IDs.
- `2`: invalid configuration, missing evidence, missing dataset/prompt, failed/cancelled run, timeout, or API/auth/connection failure.

The console always prints a gate table. `report.json` contains the non-secret config, experiment ID, arms, matched pair, gate results, missing evidence and exit code. `junit.xml` contains a test case per gate, with failures for failed gates and errors for missing evidence. Both contain only server-provided summary data, never raw case contents or credentials.

## CI example

```yaml
- name: Evaluate candidate
  env:
    TRACEPILOT_API_URL: ${{ vars.TRACEPILOT_API_URL }}
    TRACEPILOT_API_KEY: ${{ secrets.TRACEPILOT_API_KEY }}
  run: uv run tracepilot evaluate --config tracepilot.yaml --output artifacts --timeout 900
- name: Publish test report
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: tracepilot-evaluation
    path: artifacts/
```
