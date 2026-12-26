"""Tier 2 sample control tests (warm sim helper, teleport checkpoints)."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.core.profiler import TelemetrySample, evaluate_budgets
from romarionette.core.schema import PerformanceBudgetsConfig
from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from approach_controller import compute_cmd_vel


@covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_assert) -> None:
    assert marionette_sim.teleport("rover_beta", Pose(x=0.0, y=0.0, z=0.0, yaw=0.0))
    vx, vy = compute_cmd_vel((0.0, 0.0), (1.0, 0.0))
    assert vx > 0.0 and vy == 0.0

    timings = (
        marionette_sim.sequence()
        .stage("approach")
        .step("advance", lambda: marionette_sim.wait_sim(0.1))
        .run(marionette_sim.sim_time)
    )
    assert timings[0]["sim_time_s"] > 0.0
    marionette_assert.assert_pose_error_within(
        {"x": 1.01, "y": 0.0, "yaw": 0.0},
        {"x": 1.0, "y": 0.0, "yaw": 0.005},
    )


@covers("control", "hold_no_drift", tier=2)
def test_hold_no_drift() -> None:
    vx, vy = compute_cmd_vel((1.0, 2.0), (1.0, 2.0))
    assert (vx, vy) == (0.0, 0.0)
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=0.0, wall_time=0.0, stage="IDLE", rtf=0.95)],
        PerformanceBudgetsConfig(min_rtf=0.4, max_idle_cpu_pct=10.0),
    )
    assert breaches == []
