"""Tier 2 black-box control tests — zero direct robot controller imports."""

from __future__ import annotations

from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import covers


@covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim) -> None:
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        marionette_sim.wait_until(
            lambda: (
                (p := marionette_sim._backend.pose("rover_beta")) is not None
                and abs(p.x - 1.0) <= 0.03
            ),
            sim_timeout_s=10.0,
        )
        marionette_sim.assert_pose_within("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
        marionette_sim.assert_topic_hz("/odom", min_hz=10.0)
        marionette_sim.assert_latency_within("/odom", max_ms=50.0)


@covers("control", "hold_no_drift", tier=2)
def test_hold_no_drift(marionette_sim) -> None:
    with marionette_sim.isolation_scope({"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)}):
        marionette_sim.zero_cmd_vel()
        marionette_sim.wait_for_topic("/odom", timeout_s=5.0)
        marionette_sim.wait_sim(0.5)
        marionette_sim.assert_no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02)
        marionette_sim.assert_log_absent("FATAL")
