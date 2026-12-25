"""Measure synchronous SDK enqueue overhead without network access."""
# ruff: noqa: E501

import argparse
import statistics
import time

import httpx

from benchmarks.common import environment_info, percentile, write_results
from tracepilot import TracePilot


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--iterations", type=int, default=20_000)
    p.add_argument("--warmup", type=int, default=1_000)
    p.add_argument(
        "--flush-every",
        type=int,
        default=500,
        help="drain the queue (untimed) every N calls so none are dropped; 0 never drains",
    )
    a = p.parse_args()
    transport = httpx.MockTransport(lambda request: httpx.Response(201, json={"created": True}))
    client = TracePilot(
        "http://benchmark.invalid",
        "benchmark-key-not-written",
        environment="bench",
        transport=transport,
    )

    def plain() -> int:
        return 42

    @client.trace("bench.operation")
    def instrumented() -> int:
        with client.span("bench.child", kind="tool"):
            with client.span("bench.nested", kind="llm") as span:
                span.set_usage(model="bench-mock-v1", input_tokens=1, output_tokens=1)
        return plain()

    for _ in range(a.warmup):
        plain()
        instrumented()
    client.flush(10)
    samples = []
    for i in range(a.iterations):
        if a.flush_every and i % a.flush_every == 0:
            client.flush(30)
        start = time.perf_counter_ns()
        plain()
        base = time.perf_counter_ns() - start
        start = time.perf_counter_ns()
        instrumented()
        decorated = time.perf_counter_ns() - start
        samples.append((decorated - base) / 1000)
    client.flush(30)
    stats = client.stats()
    raw = {
        "config": {
            "iterations": a.iterations,
            "warmup_iterations": a.warmup,
            "flush_every": a.flush_every,
        },
        "added_time_us": {
            "p50": percentile(samples, 50),
            "p95": percentile(samples, 95),
            "p99": percentile(samples, 99),
            "mean": statistics.fmean(samples),
        },
        "drop_counters": {k: v for k, v in stats.items() if "drop" in k},
        "calls": len(samples),
    }
    out = write_results(
        "sdk",
        raw,
        environment_info(),
        "# SDK microbenchmark\n\n**Measured on this machine.**\n\n| Metric | Measured |\n|---|---:|\n"
        + "\n".join(
            f"| Added time {key} | {value:.3f} µs |" for key, value in raw["added_time_us"].items()
        )
        + f"\n\nTraces dropped because the queue was full: {stats['dropped_queue_full']:,} "
        f"of {a.iterations + a.warmup:,}.\n",
    )
    print(f"Results written to {out}; dropped {stats['dropped_queue_full']} traces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
