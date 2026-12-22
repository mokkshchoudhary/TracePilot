"""Synthetic local knowledge assistant with metadata-only tracing."""

from __future__ import annotations

import argparse
import os

from tracepilot import TracePilot
from tracepilot.integrations import instrument_model_call, instrument_retrieval

DOCUMENTS = [
    ("shipping-1", "Synthetic shipping policy says delivery takes three days."),
    ("returns-1", "Synthetic returns are accepted within thirty days."),
]


class IndexUnavailableError(RuntimeError):
    pass


def build_assistant(client: TracePilot, scenario: str):
    @instrument_retrieval(client, "kb.search")
    def search(query):
        if scenario == "failure":
            raise IndexUnavailableError("synthetic local index unavailable")
        return sorted(DOCUMENTS, key=lambda doc: query.lower() not in doc[1].lower())[:1]

    @instrument_model_call(client, "answer.generate", provider="mock", model="mock-knowledge-v1")
    def answer(docs):
        return {
            "answer": f"Synthetic answer [{docs[0][0]}]",
            "usage": {"prompt_tokens": 12, "completion_tokens": 5},
        }

    @client.trace("knowledge.request")
    def run():
        docs = search("shipping")
        return answer(docs)["answer"]

    return run


def run(client: TracePilot, scenario: str):
    try:
        result = build_assistant(client, scenario)()
        return result, scenario == "normal"
    except IndexUnavailableError:
        return "Knowledge index unavailable.", scenario == "failure"


def main(argv=None):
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
    print(
        f"knowledge_assistant scenario={args.scenario} status={'expected' if ok else 'unexpected'}"
    )
    client.shutdown()
    return 0 if ok and flushed else 1


if __name__ == "__main__":
    raise SystemExit(main())
