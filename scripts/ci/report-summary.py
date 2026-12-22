"""Append a short, sanitised evaluation result to the Actions job summary."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main() -> int:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    report_path = Path(sys.argv[1] if len(sys.argv) > 1 else "reports/report.json")
    if not summary_path or not report_path.is_file():
        print("Evaluation summary unavailable (report or GITHUB_STEP_SUMMARY missing).")
        return 0

    report = json.loads(report_path.read_text(encoding="utf-8"))
    gates = report.get("gates", [])
    lines = ["## TracePilot offline evaluation", "", "| Gate | Result |", "| --- | --- |"]
    for gate in gates:
        name = str(gate.get("name", "gate")).replace("|", "\\|")
        result = str(gate.get("result", "unknown"))
        lines.append(f"| {name} | {result} |")
    lines.extend(["", f"CLI exit code: `{report.get('exit_code', 'unknown')}`"])
    with open(summary_path, "a", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
