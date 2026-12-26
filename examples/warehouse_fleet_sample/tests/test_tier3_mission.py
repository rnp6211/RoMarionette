"""Tier 3 black-box multi-robot full-mission test — zero direct robot imports."""

from __future__ import annotations

from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import covers


@covers("mission", "full_docking_mission", tier=3)
def test_full_docking_mission(marionette_sim) -> None:
    with marionette_sim.isolation_scope(
        {
            "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
            "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
        }
    ):
        seq = (
            marionette_sim.sequence()
            .stage("readiness")
            .step("wait_odom", lambda: marionette_sim.wait_for_topic("/odom", timeout_s=5.0))
            .step(
                "wait_beacons",
                lambda: marionette_sim.wait_for_topic("/vision/beacons", timeout_s=5.0),
            )
            .step("settle_rates", lambda: marionette_sim.wait_sim(0.5))
            .step(
                "check_beacons",
                lambda: (
                    marionette_sim.assert_topic_hz("/vision/beacons", min_hz=10.0),
                    marionette_sim.assert_latency_within("/vision/beacons", max_ms=100.0),
                    marionette_sim.note_event("mission_start"),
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
                "verify_arrival",
                lambda: (
                    marionette_sim.assert_pose_within(
                        "rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03
                    ),
                    marionette_sim.assert_topic_hz("/odom", min_hz=10.0),
                    marionette_sim.assert_latency_within("/odom", max_ms=50.0),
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
        stages = {
            row["stage"]: float(row["sim_time_s"]) for row in seq.run(marionette_sim.sim_time)
        }

        assert stages["approach"] > 0.0
        assert stages["hold"] >= 0.99
        marionette_sim.assert_log_absent("FATAL")

        forensics = marionette_sim.capture_forensics(["rover_alpha", "rover_beta"])
        assert float(forensics["sim_time"]) > 0.0
        assert forensics["poses"]["rover_beta"] is not None

        rtf_fn = getattr(marionette_sim._backend, "rtf_sample", None)
        if callable(rtf_fn):
            rtf = rtf_fn()
            if rtf is not None:
                assert rtf > 0.1
