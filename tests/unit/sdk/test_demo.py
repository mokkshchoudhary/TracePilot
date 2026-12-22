import importlib.util
from pathlib import Path

_demo_path = Path(__file__).parents[3] / "examples" / "support_demo.py"
_spec = importlib.util.spec_from_file_location("tracepilot_support_demo", _demo_path)
assert _spec and _spec.loader
_demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_demo)
render_tree = _demo.render_tree
verify_trace = _demo.verify_trace


def test_demo_verifies_and_prints_success_tree():
    trace = {
        "spans": [
            {
                "span_id": "r",
                "parent_span_id": None,
                "name": "support.request",
                "status": "ok",
                "duration_ms": 400,
            },
            {
                "span_id": "l",
                "parent_span_id": "r",
                "name": "orders.lookup",
                "status": "ok",
                "duration_ms": 50,
            },
            {
                "span_id": "g",
                "parent_span_id": "r",
                "name": "reply.generate",
                "status": "ok",
                "duration_ms": 350,
                "model": "mock-support-v1",
                "input_tokens": 120,
                "output_tokens": 28,
            },
        ]
    }
    assert verify_trace(trace, False)
    output = render_tree(trace)
    assert "support.request" in output
    assert "mock-support-v1  148 tokens" in output


def test_demo_verifies_failed_lookup():
    trace = {
        "spans": [
            {
                "span_id": "r",
                "parent_span_id": None,
                "name": "support.request",
                "status": "error",
                "duration_ms": 50,
            },
            {
                "span_id": "l",
                "parent_span_id": "r",
                "name": "orders.lookup",
                "status": "error",
                "duration_ms": 50,
                "error_type": "TimeoutError",
            },
        ]
    }
    assert verify_trace(trace, True)
    assert "TimeoutError" in render_tree(trace)
