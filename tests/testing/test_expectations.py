"""Unit tests for the expectation-vs-reality engine and soft assertion ledger."""

from __future__ import annotations

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper
from romarionette.core.testing.expectations import (
    ExpectationFacade,
    ExpectationFailure,
    ExpectationLedger,
    ExpectationResult,
)


def _make_helper(
    *,
    sim_t: float = 5.0,
    poses: dict[str, Pose] | None = None,
    topic_ages: dict[str, float] | None = None,
) -> tuple[FakeSimBackend, MarionetteSimHelper, ExpectationLedger, ExpectationFacade]:
    backend = FakeSimBackend(sim_t=sim_t, dt=0.1, poses=poses, topic_ages=topic_ages)
    backend.topic_hz = {"/odom": 20.0}  # type: ignore[attr-defined]
    backend.logs = []  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend)
    ledger = ExpectationLedger()
    facade = ExpectationFacade(helper, ledger)
    return backend, helper, ledger, facade


def test_empty_ledger_reports_no_expectations() -> None:
    ledger = ExpectationLedger()
    assert ledger.has_expectations() is False
    summary = ledger.summary()
    assert summary["total"] == 0
    assert summary["passed"] == 0
    assert summary["failed"] == 0


def test_expect_pose_pass_and_fail_records_structured_result() -> None:
    backend, _, ledger, expect = _make_helper(
        poses={"rover_beta": Pose(1.01, 0.0, 0.15, 0.0)},
    )
    ledger.begin_step(1, 2, "approach dock", sim_start_s=5.0)

    res = expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
    assert isinstance(res, ExpectationResult)
    assert res.passed is True
    assert res.unit == "m"
    assert res.tolerance == 0.03
    assert res.delta == pytest.approx(0.01, abs=1e-6)
    assert res.step_idx == 1
    assert res.step_title == "approach dock"
    assert ledger.has_expectations() is True

    # Move robot out of tolerance and verify structured failure
    backend.poses["rover_beta"] = Pose(1.12, 0.0, 0.15, 0.0)
    with pytest.raises(ExpectationFailure) as exc_info:
        expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)

    msg = str(exc_info.value)
    assert "EXPECTED" in msg
    assert "ACTUAL" in msg
    assert "DELTA" in msg
    assert len(exc_info.value.results) == 1
    failed = exc_info.value.results[0]
    assert failed.passed is False
    assert failed.delta == pytest.approx(0.12, abs=1e-6)
    assert "poses" in failed.context
    assert "topic_hz" in failed.context


def test_soft_expectations_collect_all_before_raising() -> None:
    _, _, ledger, expect = _make_helper(
        poses={"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)},
        topic_ages={"/odom": 0.05},
    )
    ledger.begin_step(1, 1, "multi-check", sim_start_s=5.0)

    with pytest.raises(ExpectationFailure) as exc_info, expect.soft():
        expect.equals("check_pass", 10, 10, unit="count")
        expect.equals("check_fail_1", 7, 10, unit="count")
        expect.metric_in_range("check_fail_2", 1.5, 0.0, 1.0, unit="m")

    assert len(exc_info.value.results) == 2
    assert [r.name for r in exc_info.value.results] == ["check_fail_1", "check_fail_2"]
    summary = ledger.summary()
    assert summary["total"] == 3
    assert summary["passed"] == 1
    assert summary["failed"] == 2


def test_expect_truth_vs_estimated_and_topic_and_log_helpers() -> None:
    backend, _, ledger, expect = _make_helper(
        poses={"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)},
        topic_ages={"/odom": 0.02},
    )
    backend.logs = [  # type: ignore[attr-defined]
        "[t=1.00] [ERROR] [bridge]: waiting for clock",
        "[t=6.00] [INFO] [ctrl]: dock acquired",
    ]
    ledger.begin_step(1, 1, "verify contracts", sim_start_s=5.0)

    r1 = expect.truth_vs_estimated(
        "rover_beta",
        Pose(1.01, 0.0, 0.15, 0.01),
        max_pos_m=0.03,
        max_yaw_rad=0.05,
    )
    assert r1.passed is True

    r2 = expect.topic_hz("/odom", min_hz=10.0)
    assert r2.passed is True

    r3 = expect.latency_within("/odom", max_ms=50.0)
    assert r3.passed is True

    # Bringup warning at t=1.00 is ignored when ignore_bringup_s=3.0
    r4 = expect.log_absent("ERROR", ignore_bringup_s=3.0)
    assert r4.passed is True

    # Post-bringup error fails
    backend.logs.append("[t=6.50] [ERROR] [ctrl]: stalled")  # type: ignore[attr-defined]
    with pytest.raises(ExpectationFailure):
        expect.log_absent("ERROR", ignore_bringup_s=3.0)


def test_expect_no_drift_and_moving_and_rtf_and_that() -> None:
    backend, _, ledger, expect = _make_helper(
        poses={"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)},
    )
    backend.rtf_sample = lambda: 0.92  # type: ignore[attr-defined]
    ledger.begin_step(1, 1, "motion checks", sim_start_s=5.0)

    r_drift = expect.no_drift("rover_beta", duration_s=0.3, max_drift_m=0.01)
    assert r_drift.passed is True

    r_rtf = expect.rtf_above(0.5)
    assert r_rtf.passed is True

    r_that = expect.that("battery_ok", True, expected=">= 20%", actual="85%", unit="%")
    assert r_that.passed is True

    # Fail moving check when robot stays stationary
    with pytest.raises(ExpectationFailure):
        expect.moving("rover_beta", duration_s=0.2, min_dist_m=0.05)

    # Pass moving check when spin_once moves robot
    orig_spin = backend.spin_once

    def moving_spin(timeout_s: float = 0.1) -> None:
        orig_spin(timeout_s)
        cur = backend.poses["rover_beta"]
        backend.poses["rover_beta"] = Pose(cur.x + 0.05, cur.y, cur.z, cur.yaw)

    backend.spin_once = moving_spin  # type: ignore[method-assign]
    r_move = expect.moving("rover_beta", duration_s=0.2, min_dist_m=0.05)
    assert r_move.passed is True
    assert ledger.to_dict()["summary"]["total"] == 5
