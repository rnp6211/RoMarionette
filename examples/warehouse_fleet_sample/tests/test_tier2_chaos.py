"""Tier 2 black-box chaos tests — zero direct robot node/controller imports."""

from __future__ import annotations

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import covers


@pytest.mark.chaos
@covers("control", "floor_slip_recovery", tier=2)
def test_chaos_floor_slip_skid_and_wrench_recovery(
    marionette_sim,
    marionette_expect,
    marionette_topics,
) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
        marionette_sim.wait_until(
            lambda: (
                (p := marionette_sim._backend.pose("rover_beta")) is not None and abs(p.x) <= 0.15
            ),
            sim_timeout_s=5.0,
            description="rover_beta reset near (0,0)",
        )
        with marionette_sim.chaos("floor_slip") as session:
            with marionette_sim.step("inject floor slip and wrench"):
                marionette_sim.wait_until(
                    lambda: (
                        session.stats.counts.get("environment_skids_applied", 0) >= 1
                        and session.stats.counts.get("environment_wrenches_applied", 0) >= 1
                    ),
                    sim_timeout_s=4.0,
                    description="floor_slip skid and wrench fired",
                )
                marionette_expect.chaos_applied(session, min_events=2)
            with marionette_sim.step("recover to dock zone"):
                marionette_sim.wait_sim(0.5)
                marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x - 1.0) <= 0.03
                    ),
                    sim_timeout_s=12.0,
                    description="rover_beta recovered to dock zone after skid/wrench",
                    fail_log="FATAL",
                )
                marionette_expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.04)
                marionette_expect.log_absent("FATAL")


@pytest.mark.chaos
@covers("control", "popup_obstacle_resilience", tier=2)
def test_chaos_popup_obstacle_spawn_and_remove(
    marionette_sim,
    marionette_expect,
    marionette_topics,
) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with (
        marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}),
        marionette_sim.chaos("popup_obstacle") as session,
    ):
        with marionette_sim.step("spawn popup obstacle"):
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
                lambda: any(s.name == "chaos_popup_box" for s in session.active_map_shapes()),
                sim_timeout_s=2.0,
                description="chaos_popup_box spawned",
            )
            marionette_expect.that(
                "popup_obstacle_present",
                any(s.name == "chaos_popup_box" for s in session.active_map_shapes()),
                expected="chaos_popup_box in active_map_shapes",
                actual=str([s.name for s in session.active_map_shapes()]),
            )
        with marionette_sim.step("remove popup obstacle and dock"):
            marionette_sim.wait_until(
                lambda: not any(s.name == "chaos_popup_box" for s in session.active_map_shapes()),
                sim_timeout_s=3.0,
                description="chaos_popup_box removed",
            )
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=12.0,
                description="rover_beta reaching dock zone after popup cleared",
                fail_log="FATAL",
            )
            marionette_expect.chaos_applied(session, min_events=2)
            marionette_expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.04)
            marionette_expect.log_absent("FATAL")


@pytest.mark.chaos
@covers("mission", "vision_occluder_resilience", tier=2)
def test_chaos_3d_occluder_spawn_and_remove(
    marionette_sim,
    marionette_expect,
    marionette_topics,
) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope(
        {
            "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
            "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
        }
    ):
        with marionette_sim.chaos("vision_occlusion") as session:
            with marionette_sim.step("spawn 3d occluder"):
                marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
                marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x) <= 0.15
                    ),
                    sim_timeout_s=5.0,
                    description="rover_beta reset near (0,0)",
                )
                spawned = session.spawn_obstacle(
                    "beacon_occluder",
                    Pose(1.0, 0.65, 0.45, 0.0),
                    (0.15, 0.6, 0.9),
                    static=True,
                )
                assert spawned is True
                marionette_expect.that(
                    "occluder_spawned",
                    any(s.name == "beacon_occluder" for s in session.active_map_shapes()),
                    expected="beacon_occluder in active_map_shapes",
                    actual=str([s.name for s in session.active_map_shapes()]),
                )
            with marionette_sim.step("dock under 3d occlusion"):
                marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x - 1.0) <= 0.03
                    ),
                    sim_timeout_s=12.0,
                    description="rover_beta reaching dock zone with occluder present",
                    fail_log="FATAL",
                )
                marionette_expect.chaos_applied(session, min_events=1)
                marionette_expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.04)
                marionette_expect.log_absent("FATAL")

        assert session.stats.counts.get("environment_obstacles_removed", 0) >= 1
        assert session.active_map_shapes() == []


@pytest.mark.chaos
@covers("mission", "r1_manual_r2_auto_chaos_coexistence", tier=2)
def test_chaos_r1_manual_teleop_and_r2_auto_dock_coexistence(
    marionette_sim,
    marionette_expect,
    marionette_topics,
) -> None:
    odom_topic = marionette_topics["odom"]
    alpha_cmd_topic = marionette_topics["rover_alpha_cmd_vel"]
    marionette_sim.set_total_steps(3)
    with marionette_sim.isolation_scope(
        {
            "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
            "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
        }
    ):
        marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
        marionette_sim.wait_until(
            lambda: (
                (pb := marionette_sim._backend.pose("rover_beta")) is not None
                and abs(pb.x) <= 0.15
                and (pa := marionette_sim._backend.pose("rover_alpha")) is not None
                and abs(pa.x) <= 0.15
                and abs(pa.y - 1.0) <= 0.15
            ),
            sim_timeout_s=5.0,
            description="both rovers reset to starting lanes",
        )
        with marionette_sim.chaos("floor_slip") as session:
            with marionette_sim.step("teleop R1 rover_alpha along upper lane"):
                marionette_sim.publish_cmd_vel(0.25, 0.0, 0.0, topic=alpha_cmd_topic)
                marionette_sim.wait_until(
                    lambda: (
                        (pa := marionette_sim._backend.pose("rover_alpha")) is not None
                        and pa.x >= 0.4
                    ),
                    sim_timeout_s=6.0,
                    description="R1 rover_alpha advanced manually under chaos",
                )
                marionette_sim.zero_cmd_vel(topic=alpha_cmd_topic)
                pa_end = marionette_sim._backend.pose("rover_alpha")
                marionette_expect.that(
                    "r1_manual_moved",
                    pa_end is not None and pa_end.x >= 0.35,
                    expected="rover_alpha.x >= 0.35",
                    actual=f"{pa_end.x:.2f}" if pa_end is not None else "None",
                )
            with marionette_sim.step("verify separation while chaos active"):
                marionette_sim.wait_sim(0.5)
                marionette_sim.wait_until(
                    lambda: (
                        session.stats.counts.get("environment_skids_applied", 0) >= 1
                        and session.stats.counts.get("environment_wrenches_applied", 0) >= 1
                    ),
                    sim_timeout_s=4.0,
                    description="floor_slip skid and wrench fired during coexistence",
                )
                marionette_sim.assert_separation("rover_alpha", "rover_beta", min_dist_m=0.5)
                marionette_expect.chaos_applied(session, min_events=2)
            with marionette_sim.step("R2 rover_beta completes auto dock"):
                marionette_sim.wait_sim(0.5)
                marionette_sim.wait_until(
                    lambda: (
                        (pb := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(pb.x - 1.0) <= 0.03
                    ),
                    sim_timeout_s=12.0,
                    description="R2 rover_beta docked autonomously during R1 coexistence",
                    fail_log="FATAL",
                )
                marionette_sim.assert_separation("rover_alpha", "rover_beta", min_dist_m=0.5)
                marionette_expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.04)
                marionette_expect.log_absent("FATAL")
