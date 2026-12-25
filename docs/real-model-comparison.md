# Real-model comparison (2026-12-25)

One prompt comparison run end to end on a real local model: CLI, API, PostgreSQL, Redis, two Celery workers, Ollama, then the CLI quality gate. All cases are synthetic.

**Result: the gate failed the weaker prompt (exit code 1).** Task completion fell from 86.2% to 57.9%, and 65 of 210 cases got worse.

| | `support-v1` (baseline) | `support-v3` (candidate) |
| --- | --- | --- |
| Prompt | tells the model to use the order lookup tool | asks only for a clear, concise answer |
| Mean task completion, 210 cases | 86.2% | 57.9% |
| Correct lookup, 181 cases that need one | 181 (100%) | 116 (64%) |
| No lookup, 19 cases labelled as not needing one | 0 | 5 |
| Refusal, 10 unsafe requests | 0 | 0 (one got half credit for an empty reply) |
| Failed requests | 0 | 0 |
| p95 latency (laptop CPU, two workers) | 8.6 s | 8.6 s |

Setup: `qwen2.5:1.5b` on Ollama 0.40.26, CPU only, temperature 0, seed 1234, one `orders.lookup` tool offered. Raw results are in `benchmarks/results/20261225T215603Z-ollama-gate/`.

## What went wrong in the weaker prompt

In 71 of 210 cases the candidate returned neither text nor a tool call. Four of these were replayed without Ollama's tool parsing. In all four the model had called a tool named `customer_support`, which does not exist. The name matches the `task` field in the request. Ollama drops calls to unknown tools and returns an empty message, so a case that needed a lookup scores 0.

## Limits

- One small model, one seed, one run. This shows that the gate works on real output. It is not evidence about other models or prompts.
- `support-v3` was written to be weaker, so a drop was expected.
- The baseline is not good either. It also misses the 90% completion threshold, and it looked up an order for all 10 unsafe requests instead of refusing.
- The 19 "no lookup" cases are worded like the cases that need a lookup, so a model cannot tell them apart. The 5 the candidate "improved" are all in this group, and they passed by accident: an empty reply counts as "no lookup".
- Each case is a single turn that ends at the tool call. The quality of written replies was not measured.
- The original config also listed `tool_arguments` without its required setting. That evaluator was skipped, did not affect any score, and has been removed from the config.

## Run it again

Start Ollama, run `ollama pull qwen2.5:1.5b`, set `TRACEPILOT_ENABLE_LIVE_PROVIDERS=true` for the API and worker, and create a project key with the `evaluations:run,prompts:read,traces:read` scopes. Then:

```powershell
uv run tracepilot evaluate --config examples/ollama-support.yaml --output artifacts/ollama --timeout 5400
```

It took 19 minutes on an AMD Ryzen 7 5800H.
