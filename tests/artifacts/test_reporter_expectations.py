"""Tests for expectation/invariant/evidence wiring in reporter and diagnosis."""

from __future__ import annotations

import json
from pathlib import Path

from romarionette.core.artifacts.evidence import EvidenceFrame, FailureCallout, HudSnapshot
from romarionette.core.artifacts.reporter import (
    RunSummary,
    diagnose_run,
    format_root_cause_card,
    write_artifact_bundle,
)
from romarionette.core.sim.bridge import Pose
from romarionette.core.testing.expectations import ExpectationResult


def test_write_artifact_bundle_persists_expectations_steps_and_evidence_svg(tmp_path: Path) -> None:
    expectations = {
        "summary": {
            "total": 2,
            "passed": 1,
            "failed": 1,
            "invariants_total": 1,
            "invariants_failed": 0,
        },
        "has_expectations": True,
        "expectations": [
            {
                "name": "pose(rover)",
                "passed": False,
                "expected": "(1.000, 0.000) ±0.03m",
                "actual": "(0.910, 0.020)",
                "delta": 0.092,
                "unit": "m",
                "step_idx": 1,
                "step_title": "dock",
                "sim_time_s": 4.2,
                "severity": "error",
            }
        ],
        "invariants": [],
    }
    steps = [
        {
            "step_idx": 1,
            "step_total": 1,
            "title": "dock",
            "sim_start_s": 1.0,
            "sim_end_s": 4.2,
            "sim_duration_s": 3.2,
            "wall_duration_s": 0.1,
            "passed": False,
        }
    ]
    frames = [
        EvidenceFrame(
            frame_idx=0,
            sim_time_s=4.2,
            hud=HudSnapshot(
                sim_time_s=4.2, step_idx=1, step_total=1, step_title="dock", expectations_failed=1
            ),
            poses={"rover": Pose(0.91, 0.02, 0.0, 0.0)},
            callout=FailureCallout(
                label="pose(rover)",
                expected="(1.000, 0.000) ±0.03m",
                actual="(0.910, 0.020)",
                delta="0.0920m",
                entity="rover",
                target_pose={"x": 1.0, "y": 0.0, "yaw": 0.0},
                actual_pose={"x": 0.91, "y": 0.02, "yaw": 0.0},
                tol_m=0.03,
            ),
        )
    ]
    summary = RunSummary(
        suite="warehouse",
        passed=False,
        git_commit="abc1234",
        sim_time_s=4.2,
        failure_reason="Expectation failed: pose(rover)",
    )
    artifacts = write_artifact_bundle(
        tmp_path,
        summary,
        [],
        expectations=expectations,
        steps=steps,
        evidence_frames=frames,
        sim_logs="[t=1.00] [WARN] [bringup]: init\n[t=4.20] [ERROR] [ctrl]: dock error\n",
    )

    assert "expectations.json" in artifacts
    assert "steps.json" in artifacts
    assert "evidence_sheet.svg" in artifacts
    assert "raw_frames/frames_meta.json" in artifacts

    diag = json.loads((tmp_path / "diagnosis.json").read_text(encoding="utf-8"))
    assert "EXPECTATION_FAILED" in diag["categories"]
    assert len(diag["bringup_warnings"]) == 1
    assert any("[ERROR]" in line for line in diag["ros_log_warnings_errors"])

    report_html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "evidence_sheet.svg" in report_html
    assert "pose(rover)" in report_html
    assert "(1.000, 0.000)" in report_html


def test_diagnose_run_flags_zero_expectations_and_invariant_violation() -> None:
    summary_ok = RunSummary(suite="s", passed=True, git_commit="abc")
    diag_zero = diagnose_run(
        summary_ok,
        [],
        expectations={"has_expectations": False, "expectations": [], "invariants": []},
    )
    assert "ZERO_EXPECTATIONS" in diag_zero["categories"]

    summary_fail = RunSummary(suite="s", passed=False, git_commit="abc", failure_reason="bad")
    diag_inv = diagnose_run(
        summary_fail,
        [],
        expectations={
            "has_expectations": True,
            "expectations": [],
            "invariants": [{"name": "invariant:no_fatal_ros_logs", "passed": False}],
        },
    )
    assert "INVARIANT_VIOLATION" in diag_inv["categories"]


def test_root_cause_card_includes_expected_vs_actual() -> None:
    failed = ExpectationResult(
        name="pose(rover_beta)",
        passed=False,
        expected="(1.000, 0.000) ±0.03m",
        actual="(0.910, 0.020)",
        delta=0.092,
        unit="m",
        tolerance=0.03,
        step_idx=2,
        step_title="hold dock",
        sim_time_s=4.5,
    )
    summary = RunSummary(
        suite="warehouse", passed=False, git_commit="abc", failure_reason="pose miss"
    )
    card = format_root_cause_card(summary, failed_expectation=failed)
    assert "EXPECTED:" in card
    assert "ACTUAL:" in card
    assert "0.0920m" in card
