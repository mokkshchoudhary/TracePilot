"""Offline synthetic support agent demonstrating tool, retrieval, and model spans."""

from __future__ import annotations

import argparse
import os

from tracepilot import TracePilot
from tracepilot.integrations import instrument_model_call, instrument_retrieval, instrument_tool

CUSTOMER_TEXT = "Synthetic customer Casey asks about order TP-2048"


def build_agent(client: TracePilot, scenario: str):
    @instrument_tool(client, "orders.lookup")
    def lookup():
        if scenario == "failure":
            raise TimeoutError("synthetic service timeout")
        return {"status": "shipped", "order": "TP-2048"}

    @instrument_retrieval(client, "policy.search")
    def policy():
        return "Synthetic policy: shipped orders arrive soon."

    @instrument_model_call(client, "reply.generate", provider="mock", model="mock-support-v2")
    def generate():
        return {
            "text": "Your synthetic order is shipped.",
            "usage": {"input_tokens": 22, "output_tokens": 8},
        }

    @client.trace("support.request")
    def answer():
        lookup()
        policy()
        return generate()["text"]

    return answer


def run(client: TracePilot, scenario: str) -> tuple[str, bool]:
    try:
        result = build_agent(client, scenario)()
    except TimeoutError:
        result = "Order lookup is temporarily unavailable."
    return result, scenario == "failure" and result.startswith(
        "Order lookup"
    ) or scenario == "normal" and "shipped" in result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=("normal", "failure"), default="normal")
    parser.add_argument("--session-id")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    client = TracePilot(
        os.getenv("TRACEPILOT_API_URL", "http://127.0.0.1:8000"),
        os.getenv("TRACEPILOT_API_KEY", "offline"),
        enabled=not args.offline,
    )
    result, ok = run(client, args.scenario)
    flushed = client.flush(5)
    print(f"support_agent scenario={args.scenario} status={'expected' if ok else 'unexpected'}")
    print(f"trace_id={client.current_trace_id() or 'exported'}")
    client.shutdown()
    return 0 if ok and flushed else 1


if __name__ == "__main__":
    raise SystemExit(main())
