"""Tier 3 black-box multi-robot full-mission test — zero direct robot imports."""

from __future__ import annotations

from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


def _wait_entity_at_rest(marionette_sim, entity: str, *, target_x: float) -> None:
    first_p = marionette_sim._backend.pose(entity)
    prev_state = [first_p.x if first_p is not None else 0.0, marionette_sim.sim_time()]

    def _at_rest() -> bool:
        p = marionette_sim._backend.pose(entity)
        now_t = marionette_sim.sim_time()
        if p is None or now_t - prev_state[1] < 0.1:
            return False
        settled = abs(p.x - target_x) <= 0.03 and abs(p.x - prev_state[0]) <= 0.001
        prev_state[0] = p.x
        prev_state[1] = now_t
        return settled

    marionette_sim.wait_until(
        _at_rest,
        sim_timeout_s=5.0,
        description=f"{entity} stationary at dock target",
    )


@marionette_covers("mission", "full_docking_mission", tier=3)
def test_full_docking_mission(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    beacons_topic = marionette_topics["beacons"]
    with marionette_sim.isolation_scope(
        {
            "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
            "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
        }
    ):
        seq = (
            marionette_sim.sequence()
            .stage("readiness")
            .step("wait_odom", lambda: marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0))
            .step(
                "wait_beacons",
                lambda: marionette_sim.wait_for_topic(beacons_topic, timeout_s=5.0),
            )
            .step(
                "settle_rates",
                lambda: marionette_sim.wait_until(
                    lambda: marionette_sim._backend.topic_hz.get(beacons_topic, 0.0) >= 10.0,
                    sim_timeout_s=5.0,
                    description=f"{beacons_topic} rate >= 10 Hz",
                ),
            )
            .step(
                "check_beacons",
                lambda: (
                    marionette_sim.assert_topic_hz(beacons_topic, min_hz=10.0),
                    marionette_sim.assert_latency_within(beacons_topic, max_ms=100.0),
                    marionette_sim.note_event("mission_start"),
                ),
            )
            .step(
                "wait_reset_pose",
                lambda: marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x) <= 0.15
                    ),
                    sim_timeout_s=5.0,
                    description="rover_beta reset near (0,0)",
                ),
            )
            .stage("approach")
            .step(
                "drive_to_dock",
                lambda: marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x - 1.0) <= 0.03
                    ),
                    sim_timeout_s=15.0,
                    description="rover_beta reaching dock zone",
                ),
            )
            .step(
                "settle_at_rest",
                lambda: _wait_entity_at_rest(marionette_sim, "rover_beta", target_x=1.0),
            )
            .step(
                "verify_arrival",
                lambda: (
                    marionette_sim.assert_pose_within(
                        "rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03
                    ),
                    marionette_sim.assert_topic_hz(odom_topic, min_hz=10.0),
                    marionette_sim.assert_latency_within(odom_topic, max_ms=50.0),
                    (
                        marionette_sim.assert_separation(
                            "rover_alpha", "rover_beta", min_dist_m=0.5
                        )
                        if marionette_sim._backend.pose("rover_alpha") is not None
                        else None
                    ),
                ),
            )
            .stage("hold")
            .step(
                "station_hold",
                lambda: (
                    marionette_sim.zero_cmd_vel(),
                    marionette_sim.assert_no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02),
                    marionette_sim.note_event("mission_complete"),
                ),
            )
        )
        stages = marionette_sim.run_sequence(seq)

        assert stages["approach"] > 0.0
        assert stages["hold"] >= 0.99
        marionette_sim.expect.metric_in_range(
            "approach_sim_s", stages["approach"], 0.01, 20.0, unit="s"
        )
        marionette_sim.expect.log_absent("FATAL")

        forensics = marionette_sim.capture_forensics(["rover_alpha", "rover_beta"])
        marionette_sim.expect.that(
            "rover_beta_pose_present",
            forensics["poses"]["rover_beta"] is not None,
            expected="non-null rover_beta pose",
            actual=str(forensics["poses"]["rover_beta"]),
            entity="rover_beta",
        )
        assert float(forensics["sim_time"]) > 0.0

        rtf_fn = getattr(marionette_sim._backend, "rtf_sample", None)
        if callable(rtf_fn):
            rtf = rtf_fn()
            if rtf is not None:
                marionette_sim.expect.rtf_above(0.1)
