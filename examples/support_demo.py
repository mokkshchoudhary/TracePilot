"""Synthetic support trace demo for the local TracePilot API."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from typing import Any

import httpx

from tracepilot import TracePilot


async def fake_lookup(fail: bool = False) -> dict[str, str]:
    await asyncio.sleep(0.05)
    if fail:
        raise TimeoutError("synthetic order lookup timed out")
    return {"status": "shipped"}


async def fake_generate(order: dict[str, str]) -> str:
    await asyncio.sleep(0.35)
    return f"Your order is {order['status']}."


def make_answer(client: TracePilot, fail: bool = False):
    @client.trace("support.request")
    async def answer() -> str:
        with client.span("orders.lookup", kind="tool"):
            order = await fake_lookup(fail)
        with client.span("reply.generate", kind="llm") as span:
            reply = await fake_generate(order)
            span.set_usage(model="mock-support-v1", input_tokens=120, output_tokens=28)
        return reply

    return answer


def render_tree(trace: dict[str, Any]) -> str:
    spans = trace.get("spans", [])
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    for span in spans:
        by_parent.setdefault(span.get("parent_span_id"), []).append(span)
    lines: list[str] = []

    def walk(span: dict[str, Any], depth: int) -> None:
        duration = span.get("duration_ms", 0)
        line = f"{'  ' * depth}{span['name']}  {span['status']:<5} {duration:.1f} ms"
        if span.get("model"):
            tokens = (span.get("input_tokens") or 0) + (span.get("output_tokens") or 0)
            line += f"  {span['model']}  {tokens} tokens"
        if span.get("error_type"):
            line += f"  {span['error_type']}"
        lines.append(line)
        for child in by_parent.get(span["span_id"], []):
            walk(child, depth + 1)

    for root in by_parent.get(None, []):
        walk(root, 0)
    return "\n".join(lines)


def verify_trace(trace: dict[str, Any], failed: bool) -> bool:
    spans = trace.get("spans", [])
    roots = [s for s in spans if s.get("parent_span_id") is None]
    if len(roots) != 1:
        return False
    root = roots[0]
    expected = (
        {"support.request", "orders.lookup"}
        if failed
        else {"support.request", "orders.lookup", "reply.generate"}
    )
    if {s.get("name") for s in spans} != expected:
        return False
    lookup = next(s for s in spans if s["name"] == "orders.lookup")
    return (
        (
            root["status"] == "error"
            and lookup["status"] == "error"
            and lookup.get("error_type") == "TimeoutError"
        )
        if failed
        else (
            root["status"] == lookup["status"] == "ok"
            and next(s for s in spans if s["name"] == "reply.generate").get("input_tokens") == 120
        )
    )


async def run() -> int:
    try:
        client = TracePilot.from_env()
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    api_url = os.environ.get("TRACEPILOT_API_URL", "http://127.0.0.1:8000").rstrip("/")
    headers = {"Authorization": f"Bearer {os.environ['TRACEPILOT_API_KEY']}"}
    try:
        await make_answer(client)()
    except Exception as exc:
        print(f"successful scenario failed: {type(exc).__name__}", file=sys.stderr)
        client.shutdown()
        return 1
    try:
        await make_answer(client, fail=True)()
    except TimeoutError:
        pass
    except Exception as exc:
        print(f"failure scenario raised unexpected {type(exc).__name__}", file=sys.stderr)
        client.shutdown()
        return 1
    if not client.flush(5.0):
        print("trace export flush timed out", file=sys.stderr)
        client.shutdown()
        return 1
    # The API list is bounded and newest-first; identify the two demo roots.
    try:
        async with httpx.AsyncClient(timeout=5.0, headers=headers) as api:
            deadline = time.monotonic() + 3
            traces: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                response = await api.get(api_url + "/v1/traces", params={"limit": 20})
                response.raise_for_status()
                traces = response.json().get("items", [])
                matching = [
                    x
                    for x in traces
                    if x.get("root_name") == "support.request" or x.get("name") == "support.request"
                ]
                if len(matching) >= 2:
                    break
                await asyncio.sleep(0.1)
            matching = matching[:2]
            if len(matching) != 2:
                raise RuntimeError("could not find both support traces")
            # Newest is failure scenario; fetch full trees.
            details = []
            for item in matching:
                detail_response = await api.get(api_url + "/v1/traces/" + item["trace_id"])
                detail_response.raise_for_status()
                details.append(detail_response.json())
            failed_detail = next((d for d in details if d.get("status") == "error"), None)
            ok_detail = next((d for d in details if d.get("status") == "ok"), None)
            if (
                not failed_detail
                or not ok_detail
                or not verify_trace(ok_detail, False)
                or not verify_trace(failed_detail, True)
            ):
                raise RuntimeError("persisted trace trees did not match expected scenarios")
            print(render_tree(ok_detail))
            print()
            print(render_tree(failed_detail))
    except Exception as exc:
        print(f"trace verification failed: {type(exc).__name__}", file=sys.stderr)
        client.shutdown()
        return 1
    client.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
