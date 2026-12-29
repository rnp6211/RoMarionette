"""Unit tests for PostStepInvariantAuditor and MarionetteSimHelper step/wait extensions."""

from __future__ import annotations

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper
from romarionette.core.testing.expectations import ExpectationFailure
from romarionette.core.testing.invariants import PostStepInvariantAuditor
from romarionette.core.workspace.schema import TestingInvariantsConfig


def test_invariant_no_fatal_logs_respects_bringup_grace_and_budget() -> None:
    cfg = TestingInvariantsConfig(
        enabled=True,
        clock_advancing=False,
        no_fatal_ros_logs=True,
        bringup_grace_sim_s=3.0,
    )
    auditor = PostStepInvariantAuditor(cfg)
    backend = FakeSimBackend(sim_t=5.0)
    backend.logs = [  # type: ignore[attr-defined]
        "[t=1.20] [ERROR] [bridge]: waiting for gz",
        "[t=2.90] [FATAL] [bringup]: transient retry",
    ]
    results = auditor.audit_step(
        backend,
        step_idx=1,
        step_title="bringup",
        start_sim_s=0.0,
        end_sim_s=3.0,
        start_poses={},
        start_log_idx=0,
    )
    assert all(r.passed for r in results)

    # Post-grace error fails
    backend.logs.append("[t=4.50] [FATAL] [ctrl]: watchdog tripped")  # type: ignore[attr-defined]
    results_fail = auditor.audit_step(
        backend,
        step_idx=2,
        step_title="run",
        start_sim_s=3.0,
        end_sim_s=5.0,
        start_poses={},
        start_log_idx=2,
        allowed_ros_errors=0,
    )
    failed = [r for r in results_fail if not r.passed]
    assert len(failed) == 1
    assert failed[0].severity == "invariant"
    assert "no_fatal_ros_logs" in failed[0].name

    # Allowed budget absorbs expected chaos error
    results_allowed = auditor.audit_step(
        backend,
        step_idx=2,
        step_title="chaos",
        start_sim_s=3.0,
        end_sim_s=5.0,
        start_poses={},
        start_log_idx=2,
        allowed_ros_errors=1,
    )
    assert all(r.passed for r in results_allowed)


def test_invariant_pose_jump_and_min_rtf_and_clock_stall() -> None:
    cfg = TestingInvariantsConfig(
        enabled=True,
        clock_advancing=True,
        no_fatal_ros_logs=False,
        min_rtf=0.5,
        max_pose_jump_m=1.0,
    )
    auditor = PostStepInvariantAuditor(cfg)
    backend = FakeSimBackend(sim_t=5.0, poses={"rover": Pose(3.0, 0.0, 0.0, 0.0)})
    backend.rtf_sample = lambda: 0.25  # type: ignore[attr-defined]

    results = auditor.audit_step(
        backend,
        step_idx=1,
        step_title="drive",
        start_sim_s=5.0,
        end_sim_s=5.0,
        start_poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)},
        start_log_idx=0,
    )
    failed_names = {r.name for r in results if not r.passed}
    assert "invariant:clock_advancing" in failed_names
    assert "invariant:min_rtf" in failed_names
    assert "invariant:pose_jump(rover)" in failed_names


def test_helper_step_context_audits_invariants_and_records_step() -> None:
    backend = FakeSimBackend(sim_t=4.0, dt=0.1, poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)})
    backend.logs = []  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(
        backend,
        invariants_config=TestingInvariantsConfig(
            enabled=True,
            clock_advancing=True,
            no_fatal_ros_logs=True,
            bringup_grace_sim_s=3.0,
        ),
    )
    helper.set_total_steps(2)

    with helper.step("approach"):
        helper.wait_sim(0.3)
        backend.poses["rover"] = Pose(1.0, 0.0, 0.0, 0.0)
        helper.expect.pose("rover", Pose(1.0, 0.0, 0.0, 0.0), xy_tol=0.03)

    assert len(helper.expectation_ledger.steps) == 1
    assert helper.expectation_ledger.steps[0].passed is True

    # Injected post-bringup FATAL fails step at exit via invariant auditor
    with pytest.raises(ExpectationFailure) as exc_info, helper.step("faulty step"):
        helper.wait_sim(0.2)
        backend.logs.append("[t=4.40] [FATAL] [nav]: segfault")  # type: ignore[attr-defined]

    assert any(r.severity == "invariant" for r in exc_info.value.results)
    assert helper.expectation_ledger.steps[-1].passed is False


def test_wait_until_early_abort_fail_log_and_stuck() -> None:
    backend = FakeSimBackend(sim_t=4.0, dt=0.1, poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)})
    backend.logs = []  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend)

    # fail_log triggers immediately without burning 10.0s timeout
    orig_spin = backend.spin_once

    def log_fatal_spin(timeout_s: float = 0.1) -> None:
        orig_spin(timeout_s)
        if backend.sim_t >= 4.2:
            backend.logs.append("[t=4.20] [FATAL] [ctrl]: fatal error")  # type: ignore[attr-defined]

    backend.spin_once = log_fatal_spin  # type: ignore[method-assign]
    with pytest.raises(AssertionError, match="problem_logged"):
        helper.wait_until(
            lambda: False,
            sim_timeout_s=10.0,
            description="never happens",
            fail_log="FATAL",
        )
    assert backend.sim_t < 5.0

    # stuck_fn / stuck_s triggers early when value freezes
    backend.spin_once = orig_spin  # type: ignore[method-assign]
    backend.logs.clear()  # type: ignore[attr-defined]
    start_t = backend.sim_t
    with pytest.raises(AssertionError, match="stuck"):
        helper.wait_until(
            lambda: False,
            sim_timeout_s=10.0,
            description="moving rover",
            stuck_fn=lambda: backend.poses["rover"].x,
            stuck_s=0.5,
        )
    assert backend.sim_t - start_t < 1.5
