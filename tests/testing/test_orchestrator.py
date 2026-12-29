"""Unit tests for the end-to-end test session orchestrator and JUnit XML helpers."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from romarionette.core.artifacts.ledger import BenchmarkLedger
from romarionette.core.testing.orchestrator import (
    CaseReport,
    TestRunConfig,
    parse_junit_xml,
    render_junit_xml,
    run_test_session,
)
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    TargetConfig,
    TestSuiteConfig,
)


def _config() -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="orch_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        test_suites={
            "alpha": TestSuiteConfig(runner="pytest", packages=["pkg_a"], priority="P1"),
            "beta": TestSuiteConfig(runner="pytest", packages=["pkg_b"], priority="P0"),
        },
    )


def test_junit_xml_roundtrip(tmp_path: Path) -> None:
    cases = [
        CaseReport(full_name="a.pass", suite="alpha", status="passed", wall_time_s=0.5),
        CaseReport(
            full_name="b.fail", suite="beta", status="failed", wall_time_s=1.2, message="boom"
        ),
    ]
    xml_text = render_junit_xml("orch_demo", cases)
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(xml_text, encoding="utf-8")

    parsed = parse_junit_xml(xml_path)
    assert [(c.full_name, c.status, c.message) for c in parsed] == [
        ("a.pass", "passed", ""),
        ("b.fail", "failed", "boom"),
    ]


def test_run_test_session_orders_by_priority_writes_artifacts_and_ledger(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_runner(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    baseline_path = tmp_path / "baseline.json"
    outcome = run_test_session(
        tmp_path,
        _config(),
        TestRunConfig(
            output_dir=tmp_path / "artifacts",
            save_baseline_path=baseline_path,
            git_commit="abc1234",
        ),
        runner=fake_runner,
    )
    assert outcome.exit_code == 0
    assert [c.full_name for c in outcome.cases] == ["beta", "alpha"]
    assert outcome.artifact_dir is not None
    assert (outcome.artifact_dir / "summary.json").is_file()
    assert (outcome.artifact_dir / "timeline.jsonl").is_file()
    assert (outcome.artifact_dir / "report.html").is_file()
    assert (outcome.artifact_dir / "junit.xml").is_file()
    assert baseline_path.is_file()
    assert json.loads(baseline_path.read_text(encoding="utf-8"))["project"] == "orch_demo"

    ledger_entries = BenchmarkLedger(tmp_path / ".marionette" / "benchmark_ledger.jsonl").read_all()
    assert len(ledger_entries) == 1
    assert ledger_entries[0]["passed"] is True


def test_run_test_session_retries_marks_flaky_and_fail_fast_stops(tmp_path: Path) -> None:
    attempt_count = 0

    def flaky_then_fail(cmd, **kwargs):
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="transient")
        if attempt_count == 2:
            return subprocess.CompletedProcess(cmd, 0, stdout="recovered", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="hard failure")

    outcome = run_test_session(
        tmp_path,
        _config(),
        TestRunConfig(output_dir=tmp_path / "artifacts", retries=1, fail_fast=True),
        runner=flaky_then_fail,
    )
    assert outcome.exit_code == 1
    assert outcome.cases[0].full_name == "beta"
    assert outcome.cases[0].flaky is True
    assert outcome.cases[1].full_name == "alpha"
    assert outcome.cases[1].status == "failed"
    assert outcome.root_cause_card is not None
    assert "hard failure" in outcome.root_cause_card
