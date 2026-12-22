"""Cross-platform local TracePilot operations (stdlib only)."""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def ensure_env(root: Path = ROOT) -> bool:
    """Create .env once, replacing the template password with a fresh secret."""
    destination = root / ".env"
    if destination.exists():
        return False
    source = root / ".env.example"
    content = source.read_text(encoding="utf-8")
    password = secrets.token_urlsafe(32)
    lines = [
        f"POSTGRES_PASSWORD={password}" if line.startswith("POSTGRES_PASSWORD=") else line
        for line in content.splitlines()
    ]
    destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        destination.chmod(0o600)
    except OSError:
        pass
    return True


def command_plan(task: str, root: Path = ROOT, *, skip_e2e: bool = False) -> list[list[str]]:
    """Return native argv arrays, suitable for dry-run inspection and tests."""
    py = ["uv", "run"]
    if task == "setup":
        return [
            ["docker", "info"],
            ["uv", "sync", "--locked"],
            ["npm", "ci"],
            ["docker", "compose", "up", "-d", "--wait", "db", "redis"],
            [*py, "alembic", "upgrade", "head"],
        ]
    if task == "seed":
        return [[*py, "python", "-m", "tracepilot_api.seed"]]
    if task == "start":
        return [["docker", "compose", "up", "--build", "-d", "--wait"]]
    if task == "smoke":
        return [
            [*py, "python", "-m", "tracepilot_api.worker_health"],
            [*py, "python", "examples/support_demo.py"],
        ]
    if task == "validate":
        commands = [
            [*py, "ruff", "check", "."],
            [*py, "ruff", "format", "--check", "."],
            [*py, "mypy", "src/tracepilot", "src/tracepilot_eval", "src/tracepilot_api"],
            [*py, "pytest", "tests/unit", "-q"],
            [*py, "pytest", "tests/integration", "-q"],
        ]
        for script in ("format:check", "lint", "typecheck", "test", "check:api", "build"):
            commands.append(["npm", "run", script])
        if not skip_e2e:
            commands.append(["npm", "run", "e2e"])
        return commands
    if task == "shutdown":
        return [["docker", "compose", "stop"]]
    raise ValueError(f"Unknown task: {task}")


def run(
    argv: list[str], cwd: Path = ROOT, *, capture: bool = False
) -> subprocess.CompletedProcess[str]:
    # Windows only starts npm.cmd and friends when given the resolved path.
    executable = shutil.which(argv[0]) or argv[0]
    return subprocess.run(  # noqa: S603
        [executable, *argv[1:]], cwd=cwd, text=True, capture_output=capture, check=False
    )


def checked(argv: list[str], cwd: Path = ROOT) -> None:
    print("$ " + " ".join(argv))
    result = run(argv, cwd)
    if result.returncode:
        raise RuntimeError(f"Command failed with exit code {result.returncode}: {argv[0]}")


def get(url: str) -> int:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
        return response.status


def smoke(api_port: int, web_port: int) -> None:
    base = f"http://127.0.0.1:{api_port}"
    for path in ("/health/live", "/health/ready"):
        try:
            status = get(base + path)
        except Exception as exc:
            raise RuntimeError(f"API {path} failed: {type(exc).__name__}") from None
        if status != 200:
            raise RuntimeError(f"API {path} returned HTTP {status}")
        print(f"PASS {path}")
    try:
        status = get(f"http://127.0.0.1:{web_port}/login")
    except Exception as exc:
        raise RuntimeError(f"Web /login failed: {type(exc).__name__}") from None
    if status != 200:
        raise RuntimeError(f"Web /login returned HTTP {status}")
    print("PASS web /login")

    probe = run(["docker", "compose", "ps", "--status", "running", "--services"], capture=True)
    if probe.returncode == 0 and "worker" in probe.stdout.splitlines():
        worker_cmd = [
            "docker",
            "compose",
            "exec",
            "-T",
            "worker",
            "python",
            "-m",
            "tracepilot_api.worker_health",
        ]
    else:
        worker_cmd = ["uv", "run", "python", "-m", "tracepilot_api.worker_health"]
    checked(worker_cmd)

    created = run(
        [
            "uv",
            "run",
            "python",
            "-m",
            "tracepilot_api.admin",
            "create-project",
            "--name",
            "smoke-" + secrets.token_hex(6),
        ],
        capture=True,
    )
    if created.returncode:
        raise RuntimeError("Could not create temporary smoke project")
    output = created.stdout
    key = next(
        (
            line.split(":", 1)[1].strip()
            for line in output.splitlines()
            if line.startswith("project_key:")
        ),
        None,
    )
    key_id = next(
        (
            line.split(":", 1)[1].strip()
            for line in output.splitlines()
            if line.startswith("key_id:")
        ),
        None,
    )
    if not key or not key_id:
        raise RuntimeError("Admin CLI did not return temporary credentials")
    try:
        env = os.environ.copy()
        env["TRACEPILOT_API_URL"] = base
        env["TRACEPILOT_API_KEY"] = key
        demo = subprocess.run(  # noqa: S603, S607
            ["uv", "run", "python", "examples/support_demo.py"],  # noqa: S607
            cwd=ROOT,
            env=env,
            check=False,
        )
        if demo.returncode:
            raise RuntimeError("Support demo end-to-end verification failed")
        print("PASS end-to-end trace ingest and read")
    finally:
        revoked = run(
            ["uv", "run", "python", "-m", "tracepilot_api.admin", "revoke-key", "--key-id", key_id],
            capture=True,
        )
        if revoked.returncode:
            print("FAIL temporary smoke key revocation", file=sys.stderr)
            raise RuntimeError("Could not revoke temporary smoke key")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=("setup", "seed", "start", "smoke", "validate", "shutdown"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-e2e", action="store_true")
    parser.add_argument(
        "--api-port", type=int, default=int(os.getenv("TRACEPILOT_API_PORT", "8000"))
    )
    parser.add_argument(
        "--web-port", type=int, default=int(os.getenv("TRACEPILOT_WEB_PORT", "3000"))
    )
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.dry_run:
            for command in command_plan(args.task, skip_e2e=args.skip_e2e):
                print(" ".join(command))
            return 0
        if args.task == "setup":
            for tool in ("uv", "docker", "npm"):
                if shutil.which(tool) is None:
                    raise RuntimeError(f"Required executable not found: {tool}")
            if ensure_env():
                print("Created .env with a generated local database password.")
            for command in command_plan("setup"):
                cwd = ROOT / "apps" / "web" if command[:2] == ["npm", "ci"] else ROOT
                checked(command, cwd)
        elif args.task == "smoke":
            smoke(args.api_port, args.web_port)
        elif args.task == "shutdown":
            checked(["docker", "compose", "down" if args.remove else "stop"])
            print("Named volumes and stored data were kept.")
        else:
            for command in command_plan(args.task, skip_e2e=args.skip_e2e):
                cwd = ROOT / "apps" / "web" if command[0] == "npm" else ROOT
                checked(command, cwd)
            if args.task == "seed":
                print(
                    "Seeded 150 synthetic demo traces, an empty demo project, evaluation cases, "
                    "and demo prompts (idempotent)."
                )
            if args.task == "start":
                for label, service, port, path in (
                    ("Web", "web", "3000", "/"),
                    ("API docs", "api", "8000", "/docs"),
                ):
                    # Compose knows the published address, wherever the port was configured.
                    published = run(["docker", "compose", "port", service, port], capture=True)
                    print(f"{label}: http://{published.stdout.strip()}{path}")
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
