from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from unittest.mock import patch

import pytest

_script = Path(__file__).resolve().parents[3] / "scripts" / "developer_story.py"
_spec = importlib.util.spec_from_file_location("tracepilot_developer_story", _script)
assert _spec and _spec.loader
_story = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_story)

StoryFailure = _story.StoryFailure
expected_exit_code = _story.expected_exit_code
parse_trace_id = _story.parse_trace_id
render_report = _story.render_report
write_config = _story.write_config


def test_write_config_targets_seeded_mock_dataset() -> None:
    class MemoryFile:
        def __init__(self) -> None:
            self.content = ""

        def write_text(self, content: str, *, encoding: str) -> int:
            assert encoding == "utf-8"
            self.content = content
            return len(content)

    config = MemoryFile()
    assert write_config(config, "support-v3") is config  # type: ignore[arg-type]

    assert config.content == (
        "dataset: support-smoke-v1\n"
        "baseline: support-v1\n"
        "candidate: support-v3\n"
        "provider: mock\n"
        "models: [mock-support-v2]\n"
        "thresholds:\n"
        "  min_task_completion: 0.90\n"
        "  max_error_rate: 0.05\n"
        "  max_p95_latency_ms: 3000\n"
        "  max_quality_drop: 0.02\n"
    )


def test_write_config_rejects_unplanned_prompt_reference() -> None:
    with pytest.raises(ValueError, match="support-v2 or support-v3"):
        write_config(None, "support-v4")  # type: ignore[arg-type]


def test_exit_code_expectation_accepts_and_rejects() -> None:
    expected_exit_code(1, 1, "weak candidate")
    with pytest.raises(StoryFailure, match="expected exit code 1, got 0"):
        expected_exit_code(0, 1, "weak candidate")


def test_report_does_not_read_or_render_environment_secrets() -> None:
    secret = "tp_test_secret_never_report"
    with patch.dict(os.environ, {"TRACEPILOT_API_KEY": secret}):
        report = render_report(
            [{"name": "CLI regression", "result": "passed", "exit_code": 1, "evidence": "case-a"}],
            "a" * 32,
        )

    assert secret not in report
    assert "All data in this run is synthetic" in report
    assert "provider is the offline mock" in report
    assert "case-a" in report


def test_parse_trace_id_from_example_output() -> None:
    trace_id = "0123456789abcdef0123456789abcdef"
    assert parse_trace_id(f"support_agent scenario=failure\ntrace_id={trace_id}\n") == trace_id
    assert parse_trace_id("trace_id=exported") is None
    assert parse_trace_id("trace_id=0123456789abcdef") is None
