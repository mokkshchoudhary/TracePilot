"""Run Locust headlessly, then reconcile the synthetic run with PostgreSQL."""
# ruff: noqa: E501

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psycopg

from benchmarks.common import database_url, environment_info, write_results


def args_parser() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--api-url", default=os.getenv("TRACEPILOT_API_URL", "http://127.0.0.1:8000"))
    p.add_argument("--users", type=int, default=10)
    p.add_argument("--spawn-rate", type=float, default=2)
    p.add_argument("--duration", type=int, default=60)
    p.add_argument("--warmup", type=int, default=5)
    p.add_argument("--max-span-events", type=int, default=100000)
    p.add_argument("--max-db-growth-mb", type=float, default=256)
    p.add_argument("--profile", choices=("smoke", "scale"), default="smoke")
    return p.parse_args()


def _sql_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def main() -> int:
    a = args_parser()
    key = os.getenv("TRACEPILOT_API_KEY")
    if not key:
        raise SystemExit("TRACEPILOT_API_KEY is required (value is never displayed).")
    if a.profile == "smoke":
        a.users, a.duration, a.max_span_events = 2, 20, 2000
    elif a.profile == "scale":
        a.users = min(a.users, 100)
        a.max_span_events = min(a.max_span_events, 1_000_000)
    run_id = time.strftime("%Y%m%d%H%M%S", time.gmtime()) + f"{time.time_ns() % 1_000_000:06d}"
    command = [
        sys.executable,
        "-m",
        "locust",
        "-f",
        "benchmarks/locust/ingest.py",
        "--headless",
        "-H",
        a.api_url,
        "-u",
        str(a.users),
        "-r",
        str(a.spawn_rate),
        "--run-time",
        f"{a.duration}s",
        "--csv",
        "benchmarks/.locust-current",
        "--csv-full-history",
    ]
    env = os.environ.copy()
    env.update(
        TRACEPILOT_BENCH_RUN_ID=run_id,
        TRACEPILOT_BENCH_SEED="1",
        # One hour ago: recent enough for retention, well before the run's wall clock.
        TRACEPILOT_BENCH_BASE_MS=str(int(time.time() * 1000) - 3_600_000),
    )
    safe_cmd = [part if "TRACEPILOT_API_KEY" not in part else "<redacted>" for part in command]
    with psycopg.connect(_sql_url(database_url())) as db:
        with db.cursor() as cur:
            cur.execute("select pg_database_size(current_database())")
            start_bytes = cur.fetchone()[0]
        baseline_size = start_bytes
        started = time.monotonic()
        # Write Locust output to a file: an unread PIPE fills up and blocks Locust forever.
        log_path = Path(tempfile.gettempdir()) / f"tracepilot-locust-{run_id}.log"
        log_file = log_path.open("w", encoding="utf-8")
        proc = subprocess.Popen(  # noqa: S603
            command, env=env, stdout=log_file, stderr=subprocess.STDOUT, text=True
        )
        stop_reason = "duration"
        polls = 0
        while proc.poll() is None:
            time.sleep(1)
            polls += 1
            with db.cursor() as cur:
                cur.execute("select pg_database_size(current_database())")
                growth = cur.fetchone()[0] - baseline_size
                committed_now = 0
                if polls % 5 == 0:  # span count is costlier; every 5 s is enough for the cap
                    cur.execute(
                        "select coalesce(sum(span_count), 0) from traces"
                        " where environment=%s and session_id=%s",
                        ("bench", f"bench-{run_id}"),
                    )
                    committed_now = int(cur.fetchone()[0])
            if growth > a.max_db_growth_mb * 1024 * 1024:
                stop_reason = "max_db_growth"
            elif committed_now >= a.max_span_events:
                stop_reason = "max_span_events"
            if stop_reason != "duration":
                proc.terminate()
                proc.wait(timeout=10)
                break
        log_file.close()
        output = log_path.read_text(encoding="utf-8", errors="replace")
        elapsed = time.monotonic() - started
        with db.cursor() as cur:
            cur.execute("select version()")
            pg_version = cur.fetchone()[0]
            cur.execute(
                "select count(distinct t.trace_id), count(s.span_id) from traces t left join spans s using (project_id, trace_id) where t.environment=%s and t.session_id=%s",
                ("bench", f"bench-{run_id}"),
            )
            committed, spans = cur.fetchone()
            cur.execute(
                "select count(*) from traces where environment=%s and session_id=%s",
                ("bench", f"bench-{run_id}"),
            )
            committed = cur.fetchone()[0]
            cur.execute(
                "select count(*) - count(distinct trace_id) from traces where environment=%s and session_id=%s",
                ("bench", f"bench-{run_id}"),
            )
            persisted_duplicate_traces = cur.fetchone()[0]
            cur.execute(
                "select count(*) - count(distinct (s.trace_id, s.span_id)) from spans s join traces t using (project_id, trace_id) where t.environment=%s and t.session_id=%s",
                ("bench", f"bench-{run_id}"),
            )
            persisted_duplicate_spans = cur.fetchone()[0]
        env_info = environment_info()
        env_info["software"]["postgresql"] = pg_version
    # Locust's aggregate CSV contains request count, failures and latency fields.
    csv_path = Path("benchmarks/.locust-current_stats.csv")
    locust_row = {}
    if csv_path.exists():
        import csv

        with csv_path.open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        if rows:
            locust_row = rows[0]
    attempted = int(locust_row.get("Request Count", 0) or 0)
    failures = int(locust_row.get("Failure Count", 0) or 0)
    raw = {
        "run_id": run_id,
        "config": {
            "api_url": a.api_url,
            "users": a.users,
            "spawn_rate": a.spawn_rate,
            "duration_seconds": a.duration,
            "warmup_seconds": a.warmup,
            "max_span_events": a.max_span_events,
            "max_db_growth_mb": a.max_db_growth_mb,
            "profile": a.profile,
        },
        "command": safe_cmd,
        "stop_reason": stop_reason,
        "attempted_requests": attempted,
        "accepted_responses": max(0, attempted - failures),
        "committed_unique_traces": committed,
        "committed_spans": spans,
        # Deliberate re-sends of already accepted payloads (idempotent retries, answered 200).
        "idempotent_resends": max(0, attempted - committed),
        # Rows stored more than once for this run (must be 0).
        "persisted_duplicate_traces": persisted_duplicate_traces,
        "persisted_duplicate_spans": persisted_duplicate_spans,
        "drops_errors_by_status": {"locust_failures": failures},
        "persisted_spans_per_second_including_drain": spans / max(elapsed, 0.001),
        "latency_ms": {
            "p50": locust_row.get("50%"),
            "p95": locust_row.get("95%"),
            "p99": locust_row.get("99%"),
        },
        "locust_output": output,
        "per_second_series": [],
    }
    summary = (
        "# Ingestion benchmark\n\n**Measured on this machine.** Results are measurements, not targets.\n\n| Metric | Measured | Target / context |\n|---|---:|---|\n"
        + "\n".join(
            [
                f"| Attempted requests | {attempted} requests | workload dependent |",
                f"| Committed unique traces | {committed} traces | |",
                f"| Idempotent re-sends (retries answered 200) | {raw['idempotent_resends']} requests | deliberate retry workload |",
                f"| Persisted duplicate traces / spans | {persisted_duplicate_traces} / {persisted_duplicate_spans} | must be 0 |",
                f"| Committed spans | {spans} span events | 1,000,000 target for scale profile |",
                f"| Persisted throughput | {raw['persisted_spans_per_second_including_drain']:.2f} span events/s | target depends on machine |",
                f"| Errors | {failures} requests | reported alongside successful latency |",
                f"| Latency p50 / p95 / p99 | {raw['latency_ms']['p50']} / {raw['latency_ms']['p95']} / {raw['latency_ms']['p99']} ms | measured successful requests |",
            ]
        )
    )
    out = write_results(a.profile, raw, env_info, summary + "\n")
    print(f"Results written to {out}")
    return proc.returncode or 0


if __name__ == "__main__":
    raise SystemExit(main())
