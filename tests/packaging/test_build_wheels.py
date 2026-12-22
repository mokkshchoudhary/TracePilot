from __future__ import annotations

import email
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_build_and_verify_local_wheels(tmp_path: Path) -> None:
    output = tmp_path / "dist"
    result = subprocess.run(
        [sys.executable, "scripts/build_wheels.py", "--out", str(output), "--verify"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    sdk_wheel = next(output.glob("tracepilot_sdk-*.whl"))
    assert next(output.glob("tracepilot-*.whl"))
    with zipfile.ZipFile(sdk_wheel) as wheel:
        names = wheel.namelist()
        assert all(name.startswith(("tracepilot/", "tracepilot_sdk-")) for name in names)
        modules = [name for name in names if name.endswith(".py")]
        assert modules
        assert all(name.startswith("tracepilot/") for name in modules)
        assert not any(name.startswith(("tracepilot_api/", "tracepilot_eval/")) for name in names)
        metadata_name = next(name for name in names if name.endswith(".dist-info/METADATA"))
        metadata = email.message_from_bytes(wheel.read(metadata_name))
        requirements = metadata.get_all("Requires-Dist", [])
        base = {value.split(";", 1)[0].strip() for value in requirements if "extra ==" not in value}
        assert base == {"httpx>=0.27", "pyyaml>=6.0"}
        optional = {value.split(";", 1)[0].strip() for value in requirements if "extra ==" in value}
        assert optional == {
            "opentelemetry-sdk>=1.27",
            "opentelemetry-exporter-otlp-proto-http>=1.27",
        }
