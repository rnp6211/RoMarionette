"""Tests for wiring `romarionette test` CLI to core/orchestrator.py."""

from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.testing.orchestrator import TestRunOutcome

runner = CliRunner()


def _write_minimal_manifest(workspace: Path) -> None:
    (workspace / "marionette.yaml").write_text(
        """version: 1
project: cli_orch_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
test_suites:
  unit:
    runner: pytest
    packages: []
""",
        encoding="utf-8",
    )


def test_cli_test_invokes_run_test_session_and_propagates_exit_code(tmp_path: Path) -> None:
    _write_minimal_manifest(tmp_path)
    fake_outcome = TestRunOutcome(
        exit_code=1,
        domain_id=42,
        cases=[],
        regressions=[],
        budget_breaches=[],
        artifact_dir=tmp_path / ".marionette" / "artifacts" / "run1",
        root_cause_card="ROOT CAUSE: mock assertion failure",
    )
    with patch("romarionette.cli.testing.run_test_session", return_value=fake_outcome) as mock_run:
        result = runner.invoke(
            app,
            ["test", "--path", str(tmp_path), "--suite", "unit", "--retries", "1"],
        )

    assert result.exit_code == 1
    assert mock_run.called
    call_cfg = mock_run.call_args.args[2]
    assert call_cfg.suite == "unit"
    assert call_cfg.retries == 1
    assert "ROOT CAUSE: mock assertion failure" in result.stdout


def test_cli_test_dry_run_and_trend_flags(tmp_path: Path) -> None:
    _write_minimal_manifest(tmp_path)
    fake_outcome = TestRunOutcome(
        exit_code=0,
        domain_id=7,
        cases=[],
        regressions=[],
        budget_breaches=[],
        artifact_dir=None,
        root_cause_card=None,
    )
    with patch("romarionette.cli.testing.run_test_session", return_value=fake_outcome) as mock_run:
        result = runner.invoke(app, ["test", "--path", str(tmp_path), "--dry-run"])
    assert result.exit_code == 0
    assert mock_run.call_args.args[2].dry_run is True

    trend_res = runner.invoke(app, ["test", "--path", str(tmp_path), "--trend"])
    assert trend_res.exit_code == 0


def test_cli_test_compare_only_detects_regression_exit_3(tmp_path: Path) -> None:
    _write_minimal_manifest(tmp_path)
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"metrics": {"case_a": {"latency_ms": 10.0}}}\n', encoding="utf-8")
    summary = tmp_path / "summary.json"
    summary.write_text('{"metrics": {"case_a": {"latency_ms": 25.0}}}\n', encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "test",
            "--path",
            str(tmp_path),
            "--compare-only",
            "--baseline",
            str(baseline),
            "--output",
            str(summary),
        ],
    )
    assert result.exit_code == 3


def test_cli_test_runs_real_pytest_suite_and_writes_artifacts(tmp_path: Path) -> None:
    _write_minimal_manifest(tmp_path)
    tfile = tmp_path / "test_real.py"
    tfile.write_text("def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8")

    out_dir = tmp_path / "artifacts"
    result = runner.invoke(
        app,
        ["test", "--path", str(tmp_path), "--suite", "unit", "--output", str(out_dir)],
    )
    assert result.exit_code == 0, result.stdout
    for name in ("summary.json", "timeline.jsonl", "report.html", "junit.xml"):
        assert (out_dir / name).is_file()
