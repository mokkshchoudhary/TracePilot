# TracePilot synthetic applications

These offline applications demonstrate the same metadata-only SDK and feed the same TracePilot dashboard/API when a local API key is configured. They use local deterministic fixtures; no model account, GPU, or external service is used.

```powershell
uv run python examples/support_agent.py --scenario normal
uv run python examples/support_agent.py --scenario failure
uv run python examples/knowledge_assistant.py --scenario normal
uv run python examples/knowledge_assistant.py --scenario failure
uv run python examples/invoice_extractor.py --scenario normal
uv run python examples/invoice_extractor.py --scenario failure
```

Add `--offline` to run without exporting, or `--session-id ID` to reserve a session label for application use. Set `TRACEPILOT_API_URL` and `TRACEPILOT_API_KEY` to export to a local server. Keys are never printed. Every fixture is synthetic. Span labels and token counts are sent; customer text, document contents, invoice text, prompts, and results are not.
