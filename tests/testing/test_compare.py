"""Unit tests for the interleaved statistical A/B comparison engine."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from romarionette.core.testing.compare import (
    build_comparison_report,
    compare_artifact_bundles,
    run_ab_comparison,
    validate_compare_axes,
    write_comparison_artifacts,
)
from romarionette.core.testing.orchestrator import TestRunOutcome
from romarionette.core.workspace.schema import MarionetteConfig, TargetConfig


def _run_dict(
    *,
    passed: bool = True,
    sim_time_s: float = 5.0,
    rtf_mean: float = 0.95,
    errors: int = 0,
    steps: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "passed": passed,
        "sim_time_s": sim_time_s,
        "rtf_mean": rtf_mean,
        "errors": errors,
        "steps": steps
        if steps is not None
        else [
            {
                "step_idx": 1,
                "title": "approach",
                "sim_duration_s": sim_time_s * 0.6,
                "passed": passed,
            },
            {"step_idx": 2, "title": "hold", "sim_duration_s": sim_time_s * 0.4, "passed": passed},
        ],
    }


def test_validate_compare_axes_rejects_dual_axis_unless_allowed() -> None:
    validate_compare_axes("main", "HEAD", None, None)
    validate_compare_axes("main", "main", Path("a.yaml"), Path("b.yaml"))
    with pytest.raises(ValueError, match="dual-axis"):
        validate_compare_axes("main", "HEAD", Path("a.yaml"), Path("b.yaml"))
    validate_compare_axes("main", "HEAD", Path("a.yaml"), Path("b.yaml"), allow_dual_diff=True)


def test_build_comparison_report_3_rounds_detects_ci_regression() -> None:
    base = [
        _run_dict(sim_time_s=10.0, rtf_mean=0.95),
        _run_dict(sim_time_s=10.2, rtf_mean=0.94),
        _run_dict(sim_time_s=9.8, rtf_mean=0.96),
    ]
    cand = [
        _run_dict(sim_time_s=12.0, rtf_mean=0.75),
        _run_dict(sim_time_s=12.2, rtf_mean=0.74),
        _run_dict(sim_time_s=11.8, rtf_mean=0.76),
    ]
    report = build_comparison_report(
        "warehouse",
        base,
        cand,
        base_label="main",
        cand_label="HEAD",
        expected_rounds=3,
    )
    assert report.verdict == "REGRESSED"
    assert report.completed_rounds == 3
    sim_metric = next(m for m in report.metrics if m.name == "sim_time_s")
    assert sim_metric.ci_available is True
    assert sim_metric.regressed is True
    assert sim_metric.percent_low > 0.0
    rtf_metric = next(m for m in report.metrics if m.name == "rtf_mean")
    assert rtf_metric.regressed is True
    assert len(report.steps) == 2
    assert report.steps[0].changed is True


def test_build_comparison_report_single_round_and_zero_baseline() -> None:
    # 1 round: no CI available -> UNVERIFIED_CI when passing
    rep_ok = build_comparison_report(
        "warehouse",
        [_run_dict(sim_time_s=10.0, errors=0)],
        [_run_dict(sim_time_s=10.1, errors=0)],
        base_label="base",
        cand_label="cand",
        expected_rounds=1,
    )
    assert rep_ok.verdict == "UNVERIFIED_CI"
    assert all(not m.ci_available for m in rep_ok.metrics)

    # Zero baseline errors -> regression without ZeroDivisionError
    rep_err = build_comparison_report(
        "warehouse",
        [_run_dict(sim_time_s=10.0, errors=0)],
        [_run_dict(sim_time_s=10.0, errors=2)],
        base_label="base",
        cand_label="cand",
        expected_rounds=1,
    )
    assert rep_err.verdict == "REGRESSED"
    err_metric = next(m for m in rep_err.metrics if m.name == "errors")
    assert err_metric.regressed is True


def test_run_ab_comparison_interleaves_rounds_and_writes_artifacts(tmp_path: Path) -> None:
    cfg = MarionetteConfig(
        version=1,
        project="warehouse",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
    )
    call_order: list[str] = []

    def fake_run(
        ws: Path, _cfg: MarionetteConfig, run_cfg: object, **_kwargs: object
    ) -> TestRunOutcome:
        out_dir = run_cfg.output_dir  # type: ignore[attr-defined]
        label = "base" if "baseline" in str(out_dir) else "cand"
        call_order.append(label)
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "summary.json").write_text(
            json.dumps({"passed": True, "sim_time_s": 5.0 if label == "base" else 5.05}),
            encoding="utf-8",
        )
        return TestRunOutcome(
            exit_code=0,
            domain_id=101,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=Path(out_dir),
            root_cause_card=None,
        )

    with patch("romarionette.core.testing.compare.run_test_session", side_effect=fake_run):
        report = run_ab_comparison(
            tmp_path,
            cfg,
            base_ref=None,
            cand_ref=None,
            rounds=3,
            output_dir=tmp_path / "cmp",
        )

    assert call_order == ["base", "cand", "base", "cand", "base", "cand"]
    assert report.completed_rounds == 3
    assert (tmp_path / "cmp" / "comparison.json").is_file()
    assert (tmp_path / "cmp" / "comparison.html").is_file()


def test_compare_artifact_bundles_and_write_artifacts(tmp_path: Path) -> None:
    base_dir = tmp_path / "base"
    cand_dir = tmp_path / "cand"
    base_dir.mkdir()
    cand_dir.mkdir()
    (base_dir / "summary.json").write_text(
        json.dumps({"suite": "s", "passed": True, "sim_time_s": 4.0}), encoding="utf-8"
    )
    (cand_dir / "summary.json").write_text(
        json.dumps({"suite": "s", "passed": True, "sim_time_s": 6.0}), encoding="utf-8"
    )
    (base_dir / "expectations.json").write_text(
        json.dumps({"summary": {"failed": 0}}), encoding="utf-8"
    )
    (cand_dir / "expectations.json").write_text(
        json.dumps({"summary": {"failed": 2}}), encoding="utf-8"
    )

    out_dir = tmp_path / "out"
    report = compare_artifact_bundles(base_dir, cand_dir, output_dir=out_dir)
    assert report.verdict == "REGRESSED"
    paths = write_comparison_artifacts(out_dir, report)
    assert "comparison.json" in paths
    assert "comparison.html" in paths
    assert "REGRESSED" in paths["comparison.html"].read_text(encoding="utf-8")
