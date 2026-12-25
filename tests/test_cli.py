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
    result = runner.invoke(app, ["replay"])
    assert result.exit_code == 2
    assert "Phase 4" in result.output


def test_cli_test_dry_run_prints_domain_and_waves(tmp_path: Path) -> None:
    init_result = runner.invoke(app, ["init", "--path", str(tmp_path)])
    assert init_result.exit_code == 0

    dry_result = runner.invoke(app, ["test", "--path", str(tmp_path), "--dry-run"])
    assert dry_result.exit_code == 0
    assert "ROS_DOMAIN_ID=" in dry_result.output
    assert "readonly-parallel" in dry_result.output
    assert "mutating-fast" in dry_result.output
    assert "mutating-slow" in dry_result.output


def test_cli_test_errors_exit_one(tmp_path: Path) -> None:
    missing_result = runner.invoke(app, ["test", "--path", str(tmp_path), "--dry-run"])
    assert missing_result.exit_code == 1
    assert "Error:" in missing_result.output

    _write_manifest_with_contracts(tmp_path)
    bad_tier_result = runner.invoke(
        app, ["test", "--path", str(tmp_path), "--tier", "invalid", "--dry-run"]
    )
    assert bad_tier_result.exit_code == 1
    assert "Error:" in bad_tier_result.output

    run_result = runner.invoke(
        app, ["test", "--path", str(tmp_path), "--tier", "1", "--stage", "nav"]
    )
    assert run_result.exit_code == 0
    assert "ROS_DOMAIN_ID=" in run_result.output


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


def test_pytest_plugin_fixtures_work_without_gazebo(
    marionette_sim: object,
    marionette_bag: object,
    marionette_assert: object,
) -> None:
    from romarionette.core import Pose
    from romarionette.core.harness import MarionetteBagHelper, MarionetteSimHelper

    assert isinstance(marionette_sim, MarionetteSimHelper)
    assert isinstance(marionette_bag, MarionetteBagHelper)
    assert marionette_sim.teleport("rover", Pose(x=1.0, y=2.0)) is True
    assert marionette_sim.wait_sim(0.25) == pytest.approx(0.25)
    assert marionette_bag.events() == []
    assert marionette_bag.markers() == []
    assert marionette_bag.sim_duration_s() == 0.0
    assert marionette_assert.pose_within(Pose(x=1.0, y=2.0), Pose(x=1.01, y=2.01)) is True  # type: ignore[attr-defined]
    assert marionette_assert.pose_within(Pose(x=1.0, y=2.0), Pose(x=1.1, y=2.0)) is False  # type: ignore[attr-defined]


def test_core_reexports_phase3_symbols() -> None:
    from romarionette import core

    expected = [
        "WAVE_ORDER",
        "Pose",
        "ScenarioSequence",
        "SimBridgeClient",
        "TestCaseSpec",
        "allocate_domain_id",
        "build_bridge_command",
        "filter_by_changed_packages",
        "filter_by_tier",
        "schedule_waves",
    ]
    for name in expected:
        assert hasattr(core, name)


def _write_manifest_with_contracts(workspace: Path) -> None:
    manifest = workspace / "marionette.yaml"
    manifest.write_text(
        """version: 1
project: test-rover
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
subsystems:
  localization:
    contracts:
      - id: loc.odom
        required_tier: 1
""",
        encoding="utf-8",
    )


def test_cli_audit_clean_and_violation(tmp_path: Path) -> None:
    init_result = runner.invoke(app, ["init", "--path", str(tmp_path)])
    assert init_result.exit_code == 0

    src_dir = tmp_path / "src" / "pkg"
    src_dir.mkdir(parents=True)
    node_file = src_dir / "node.py"
    node_file.write_text("def step(dt: float) -> float:\n    return dt\n", encoding="utf-8")

    clean_result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert clean_result.exit_code == 0
    assert clean_result.output.strip() == "Audit passed: 0 violations."

    node_file.write_text("import time\n\ntime.sleep(1.0)\n", encoding="utf-8")
    violation_result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert violation_result.exit_code == 1
    assert f"{node_file}:3:" in violation_result.output


def test_cli_audit_missing_manifest_exits_one(tmp_path: Path) -> None:
    result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "Error:" in result.output


def test_cli_coverage_pass_missing_and_over_tiered(tmp_path: Path) -> None:
    _write_manifest_with_contracts(tmp_path)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    test_file = tests_dir / "test_loc.py"

    missing_result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert missing_result.exit_code == 1
    assert "[GAP] localization.loc.odom: missing" in missing_result.output

    test_file.write_text(
        """@marionette.covers("localization", "loc.odom", 2)
def test_odom_slow():
    pass
""",
        encoding="utf-8",
    )
    over_tiered_result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert over_tiered_result.exit_code == 1
    assert "[GAP] localization.loc.odom: over_tiered" in over_tiered_result.output
    assert "required=1, found=[2]" in over_tiered_result.output

    custom_tests = tmp_path / "custom_tests"
    custom_tests.mkdir()
    (custom_tests / "test_odom.py").write_text(
        """@marionette.covers("localization", "loc.odom", 1)
def test_odom_fast():
    pass
""",
        encoding="utf-8",
    )
    pass_result = runner.invoke(
        app,
        ["coverage", "--path", str(tmp_path), "--tests-dir", str(custom_tests)],
    )
    assert pass_result.exit_code == 0
    assert pass_result.output.strip() == "Coverage passed: 1 test marker(s) checked."


def test_cli_coverage_missing_manifest_exits_one(tmp_path: Path) -> None:
    result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "Error:" in result.output
