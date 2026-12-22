from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

_TASKS_PATH = Path(__file__).resolve().parents[3] / "scripts" / "tasks.py"
_SPEC = importlib.util.spec_from_file_location("tracepilot_operational_tasks", _TASKS_PATH)
assert _SPEC is not None and _SPEC.loader is not None
tasks = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tasks)


def test_ensure_env_creates_random_password_only_once() -> None:
    with tempfile.TemporaryDirectory(dir=tasks.ROOT) as temporary:
        root = Path(temporary)
        (root / ".env.example").write_text(
            "POSTGRES_PASSWORD=change-me-local-only\nTRACEPILOT_API_PORT=8000\n", encoding="utf-8"
        )
        assert tasks.ensure_env(root)
        first = (root / ".env").read_text(encoding="utf-8")
        password = first.splitlines()[0].split("=", 1)[1]
        assert len(password) >= 40
        assert password != "change-me-local-only"
        (root / ".env").write_text("POSTGRES_PASSWORD=kept-secret\n", encoding="utf-8")
        assert not tasks.ensure_env(root)
        assert (root / ".env").read_text(encoding="utf-8") == "POSTGRES_PASSWORD=kept-secret\n"


@pytest.mark.parametrize("task", ["setup", "seed", "start", "smoke", "validate", "shutdown"])
def test_command_plans_have_expected_commands(task: str) -> None:
    plan = tasks.command_plan(task, skip_e2e=True)
    assert plan
    assert all(isinstance(command, list) and command for command in plan)
    if task == "setup":
        assert ["docker", "compose", "up", "-d", "--wait", "db", "redis"] in plan
    elif task == "seed":
        assert plan == [["uv", "run", "python", "-m", "tracepilot_api.seed"]]
    elif task == "shutdown":
        assert plan == [["docker", "compose", "stop"]]
    elif task == "validate":
        assert not any("e2e" in command for command in plan)


def test_shutdown_plan_never_removes_volumes() -> None:
    for command in tasks.command_plan("shutdown"):
        assert "-v" not in command


def test_printed_plan_does_not_leak_environment_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("POSTGRES_PASSWORD", "unique-secret-for-test")
    assert tasks.main(["setup", "--dry-run"]) == 0
    assert "unique-secret-for-test" not in capsys.readouterr().out


def test_every_powershell_script_parses() -> None:
    executable = shutil.which("pwsh") or shutil.which("powershell")
    if executable is None:
        pytest.fail("PowerShell is required to parse the operational .ps1 scripts")
    paths = sorted((tasks.ROOT / "scripts").glob("*.ps1"))
    assert paths
    parser = (
        "$errors=$null; [System.Management.Automation.Language.Parser]::ParseFile("
        "$env:TRACEPILOT_PS_FILE,[ref]$null,[ref]$errors) > $null; "
        "if ($errors.Count) { $errors | ForEach-Object { Write-Error $_ }; exit 1 }"
    )
    for path in paths:
        environment = os.environ.copy()
        environment["TRACEPILOT_PS_FILE"] = str(path)
        result = subprocess.run(
            [executable, "-NoProfile", "-NonInteractive", "-Command", parser],
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"PowerShell parse failed for {path.name}: {result.stderr}"
