"""Measure API query latency against an existing populated project."""
# ruff: noqa: E501

import argparse
import os
import time

import httpx
import psycopg

from benchmarks.common import database_url, environment_info, percentile, write_results


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--api-url", default=os.getenv("TRACEPILOT_API_URL", "http://127.0.0.1:8000"))
    p.add_argument("--repeats", type=int, default=20)
    a = p.parse_args()
    key = os.getenv("TRACEPILOT_API_KEY")
    if not key:
        raise SystemExit("TRACEPILOT_API_KEY is required (value is never displayed).")
    filters = {
        "no_filter": {},
        "error": {"status": "error"},
        "model": {"model": "bench-mock-v1"},
        "min_duration": {"min_duration_ms": 1},
        "environment_time": {
            "environment": "bench",
            "start_from": "2000-01-01T00:00:00Z",
            "start_to": "2099-01-01T00:00:00Z",
        },
    }
    session = httpx.Client(
        base_url=a.api_url, headers={"Authorization": f"Bearer {key}"}, timeout=30
    )
    results = {}
    second_page = None
    for name, params in list(filters.items()):
        values = []
        response = session.get("/v1/traces", params={**params, "limit": 1})
        response.raise_for_status()
        cursor = response.json().get("next_cursor")
        if cursor:
            second_page = {**params, "cursor": cursor, "limit": 1}
        for _ in range(a.repeats + 1):
            start = time.perf_counter()
            session.get("/v1/traces", params={**params, "limit": 20}).raise_for_status()
            duration = (time.perf_counter() - start) * 1000
            values.append(duration)
        results[name] = {
            "cold_ms": values[0],
            "warm_ms": {
                "p50": percentile(values[1:], 50),
                "p95": percentile(values[1:], 95),
                "p99": percentile(values[1:], 99),
            },
        }
    if second_page:
        vals = []
        for _ in range(a.repeats):
            t = time.perf_counter()
            session.get("/v1/traces", params=second_page).raise_for_status()
            vals.append((time.perf_counter() - t) * 1000)
        results["second_page"] = {
            "cold_ms": vals[0],
            "warm_ms": {
                "p50": percentile(vals[1:], 50),
                "p95": percentile(vals[1:], 95),
                "p99": percentile(vals[1:], 99),
            },
        }
    with psycopg.connect(database_url().replace("postgresql+psycopg://", "postgresql://", 1)) as db:
        with db.cursor() as cur:
            cur.execute("select count(*) from traces")
            traces = cur.fetchone()[0]
            cur.execute("select count(*) from spans")
            spans = cur.fetchone()[0]
            env = environment_info(db)
    raw = {
        "config": {
            "api_url": a.api_url,
            "repeats": a.repeats,
            "cold_definition": "first request per filter after API restart; restart is performed by operator",
        },
        "dataset": {"traces": traces, "spans": spans},
        "queries": results,
    }
    summary = (
        "# Query benchmark\n\n**Measured on this machine.** Cold means the first request per filter after an API restart (operator action); warm reports repeated requests.\n\n| Query | Cold ms | Warm p50 ms | Warm p95 ms | Warm p99 ms |\n|---|---:|---:|---:|---:|\n"
        + "\n".join(
            f"| {name} | {v['cold_ms']:.3f} | {v['warm_ms']['p50']:.3f} | {v['warm_ms']['p95']:.3f} | {v['warm_ms']['p99']:.3f} |"
            for name, v in results.items()
        )
        + f"\n\nDataset: {traces} traces, {spans} span events.\n"
    )
    out = write_results("query", raw, env, summary)
    print(f"Results written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
