"""Tier 2 black-box control tests — zero direct robot controller imports."""

from __future__ import annotations

from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import covers


@covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
        marionette_sim.wait_until(
            lambda: (
                (p := marionette_sim._backend.pose("rover_beta")) is not None
                and abs(p.x - 1.0) <= 0.03
            ),
            sim_timeout_s=10.0,
            description="rover_beta reaching dock zone",
        )
        marionette_sim.assert_pose_within("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
        marionette_sim.wait_until(
            lambda: marionette_sim._backend.topic_hz.get(odom_topic, 0.0) >= 10.0,
            sim_timeout_s=5.0,
            description=f"{odom_topic} rate >= 10 Hz",
        )
        marionette_sim.assert_topic_hz(odom_topic, min_hz=10.0)
        marionette_sim.assert_latency_within(odom_topic, max_ms=50.0)


@covers("control", "hold_no_drift", tier=2)
def test_hold_no_drift(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    with marionette_sim.isolation_scope({"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)}):
        marionette_sim.zero_cmd_vel()
        marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
        marionette_sim.wait_until(
            lambda: (
                (p := marionette_sim._backend.pose("rover_beta")) is not None
                and abs(p.x - 1.0) <= 0.03
            ),
            sim_timeout_s=5.0,
            description="rover_beta settled at dock target",
        )
        marionette_sim.wait_sim(0.5)
        marionette_sim.assert_no_drift("rover_beta", duration_s=1.0, max_drift_m=0.01)
        marionette_sim.assert_log_absent("FATAL")
