"""Run the synthetic TracePilot inspect-to-regression developer story.

The API and worker must already be running and seeded. This script deliberately
never prints, copies into a report, or writes the project API key.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
TRACE_ID_RE = re.compile(r"\btrace_id=([0-9a-f]{32})\b")
SAFE_CASE_INPUT = {"question": "Where is synthetic order TP-2048?"}
STORY_DATASET = "support-story-acceptance"


def parse_trace_id(output: str) -> str | None:
    """Extract only a canonical trace ID from an example's stdout."""
    match = TRACE_ID_RE.search(output)
    return match.group(1) if match else None


def write_config(path: Path, candidate: str) -> Path:
    """Write a minimal, offline mock CLI config without interpolation hazards."""
    if candidate not in {"support-v2", "support-v3"}:
        raise ValueError("candidate must be support-v2 or support-v3")
    path.write_text(
        "\n".join(
            (
                "dataset: support-smoke-v1",
                "baseline: support-v1",
                f"candidate: {candidate}",
                "provider: mock",
                "models: [mock-support-v2]",
                "thresholds:",
                "  min_task_completion: 0.90",
                "  max_error_rate: 0.05",
                "  max_p95_latency_ms: 3000",
                "  max_quality_drop: 0.02",
                "",
            )
        ),
        encoding="utf-8",
    )
    return path


def expected_exit_code(actual: int, expected: int, label: str) -> None:
    if actual != expected:
        raise StoryFailure(f"{label}: expected exit code {expected}, got {actual}")


def render_report(steps: list[dict[str, Any]], trace_id: str | None) -> str:
    """Render evidence from safe fields only; never accept environment data."""
    rows = [
        "# TracePilot developer story",
        "",
        f"Completed: {datetime.now(UTC).isoformat(timespec='seconds')}",
        "",
        "All data in this run is synthetic. The provider is the offline mock.",
        "",
        f"Failed support trace: `{trace_id or 'not identified'}`",
        "",
        "| Step | Result | Exit code | Evidence |",
        "| --- | --- | ---: | --- |",
    ]
    for step in steps:
        evidence = str(step.get("evidence", "")).replace("|", "\\|").replace("\n", " ")
        code = step.get("exit_code", "—")
        rows.append(f"| {step['name']} | {step['result']} | {code} | {evidence} |")
    rows.extend(("", "## Reproduction commands", "", "```powershell"))
    rows.extend([str(command) for step in steps for command in step.get("commands", [])])
    rows.extend(("```", ""))
    return "\n".join(rows)


class StoryFailure(RuntimeError):
    pass


def _check(response: httpx.Response, label: str) -> None:
    if response.status_code >= 400:
        # Do not include response bodies, which could echo submitted content.
        raise StoryFailure(f"{label}: API returned HTTP {response.status_code}")


def _trace_id_from_api(client: httpx.Client) -> str:
    response = client.get("/v1/traces", params={"limit": 100})
    _check(response, "list traces")
    items = response.json().get("items", [])
    matches = [
        item
        for item in items
        # /v1/traces items expose the root operation as "name".
        if (item.get("name") or item.get("root_name")) == "support.request"
        and item.get("status") == "error"
    ]
    if not matches:
        raise StoryFailure("support_agent completed but no failed support trace was found")
    return str(matches[0]["trace_id"])


def _tree(detail: dict[str, Any]) -> str:
    spans = detail.get("spans", [])
    by_parent: dict[str | None, list[dict[str, Any]]] = {}
    for span in spans:
        by_parent.setdefault(span.get("parent_span_id"), []).append(span)
    lines: list[str] = []

    def visit(span: dict[str, Any], depth: int) -> None:
        duration = span.get("duration_ms", 0)
        metadata = f"  {span['error_type']}" if span.get("error_type") else ""
        lines.append(
            f"{'  ' * depth}{span.get('name')}  {span.get('status')}  {duration} ms{metadata}"
        )
        for child in by_parent.get(span.get("span_id"), []):
            visit(child, depth + 1)

    roots = [span for span in spans if span.get("parent_span_id") is None]
    for root in roots:
        visit(root, 0)
    return "\n".join(lines)


def _run_cli(candidate: str, temporary: Path, env: dict[str, str]) -> tuple[int, list[str], str]:
    config = write_config(temporary / f"{candidate}.yaml", candidate)
    output = temporary / f"{candidate}-report"
    command = [
        "uv",
        "run",
        "tracepilot",
        "evaluate",
        "--config",
        str(config),
        "--output",
        str(output),
    ]
    completed = subprocess.run(  # noqa: S603 - executable and arguments are fixed here.
        command, cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    report_path = output / "report.json"
    regressions: list[str] = []
    if report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        regressions = list((report.get("pair") or {}).get("regressed_case_ids") or [])
    # Keep terminal output out of report evidence; it can contain server details.
    return completed.returncode, regressions, " ".join(command)


def run(api_url: str, report_path: Path) -> int:
    key = os.environ.get("TRACEPILOT_API_KEY")
    if not key:
        print("TRACEPILOT_API_KEY is required", file=sys.stderr)
        return 2
    env = os.environ.copy()
    env["TRACEPILOT_API_URL"] = api_url
    steps: list[dict[str, Any]] = []
    trace_id: str | None = None
    try:
        agent_cmd = [sys.executable, "examples/support_agent.py", "--scenario", "failure"]
        agent = subprocess.run(  # noqa: S603 - executable and arguments are fixed here.
            agent_cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=30, check=False
        )
        expected_exit_code(agent.returncode, 0, "failed support-agent scenario")
        trace_id = parse_trace_id(agent.stdout)
        headers = {"Authorization": f"Bearer {key}"}
        with httpx.Client(base_url=api_url.rstrip("/"), headers=headers, timeout=15) as client:
            if trace_id is None:
                trace_id = _trace_id_from_api(client)
            detail_response = client.get(f"/v1/traces/{trace_id}")
            _check(detail_response, "inspect failed trace")
            detail = detail_response.json()
            failing = next(
                (span for span in detail.get("spans", []) if span.get("name") == "orders.lookup"),
                None,
            )
            if (
                detail.get("status") != "error"
                or not failing
                or failing.get("error_type") != "TimeoutError"
            ):
                raise StoryFailure("failed trace did not contain the expected TimeoutError lookup")
            print("\nFailed trace tree\n" + _tree(detail))
            steps.append(
                {
                    "name": "Generate and inspect failed order lookup",
                    "result": "passed",
                    "exit_code": agent.returncode,
                    "evidence": f"{trace_id}; root error; orders.lookup TimeoutError",
                    "commands": ["uv run python examples/support_agent.py --scenario failure"],
                }
            )

            template_response = client.get(f"/v1/traces/{trace_id}/case-template")
            _check(template_response, "get trace case template")
            # Validate route availability; raw trace data is not copied into a case.
            template_response.json()
            dataset_response = client.post(
                "/v1/datasets",
                json={"name": STORY_DATASET, "description": "Synthetic developer story case"},
            )
            if dataset_response.status_code in (401, 403):
                owner_step = (
                    "Owner step: sign in to the web app; create dataset "
                    f"{STORY_DATASET}; add case story-{trace_id[:12]} with sanitized input "
                    f"{json.dumps(SAFE_CASE_INPUT)} and source trace {trace_id}; then click "
                    "Create snapshot. Evaluation continues on seeded support-smoke-v1."
                )
                print(owner_step)
                steps.append(
                    {
                        "name": "Create case and dataset snapshot",
                        "result": "owner session required; continued on seeded support-smoke-v1",
                        "evidence": (owner_step + " The API key is intentionally not elevated."),
                    }
                )
            else:
                _check(dataset_response, "create story dataset")
                dataset_id = dataset_response.json()["id"]
                case_response = client.post(
                    f"/v1/datasets/{dataset_id}/cases",
                    json={
                        "external_id": f"story-{trace_id[:12]}",
                        "task": "customer_support",
                        "input": SAFE_CASE_INPUT,
                        "reference_answer": "Synthetic order TP-2048 is shipped.",
                        "expected_tools": [
                            {"name": "orders.lookup", "arguments": {"order_id": "TP-2048"}}
                        ],
                        "expected_label": "pass",
                        "tags": ["developer-story", "synthetic"],
                        "source_trace_id": trace_id,
                    },
                )
                _check(case_response, "create synthetic dataset case")
                snapshot_response = client.post(
                    f"/v1/datasets/{dataset_id}/snapshots",
                    json={"note": "Synthetic developer story"},
                )
                _check(snapshot_response, "snapshot story dataset")
                steps.append(
                    {
                        "name": "Create synthetic case and snapshot",
                        "result": "passed",
                        "evidence": (
                            f"case {case_response.json().get('external_id')}; "
                            f"snapshot v{snapshot_response.json().get('version')}"
                        ),
                    }
                )

        with tempfile.TemporaryDirectory(prefix="tracepilot-story-") as temp_dir:
            temporary = Path(temp_dir)
            weak_code, regressed, weak_command = _run_cli("support-v3", temporary, env)
            expected_exit_code(weak_code, 1, "weaker support-v3 CLI gate")
            if not regressed:
                raise StoryFailure(
                    "support-v3 exited 1 but report.json contained no regressed case IDs"
                )
            print("Regressed case IDs (support-v3): " + ", ".join(regressed))
            steps.append(
                {
                    "name": "Demonstrate weaker prompt regression",
                    "result": "passed",
                    "exit_code": weak_code,
                    "evidence": ", ".join(regressed),
                    "commands": [weak_command],
                }
            )
            good_code, _, good_command = _run_cli("support-v2", temporary, env)
            expected_exit_code(good_code, 0, "fixed support-v2 CLI gate")
            steps.append(
                {
                    "name": "Verify support-v2 fix",
                    "result": "passed",
                    "exit_code": good_code,
                    "evidence": "all configured quality gates passed",
                    "commands": [good_command],
                }
            )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(steps, trace_id), encoding="utf-8")
        print(f"Story report: {report_path}")
        return 0
    except (
        StoryFailure,
        httpx.HTTPError,
        OSError,
        ValueError,
        KeyError,
        subprocess.TimeoutExpired,
    ) as exc:
        steps.append({"name": "Story completion", "result": "failed", "evidence": str(exc)})
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(render_report(steps, trace_id), encoding="utf-8")
        print(f"Developer story failed: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--report", type=Path, default=Path("artifacts/story/report.md"))
    args = parser.parse_args(argv)
    return run(args.api_url, args.report)


if __name__ == "__main__":
    raise SystemExit(main())
