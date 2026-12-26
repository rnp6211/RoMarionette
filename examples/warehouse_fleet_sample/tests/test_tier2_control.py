"""Tier 2 sample control tests (closed-loop kinematics, warm sim helper)."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.core.profiler import TelemetrySample, evaluate_budgets
from romarionette.core.schema import PerformanceBudgetsConfig
from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from mission_controller import DockMissionController


@covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_assert) -> None:
    assert marionette_sim.teleport("rover_beta", Pose(x=0.0, y=0.0, z=0.0, yaw=0.0))
    ctrl = DockMissionController(target_xy=(1.0, 0.0), arrival_tol_m=0.03)
    ctrl.start()

    def _run_loop() -> None:
        for _ in range(80):
            ctrl.step(dt=0.1, beacon_visible=True)
            marionette_sim.wait_sim(0.1)
            if ctrl.stage == "DOCKED":
                break

    timings = (
        marionette_sim.sequence()
        .stage("approach_and_align")
        .step("closed_loop", _run_loop)
        .run(marionette_sim.sim_time)
    )
    assert ctrl.stage == "DOCKED"
    assert timings[0]["sim_time_s"] > 0.0
    marionette_assert.assert_pose_error_within(
        {"x": ctrl.pose[0], "y": ctrl.pose[1], "yaw": ctrl.pose[2]},
        {"x": 1.0, "y": 0.0, "yaw": 0.0},
        max_pos_m=0.03,
    )


@covers("control", "hold_no_drift", tier=2)
def test_hold_no_drift() -> None:
    ctrl = DockMissionController(target_xy=(1.0, 0.0))
    ctrl.estop()
    assert ctrl.stage == "SAFE_IDLE"
    assert ctrl.step(dt=0.1) == (0.0, 0.0)
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=0.0, wall_time=0.0, stage="IDLE", rtf=0.95)],
        PerformanceBudgetsConfig(min_rtf=0.4, max_idle_cpu_pct=10.0),
    )
    assert breaches == []
