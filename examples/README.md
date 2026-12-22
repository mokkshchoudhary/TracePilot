# TracePilot examples

The four applications below use synthetic fixtures and the same metadata-only SDK. They run locally without a model account, GPU, or external service. The three agent-style apps have normal and controlled failure scenarios. `support_demo.py` runs both its successful order lookup and timeout scenarios in one invocation, verifies the two persisted trace trees, and returns a nonzero exit code if that API verification fails.

Set `TRACEPILOT_API_URL` and `TRACEPILOT_API_KEY` to send telemetry to a local project. The app outputs never print the project key. Use an appropriate project key and remove it from the shell after use.

| Example | Normal scenario | Controlled failure scenario |
| --- | --- | --- |
| `support_demo.py` | `uv run python examples/support_demo.py` | Included in the same run: synthetic order lookup timeout; skips generation, exports the failure trace, and checks both fetched trees. |
| `support_agent.py` | `uv run python examples/support_agent.py --scenario normal` | `uv run python examples/support_agent.py --scenario failure` |
| `knowledge_assistant.py` | `uv run python examples/knowledge_assistant.py --scenario normal` | `uv run python examples/knowledge_assistant.py --scenario failure` |
| `invoice_extractor.py` | `uv run python examples/invoice_extractor.py --scenario normal` | `uv run python examples/invoice_extractor.py --scenario failure` |

For each of the latter three, add `--offline` to exercise application behavior without exporting, or add `--session-id <opaque-label>` to associate traces with a session. Trace payloads contain static span names, timing/status, and explicitly allowed metadata. They do not contain order/customer content, document text, invoice text, prompts, tool arguments, or returned answer text. Examples are synthetic demonstrations, not measured product usage.
