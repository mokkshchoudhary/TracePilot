import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from benchmarks.cleanup import safe_cleanup_filter
from benchmarks.common import database_url, make_payload, percentile, reconcile, write_results


def test_percentiles_known_data():
    assert percentile([1, 2, 3, 4, 5], 50) == 3
    assert percentile([1, 2, 3, 4, 5], 95) == pytest.approx(4.8)
    assert percentile([], 95) is None


def test_payload_determinism_and_wire_shape():
    left = make_payload("abc123", 9, random.Random(44), span_count=20)
    right = make_payload("abc123", 9, random.Random(44), span_count=20)
    assert left == right
    assert len(left["trace_id"]) == 32 and left["environment"] == "bench"
    spans = left["spans"]
    ids = {s["span_id"] for s in spans}
    assert len(spans) <= 100 and sum(s["parent_span_id"] is None for s in spans) == 1
    assert all(s["parent_span_id"] is None or s["parent_span_id"] in ids for s in spans)
    assert all(s["ended_at"] >= s["started_at"] for s in spans)
    assert any(s["kind"] == "llm" and "input_tokens" in s for s in spans)


def test_seeded_weighted_distribution():
    rng = random.Random(812)
    counts = [len(make_payload("run", i + 1, rng)["spans"]) for i in range(1000)]
    assert set(counts) == {3, 8, 20, 50}
    assert counts.count(3) > counts.count(8) > counts.count(20) > counts.count(50)


def test_reconciliation_counts_duplicates_and_errors():
    result = reconcile(["a", "b", "a", "c"], 3, {201: 2, 200: 1, 422: 1}, 3, 17)
    assert result["attempted_traces"] == 4
    assert result["duplicates"] == 0  # unique submitted IDs equal committed IDs
    assert result["drops_errors_by_status"] == {"422": 1}
    assert reconcile(["a", "b"], 2, {200: 2}, 1, 2)["duplicates"] == 1


def test_database_url_building_does_not_print_secret(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TRACEPILOT_DB_URL", raising=False)
    monkeypatch.setenv("POSTGRES_USER", "bench user")
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret-value")
    monkeypatch.setenv("TRACEPILOT_DB_HOST", "localhost")
    monkeypatch.setenv("TRACEPILOT_DB_PORT", "5544")
    monkeypatch.setenv("POSTGRES_DB", "benchdb")
    url = database_url()
    assert "bench%20user" in url and "secret-value" in url
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "environment,session,expected",
    [
        ("bench", "bench-abc", True),
        ("development", "bench-abc", False),
        ("bench", "production", False),
        ("bench", "bench-", False),
    ],
)
def test_cleanup_refuses_unsafe_filters(environment, session, expected):
    assert safe_cleanup_filter(environment, session) is expected


def test_results_writer_omits_api_key(monkeypatch):
    root = Path(__file__).resolve().parent / "_results_test"
    root.mkdir(exist_ok=True)
    monkeypatch.setattr("benchmarks.common.Path.resolve", lambda self: root / "common.py")
    raw = {"run_id": "abc", "status": "measured"}
    out = write_results("test", raw, {"hardware": {}}, "# summary\n")
    assert json.loads((out / "raw.json").read_text()) == raw
    assert (out / "environment.json").exists() and (out / "summary.md").exists()
    text = "".join(p.read_text() for p in out.iterdir())
    assert "TRACEPILOT_API_KEY" not in text and "secret" not in text
    for child in out.iterdir():
        child.unlink()
    out.rmdir()
    (root / "results").rmdir()
    root.rmdir()
