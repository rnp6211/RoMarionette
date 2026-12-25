"""Docker and ROS 2 parity integration tests for RoMarionette."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


def _cli_base_cmd() -> list[str]:
    """Resolve the romarionette CLI command for the active environment."""
    exe_name = "romarionette.exe" if os.name == "nt" else "romarionette"
    venv_cli = Path(sys.executable).with_name(exe_name)
    if venv_cli.is_file():
        return [str(venv_cli)]

    which_cli = shutil.which("romarionette")
    if which_cli is not None:
        return [which_cli]

    return [sys.executable, "-m", "typer", "romarionette.cli.main", "run"]


@pytest.mark.integration
def test_cli_workspace_end_to_end_pipeline(tmp_path: Path) -> None:
    """Verify the full workspace CLI pipeline exits cleanly end to end."""
    base_cmd = _cli_base_cmd()
    workspace_arg = str(tmp_path)
    steps = [
        ["init", "--path", workspace_arg],
        ["ready", "--ci", "--path", workspace_arg],
        ["sync", "--path", workspace_arg],
        ["audit", "--path", workspace_arg],
        ["coverage", "--path", workspace_arg],
        ["test", "--dry-run", "--path", workspace_arg],
    ]

    for step in steps:
        proc = subprocess.run(
            [*base_cmd, *step],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, (
            f"Command {step} failed with code {proc.returncode}\n"
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        )


@pytest.mark.integration
def test_ros_toolchain_available_when_ros_distro_set() -> None:
    """Verify the ros2 CLI is discoverable when ROS_DISTRO is configured."""
    if not os.environ.get("ROS_DISTRO"):
        pytest.skip("ROS_DISTRO not set")
    assert shutil.which("ros2") is not None
