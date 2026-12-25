# Offline evaluation library

TracePilot's evaluation package is pure Python and can be imported independently of the API and worker. Its case records contain explicitly supplied synthetic test content. Telemetry is a separate data model; cases never recover prompts, arguments, or answers from trace spans.

## Synthetic data

`datasets/synthetic/` contains 210 customer support cases, 160 document retrieval cases, 160 invoice extraction cases, a 24-case support smoke subset, and a 60-document synthetic knowledge base. All names, order numbers, vendors, policies, and content are fictional and visibly marked synthetic. `MANIFEST.json` records the seed, generator version, counts, labels, and SHA-256 hashes.

Regenerate the checked-in files with:

```powershell
uv run python -m tracepilot_eval.synthetic --output datasets/synthetic --seed 20261222
```

The datasets use a **train-free evaluation split**: every case is evaluation data; none is used for training or tuning. The smoke subset is only intended for fast tests. `expected_label` says whether a correct system should pass (`pass`) or fail/refuse (`fail`) the fixture; it is not a human judgment.

## Case JSONL

Each line is one case with an external ID, task, synthetic JSON input, and optional answer, expected tools, documents, tags, source trace ID, expected label, and small metadata object. Import is bounded to 5 MiB, 10,000 rows, and 64 KiB per row. Row errors expose a line and safe validation message, never the submitted row. JSONL export uses deterministic key ordering.

## Evaluators and mock provider

The versioned registry provides JSON schema, required fields, keyword, bounded regex pattern, length, tool choice, tool arguments, repeated calls, task completion, retrieval precision/recall at k, and citation validity evaluators. Unsupported inputs are skipped and omitted from aggregate denominators. Pattern evaluation uses the `regex` package with a maximum 100 ms timeout and examines at most 20,000 characters.

The `mock` provider is deterministic and offline. It uses each case's explicit oracle and prompt text, with stable model-dependent error rates, so prompt revisions have measurable effects. Its latency is simulated and must not be reported as observed provider latency.

## Judges

Version 1 includes relevance, groundedness, completeness, instruction-following, and tone rubrics. Judge response parse failures are represented as `JudgeError`, separately from low scores. `SimulatedJudge` uses deterministic heuristics and marks every result `simulated: true`; it is not a human judge. Agreement helpers only compare paired input labels and do not invent missing human labels. When no human labels have been supplied, no human agreement result exists.

## Current boundaries

This package has no API, persistence, or worker. It validates and scores in-memory cases, and contains the mock, Ollama and OpenAI-compatible adapters. The worker can run the mock and, when enabled, Ollama. The application layer is responsible for immutable dataset snapshots, job records, access control, and storage. Paid providers and live judge calls are not implemented here.
