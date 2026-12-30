"""Tier 2 black-box control tests — zero direct robot controller imports."""

from __future__ import annotations

from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("approach dock zone"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x) <= 0.15
                ),
                sim_timeout_s=5.0,
                description="rover_beta reset near (0,0)",
            )
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=10.0,
                description="rover_beta reaching dock zone",
                fail_log="FATAL",
            )
            marionette_sim.expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
        with marionette_sim.step("verify odom rate and latency"):
            marionette_sim.wait_sim(0.05)
            marionette_sim.wait_until(
                lambda: marionette_sim._backend.topic_hz.get(odom_topic, 0.0) >= 10.0,
                sim_timeout_s=5.0,
                description=f"{odom_topic} rate >= 10 Hz",
            )
            marionette_sim.wait_until(
                lambda: (
                    (age := marionette_sim._backend.topic_age_s(odom_topic)) is not None
                    and age <= 0.05
                ),
                sim_timeout_s=2.0,
                description=f"fresh {odom_topic} sample (<= 50ms)",
            )
            marionette_sim.expect.topic_hz(odom_topic, min_hz=10.0)
            marionette_sim.expect.latency_within(odom_topic, max_ms=50.0)


@marionette_covers("control", "hold_no_drift", tier=2)
def test_hold_no_drift(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope({"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("settle at dock"):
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
            marionette_sim.wait_sim(2.0)
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=10.0,
                description="rover_beta re-settled at dock target after perturbation",
            )
            first_p = marionette_sim._backend.pose("rover_beta")
            prev_state = [first_p.x if first_p is not None else 0.0, marionette_sim.sim_time()]

            def _at_rest() -> bool:
                p = marionette_sim._backend.pose("rover_beta")
                now_t = marionette_sim.sim_time()
                if p is None or now_t - prev_state[1] < 0.1:
                    return False
                settled = abs(p.x - 1.0) <= 0.03 and abs(p.x - prev_state[0]) <= 0.001
                prev_state[0] = p.x
                prev_state[1] = now_t
                return settled

            marionette_sim.wait_until(
                _at_rest,
                sim_timeout_s=5.0,
                description="rover_beta stationary at dock target",
            )
        with marionette_sim.step("hold without drift"):
            marionette_sim.expect.no_drift("rover_beta", duration_s=1.0, max_drift_m=0.01)
            marionette_sim.expect.log_absent("FATAL")
