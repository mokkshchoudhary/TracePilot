"""Build TracePilot's standalone SDK and full application wheels."""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    subprocess.run(command, cwd=cwd, env=env, check=True)  # noqa: S603


def python_in(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def verify(sdk_wheel: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="tracepilot-wheel-check-") as directory:
        venv = Path(directory) / "venv"
        run(["uv", "venv", "--python", "3.11", str(venv)])
        interpreter = python_in(venv)
        try:
            run(["uv", "pip", "install", "--offline", "--python", str(interpreter), str(sdk_wheel)])
        except subprocess.CalledProcessError:
            run(["uv", "pip", "install", "--python", str(interpreter), str(sdk_wheel)])
        run([str(interpreter), "-c", "import tracepilot; assert tracepilot.__version__ == '0.1.0'"])
        run(
            [
                str(interpreter),
                "-c",
                "import importlib.util; "
                "assert all(importlib.util.find_spec(name) is None for name in "
                "('fastapi', 'sqlalchemy', 'celery', 'psycopg'))",
            ]
        )
        executable = venv / ("Scripts/tracepilot.exe" if os.name == "nt" else "bin/tracepilot")
        run([str(executable), "--help"])
        run([str(executable), "--version"])
        run([str(executable), "evaluate", "--help"])
        smoke = """import json
import httpx
from tracepilot import TracePilot

seen = []
def handler(request):
    seen.append(request)
    body = json.loads(request.content)
    if request.url.path.endswith("/batch"):
        results = [
            {"trace_id": t["trace_id"], "status": "created", "error_code": None}
            for t in body["traces"]
        ]
        return httpx.Response(200, json={"results": results})
    return httpx.Response(201, json={"trace_id": body["trace_id"], "created": True})

client = TracePilot(
    "http://local", "test-key", transport=httpx.MockTransport(handler), batch_max_delay=0
)
@client.trace("wheel.smoke")
def work():
    with client.span("wheel.child", kind="tool"):
        return 42

assert work() == 42
assert client.flush(3)
assert len(seen) >= 1 and client.stats()["sent"] == 1, client.stats()
client.shutdown()
"""
        run([str(interpreter), "-c", smoke])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    output = args.out.resolve() if args.out.is_absolute() else (ROOT / args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    run(["uv", "build", "--wheel", "packaging/sdk", "--out-dir", str(output)])
    run(["uv", "build", "--wheel", "--out-dir", str(output)])
    sdk_wheel = next(output.glob("tracepilot_sdk-*.whl"))
    if args.verify:
        verify(sdk_wheel)
    wheels = sorted(output.glob("*.whl"))
    print("PASS: " + ", ".join(f"{wheel.name} ({wheel.stat().st_size} bytes)" for wheel in wheels))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
