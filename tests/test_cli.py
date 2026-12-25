"""CLI and pytest plugin smoke tests for RoMarionette."""

import subprocess
import sys
from pathlib import Path

import pytest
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
    result = runner.invoke(app, ["audit"])
    assert result.exit_code == 2
    assert "Phase 2" in result.output


def test_cli_init_doctor_ready_sync_and_refs_sync(tmp_path: Path) -> None:
    init_result = runner.invoke(
        app,
        ["init", "--role", "robot", "--target", "humble-fortress", "--path", str(tmp_path)],
    )
    assert init_result.exit_code == 0
    assert "Initialized" in init_result.output
    assert (tmp_path / "marionette.yaml").is_file()

    doctor_result = runner.invoke(app, ["doctor", "--profile", "sim", "--path", str(tmp_path)])
    assert doctor_result.exit_code == 0
    assert "[OK] manifest_exists:" in doctor_result.output
    assert "[OK] manifest_valid:" in doctor_result.output

    ready_result = runner.invoke(app, ["ready", "--path", str(tmp_path)])
    assert ready_result.exit_code == 0
    assert "[OK] manifest_valid:" in ready_result.output
    assert (tmp_path / ".marionette" / "refs" / "INDEX.md").is_file()
    assert (tmp_path / ".marionette" / "generated" / "marionette_runtime.yaml").is_file()

    sync_result = runner.invoke(app, ["sync", "--path", str(tmp_path)])
    assert sync_result.exit_code == 0
    assert "marionette_runtime.yaml" in sync_result.output

    refs_result = runner.invoke(app, ["refs", "sync", "--dry-run", "--path", str(tmp_path)])
    assert refs_result.exit_code == 0
    assert str(tmp_path / ".marionette" / "refs") in refs_result.output


def test_cli_error_exits_one(tmp_path: Path) -> None:
    bad_init = runner.invoke(app, ["init", "--role", "invalid", "--path", str(tmp_path)])
    assert bad_init.exit_code == 1

    missing_ready = runner.invoke(app, ["ready", "--path", str(tmp_path)])
    assert missing_ready.exit_code == 1

    missing_sync = runner.invoke(app, ["sync", "--path", str(tmp_path)])
    assert missing_sync.exit_code == 1

    failing_doctor = runner.invoke(app, ["doctor", "--path", str(tmp_path)])
    assert failing_doctor.exit_code == 1
    assert "[FAIL] manifest_exists:" in failing_doctor.output


def test_cli_default_path_uses_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    init_result = runner.invoke(app, ["init"])
    assert init_result.exit_code == 0
    assert (tmp_path / "marionette.yaml").is_file()

    doctor_result = runner.invoke(app, ["doctor"])
    assert doctor_result.exit_code == 0
    assert "[OK] manifest_valid:" in doctor_result.output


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
