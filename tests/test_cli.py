"""CLI and pytest plugin smoke tests for RoMarionette."""

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from romarionette import __version__
from romarionette.cli.main import app

runner = CliRunner()

EXPECTED_COMMANDS = [
    "ui",
    "init",
    "ready",
    "doctor",
    "sync",
    "refs",
    "audit",
    "test",
    "coverage",
    "replay",
    "harvest",
    "agent",
    "mock-agent",
    "client",
    "export",
    "deploy",
]


def test_cli_help_lists_all_subcommands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in EXPECTED_COMMANDS:
        assert command in result.output


def test_cli_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"romarionette {__version__}"


def test_unimplemented_stub_exits_nonzero() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 2
    assert "Phase 1" in result.output


def test_pytest_plugin_registers_marker_without_manifest(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--markers"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "marionette_covers" in proc.stdout
