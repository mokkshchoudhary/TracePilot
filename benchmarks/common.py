"""Shared helpers for reproducible, synthetic TracePilot benchmarks."""

from __future__ import annotations

import json
import os
import platform
import random
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

WEIGHTS = ((3, 40), (8, 30), (20, 20), (50, 10))


def percentile(values: list[float], p: float) -> float | None:
    """Linear-interpolated percentile, returning None for an empty sample."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p / 100
    lo, hi = int(rank), min(int(rank) + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (rank - lo)


def database_url() -> str:
    """Build the server-compatible SQLAlchemy URL without exposing credentials."""
    explicit = os.getenv("DATABASE_URL") or os.getenv("TRACEPILOT_DB_URL")
    if explicit:
        return explicit.replace("postgresql://", "postgresql+psycopg://", 1)
    if "POSTGRES_PASSWORD" not in os.environ:
        # Same source of truth as the API: environment plus the ignored local .env file.
        try:
            from tracepilot_api.config import get_settings

            return get_settings().effective_database_url
        except ImportError:
            pass
    user = os.getenv("POSTGRES_USER", "tracepilot")
    password = os.getenv("POSTGRES_PASSWORD", "")
    host = os.getenv("TRACEPILOT_DB_HOST", "127.0.0.1")
    port = os.getenv("TRACEPILOT_DB_PORT", "5432")
    name = os.getenv("POSTGRES_DB", "tracepilot")
    return (
        f"postgresql+psycopg://{quote(user)}:{quote(password, safe='')}@{host}:{port}/{quote(name)}"
    )


def make_payload(
    run_id: str,
    sequence: int,
    rng: random.Random,
    *,
    span_count: int | None = None,
    base_epoch_ms: int = 0,
) -> dict[str, Any]:
    """Create a deterministic valid trace with a connected parent tree."""
    n = span_count or rng.choices([x[0] for x in WEIGHTS], weights=[x[1] for x in WEIGHTS])[0]
    prefix = run_id.replace("-", "")[:16].lower().ljust(16, "0")
    trace_id = f"{prefix}{sequence:016x}"
    # Runs pass a recent base time: epoch-era timestamps would be deleted by retention mid-run.
    base_ms = base_epoch_ms + sequence * 100
    spans: list[dict[str, Any]] = []
    for i in range(n):
        sid = f"{i + 1:016x}"
        parent = None if i == 0 else f"{rng.randint(1, i):016x}"
        start = base_ms + i
        span: dict[str, Any] = {
            "span_id": sid,
            "parent_span_id": parent,
            "name": "bench.root"
            if i == 0
            else rng.choice(["orders.lookup", "reply.generate", "docs.retrieve"]),
            "kind": "internal" if i == 0 else rng.choice(["tool", "retrieval", "llm"]),
            "started_at": datetime.fromtimestamp(start / 1000, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "ended_at": datetime.fromtimestamp((start + rng.randint(1, 40)) / 1000, UTC)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "status": "ok",
        }
        if span["kind"] == "llm":
            span.update(
                model="bench-mock-v1",
                input_tokens=rng.randint(1, 500),
                output_tokens=rng.randint(1, 100),
            )
        spans.append(span)
    return {
        "trace_id": trace_id,
        "environment": "bench",
        "session_id": f"bench-{run_id}",
        "spans": spans,
    }


def create_run_id() -> str:
    return datetime.now(UTC).strftime("%Y%m%d%H%M%S") + f"{time.time_ns() % 1_000_000:06d}"


def write_results(
    profile: str, raw: dict[str, Any], environment: dict[str, Any], summary: str
) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = Path(__file__).resolve().parent / "results" / f"{stamp}-{profile}"
    out.mkdir(parents=True, exist_ok=False)
    (out / "raw.json").write_text(json.dumps(raw, indent=2, sort_keys=True), encoding="utf-8")
    (out / "environment.json").write_text(
        json.dumps(environment, indent=2, sort_keys=True), encoding="utf-8"
    )
    (out / "summary.md").write_text(summary, encoding="utf-8")
    return out


def environment_info(connection: Any | None = None) -> dict[str, Any]:
    info: dict[str, Any] = {
        "hardware": {
            "cpu_model": platform.processor() or platform.machine(),
            "cores": os.cpu_count(),
            "ram_bytes": _ram_bytes(),
            "os": platform.platform(),
        },
        "software": {"python": sys.version, "packages": {}},
    }
    for package in ("fastapi", "uvicorn", "sqlalchemy", "psycopg", "locust"):
        try:
            from importlib.metadata import version

            info["software"]["packages"][package] = version(package)
        except Exception:
            info["software"]["packages"][package] = None
    if connection:
        with connection.cursor() as cursor:
            cursor.execute("select version()")
            info["software"]["postgresql"] = cursor.fetchone()[0]
    try:
        info["git_commit"] = subprocess.run(  # noqa: S607
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,  # noqa: S607
        ).stdout.strip()
    except Exception:
        info["git_commit"] = None
    return info


def _ram_bytes() -> int | None:
    try:
        if sys.platform == "win32":
            import ctypes

            class Memory(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_ulong),
                    ("memory_load", ctypes.c_ulong),
                    ("total_phys", ctypes.c_ulonglong),
                    ("avail_phys", ctypes.c_ulonglong),
                    ("total_page", ctypes.c_ulonglong),
                    ("avail_page", ctypes.c_ulonglong),
                    ("total_virtual", ctypes.c_ulonglong),
                    ("avail_virtual", ctypes.c_ulonglong),
                    ("avail_extended", ctypes.c_ulonglong),
                ]

            m = Memory()
            m.length = ctypes.sizeof(m)
            return (
                m.total_phys
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
                else None
            )
        pages = os.sysconf("SC_PHYS_PAGES")
        return pages * os.sysconf("SC_PAGE_SIZE")
    except (AttributeError, OSError, ValueError):
        return None


def reconcile(
    attempted_ids: list[str],
    accepted: int,
    statuses: dict[str, int],
    committed_traces: int,
    committed_spans: int,
) -> dict[str, Any]:
    return {
        "attempted_traces": len(attempted_ids),
        "accepted_responses": accepted,
        "committed_unique_traces": committed_traces,
        "committed_spans": committed_spans,
        "duplicates": max(0, len(set(attempted_ids)) - committed_traces),
        "drops_errors_by_status": {
            str(k): v for k, v in statuses.items() if not 200 <= int(k) < 300
        },
    }
