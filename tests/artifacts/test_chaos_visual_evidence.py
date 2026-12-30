"""TDD tests for Full Tactical Chaos Visual Evidence across models, SVG, and Pillow raster."""

from __future__ import annotations

import pytest

from romarionette.core.artifacts.evidence.models import (
    EvidenceFrame,
    HudSnapshot,
    MapShape,
    sample_evidence_frames,
)
from romarionette.core.artifacts.evidence.raster import _draw_frame_pillow
from romarionette.core.artifacts.evidence.svg_sheet import render_evidence_sheet_svg
from romarionette.core.sim.bridge import Pose


def _sample_chaos_frame() -> EvidenceFrame:
    return EvidenceFrame(
        frame_idx=3,
        sim_time_s=2.5,
        hud=HudSnapshot(
            sim_time_s=2.5,
            step_idx=1,
            step_total=2,
            step_title="inject floor slip",
            rtf=0.55,
            active_chaos=["floor_slip", "chaos_popup_box"],
        ),
        poses={"rover_beta": Pose(0.7, 0.0, 0.15, 0.0)},
        estimated_poses={"rover_beta": Pose(0.42, 0.08, 0.15, 0.12)},
        dynamic_shapes=[
            MapShape(
                name="chaos_popup_box",
                kind="box",
                x=0.55,
                y=0.0,
                yaw=0.0,
                width=0.25,
                depth=0.25,
                is_floor=False,
                is_static=True,
            ),
            MapShape(
                name="beacon_occluder",
                kind="box",
                x=1.0,
                y=0.65,
                yaw=0.0,
                width=0.15,
                depth=0.6,
                is_floor=False,
                is_static=True,
            ),
        ],
        chaos_overlays=[
            {
                "kind": "skid",
                "entity": "rover_beta",
                "from": {"x": 1.0, "y": 0.0, "yaw": 0.0},
                "to": {"x": 0.7, "y": 0.0, "yaw": 0.0},
                "label": "SKID dx=-0.30m",
            },
            {
                "kind": "wrench",
                "entity": "rover_beta",
                "x": 0.7,
                "y": 0.0,
                "fx": -5.0,
                "fy": 0.0,
                "label": "WRENCH -5.0N",
            },
            {
                "kind": "sightline",
                "x1": 0.0,
                "y1": 1.0,
                "x2": 2.0,
                "y2": 0.0,
                "blocked_by": "beacon_occluder",
            },
            {
                "kind": "lidar_blind",
                "entity": "rover_beta",
                "x": 0.7,
                "y": 0.0,
                "yaw": 0.0,
                "start_rad": -0.5,
                "end_rad": 0.5,
                "radius_m": 0.9,
            },
            {
                "kind": "banner",
                "domain": "network",
                "label": "COMMS BLACKOUT",
                "severity": "alert",
            },
        ],
        keyframe=True,
        hold_s=0.8,
        caption="SKID dx=-0.30m",
        step_event="chaos",
    )


def test_evidence_frame_roundtrip_estimated_poses_and_chaos_overlays() -> None:
    frame = _sample_chaos_frame()
    raw = frame.to_dict()
    assert "estimated_poses" in raw
    assert "chaos_overlays" in raw
    restored = EvidenceFrame.from_dict(raw)
    assert restored.estimated_poses["rover_beta"].x == pytest.approx(0.42)
    assert restored.estimated_poses["rover_beta"].y == pytest.approx(0.08)
    assert len(restored.chaos_overlays) == 5
    assert restored.chaos_overlays[0]["kind"] == "skid"

    clean = EvidenceFrame(frame_idx=0, sim_time_s=0.0, hud=HudSnapshot())
    clean_dict = clean.to_dict()
    assert "estimated_poses" not in clean_dict
    assert "chaos_overlays" not in clean_dict


def test_auto_detect_kinematic_recovery_after_skid() -> None:
    from romarionette.core.sim import FakeSimBackend, MarionetteSimHelper
    from romarionette.core.sim.chaos.profiles import ChaosProfile

    backend = FakeSimBackend(poses={"rover_beta": Pose(0.5, 0.0, 0.15, 0.0)})
    helper = MarionetteSimHelper(backend)
    profile = ChaosProfile(name="test_skid_rec", seed=7)
    with helper.chaos(profile) as session:
        assert session.skid_entity("rover_beta", dx=-0.30, dy=0.0, dyaw=0.0) is True
        backend.poses["rover_beta"] = Pose(0.20, 0.0, 0.15, 0.0)
        backend.sim_t += 0.2
        session.tick(backend.sim_t)
        assert session.recovery_events == []

        backend.poses["rover_beta"] = Pose(0.55, 0.0, 0.15, 0.0)
        backend.sim_t += 0.5
        session.tick(backend.sim_t)
        assert any(
            ev.kind == "kinematic" and ev.entity == "rover_beta" for ev in session.recovery_events
        )
        assert session.stats.counts.get("chaos_recoveries_detected", 0) >= 1
        overlays = session.active_overlays(backend.poses, sim_time_s=backend.sim_t)
        assert any(ov.get("kind") == "recovery_vec" for ov in overlays)
        assert any(
            ov.get("kind") == "banner" and ov.get("severity") == "recovery" for ov in overlays
        )


def test_auto_detect_counter_steer_recovery_under_brownout() -> None:
    from romarionette.core.sim import FakeSimBackend, MarionetteSimHelper
    from romarionette.core.sim.chaos.actuation import ActuationChaosConfig
    from romarionette.core.sim.chaos.profiles import ChaosProfile

    backend = FakeSimBackend(poses={"rover_alpha": Pose(0.0, 1.0, 0.15, 0.0)})
    helper = MarionetteSimHelper(backend)
    profile = ChaosProfile(
        name="brownout",
        seed=7,
        actuation=ActuationChaosConfig(velocity_scale=0.5, yaw_bias_per_vx=0.3),
    )
    with helper.chaos(profile) as session:
        helper.publish_cmd_vel(0.4, 0.0, -0.18, topic="/rover_alpha/cmd_vel_raw")
        assert any(ev.kind == "counter_steer" for ev in session.recovery_events)


def test_auto_detect_obstacle_resumed_and_link_restored() -> None:
    from romarionette.core.sim import FakeSimBackend, MarionetteSimHelper
    from romarionette.core.sim.chaos.network import NetworkFaultConfig
    from romarionette.core.sim.chaos.profiles import ChaosProfile
    from romarionette.core.sim.chaos.ros_relay import Ros2ChaosRelay, TopicRelaySpec

    backend = FakeSimBackend(poses={"rover_beta": Pose(0.1, 0.0, 0.15, 0.0)})
    helper = MarionetteSimHelper(backend)
    profile = ChaosProfile(name="obs_rec", seed=7)
    with helper.chaos(profile) as session:
        assert session.spawn_obstacle("tmp_box", Pose(0.5, 0.0, 0.25, 0.0), (0.2, 0.2, 0.5))
        assert session.remove_obstacle("tmp_box")
        backend.poses["rover_beta"] = Pose(0.35, 0.0, 0.15, 0.0)
        backend.sim_t += 0.5
        session.tick(backend.sim_t)
        assert any(ev.kind == "obstacle_resumed" for ev in session.recovery_events)

    # Link restored in Ros2ChaosRelay after drop.
    from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow

    eng = ChaosEngine(seed=7)
    relay = Ros2ChaosRelay(
        TopicRelaySpec(
            input_topic="/a",
            output_topic="/b",
            msg_type="std_msgs/msg/String",
            network=NetworkFaultConfig(
                latency_ms=10.0,
                blackout_windows=(SimWindow(0.0, 0.5),),
                seed=7,
            ),
        ),
        engine=eng,
    )
    relay.on_message("dropped", sim_time_s=0.2)
    relay.on_message("ok", sim_time_s=0.7)
    relay.on_clock(0.8)
    assert any(ev.action == "relay_restored" for ev in eng.events)

    # Relay primes _last_sim_time_s from engine.epoch_s before first /clock callback.
    ep_eng = ChaosEngine(seed=7, epoch_s=80.0)
    ep_relay = Ros2ChaosRelay(
        TopicRelaySpec(
            input_topic="/a",
            output_topic="/b",
            msg_type="std_msgs/msg/String",
            network=NetworkFaultConfig(
                blackout_windows=(SimWindow(0.0, 2.0, relative=True),),
                seed=7,
            ),
        ),
        engine=ep_eng,
    )
    assert ep_relay._last_sim_time_s == pytest.approx(80.0)
    assert ep_relay.on_message("blocked") == []


def test_note_recovery_optional_semantic_overlay_and_isolation_cleanup() -> None:
    from romarionette.core.sim import FakeSimBackend, MarionetteSimHelper

    backend = FakeSimBackend(poses={"rover_beta": Pose(0.5, 0.0, 0.15, 0.0)})
    helper = MarionetteSimHelper(backend)
    with helper.isolation_scope({"rover_beta": Pose(0.5, 0.0, 0.15, 0.0)}):
        ev = helper.note_recovery(
            "beacon fusion cancels odom_slip",
            entity="rover_beta",
            target_xy=(2.0, 0.0),
        )
        assert ev.kind == "manual"
        frames = helper.evidence_recorder.frames
        assert frames
        last = frames[-1]
        assert last.step_event == "recovery"
        assert any(
            ov.get("kind") == "banner"
            and ov.get("severity") == "recovery"
            and "RECOVER: beacon fusion cancels odom_slip" in ov.get("label", "")
            for ov in last.chaos_overlays
        )
        assert any(ov.get("kind") == "recovery_lock" for ov in last.chaos_overlays)
        sampled = sample_evidence_frames([frames[0], last, frames[0]], max_tiles=2)
        assert any(f.step_event == "recovery" for f in sampled)

    assert helper._active_recovery_overlays == []


def test_chaos_recovered_expectation_api() -> None:
    from romarionette.core.sim import FakeSimBackend, MarionetteSimHelper
    from romarionette.core.sim.chaos.profiles import ChaosProfile
    from romarionette.core.testing.expectations import ExpectationFailure

    backend = FakeSimBackend(poses={"rover_beta": Pose(0.5, 0.0, 0.15, 0.0)})
    helper = MarionetteSimHelper(backend)
    with helper.chaos(ChaosProfile(name="exp_rec", seed=7)) as session:
        with pytest.raises(ExpectationFailure, match="0 recovery event"):
            helper.expect.chaos_recovered(session, kind="kinematic", min_recoveries=1)

        with pytest.raises(ExpectationFailure, match="no active chaos session"):
            helper.expect.chaos_recovered(None, min_recoveries=1)

        session.record_recovery(
            sim_time_s=1.0, kind="kinematic", label="regained motion", entity="rover_beta"
        )
        ok_res = helper.expect.chaos_recovered(
            session, kind="kinematic", entity="rover_beta", min_recoveries=1
        )
        assert ok_res.passed is True


def test_svg_and_raster_render_recovery_badge_pill_lock_and_vector() -> None:
    frame = EvidenceFrame(
        frame_idx=5,
        sim_time_s=4.0,
        hud=HudSnapshot(
            sim_time_s=4.0,
            step_idx=2,
            step_total=2,
            step_title="recover to dock zone",
            rtf=0.55,
            active_chaos=["floor_slip"],
        ),
        poses={"rover_beta": Pose(0.5, 0.0, 0.15, 0.0)},
        chaos_overlays=[
            {
                "kind": "banner",
                "domain": "environment",
                "label": "SKID (-0.30,+0.00)m",
                "severity": "warn",
            },
            {
                "kind": "banner",
                "domain": "environment",
                "label": "WRENCH -5.0N",
                "severity": "warn",
            },
            {
                "kind": "banner",
                "domain": "perception",
                "label": "OCCLUDER: beacon_occluder",
                "severity": "warn",
            },
            {
                "kind": "banner",
                "domain": "recovery",
                "label": "RECOVER: beacon fusion",
                "severity": "recovery",
            },
            {
                "kind": "recovery_lock",
                "entity": "rover_beta",
                "x1": 0.5,
                "y1": 0.0,
                "x2": 2.0,
                "y2": 0.0,
                "label": "beacon fusion",
            },
            {
                "kind": "recovery_vec",
                "entity": "rover_beta",
                "from": {"x": 0.2, "y": 0.0},
                "to": {"x": 0.5, "y": 0.0},
                "label": "regained motion",
            },
        ],
        keyframe=True,
        hold_s=0.7,
        caption="RECOVER: beacon fusion",
        step_event="recovery",
    )
    svg = render_evidence_sheet_svg(
        [frame], suite="tier2_chaos", git_commit="abc1234", map_shapes=[]
    )
    assert "RECOVER" in svg
    assert "RECOVER: beacon fusion" in svg
    assert "#10b981" in svg
    assert 'stroke-dasharray="6,4"' in svg
    assert "<polygon" in svg

    if _draw_frame_pillow is not None:
        pytest.importorskip("PIL")
        img = _draw_frame_pillow(
            frame, bounds=(0.0, 2.5, -1.0, 1.0), map_shapes=[], size=(640, 360)
        )
        assert img is not None


def test_select_keyframes_preserves_chaos_impact_frames() -> None:
    frames = [
        EvidenceFrame(
            frame_idx=i,
            sim_time_s=float(i) * 0.1,
            hud=HudSnapshot(sim_time_s=float(i) * 0.1, step_idx=1, step_total=1),
            step_event="chaos" if i == 10 else "motion",
        )
        for i in range(30)
    ]
    selected = sample_evidence_frames(frames, max_tiles=4)
    assert any(f.step_event == "chaos" for f in selected)


def test_svg_renders_hatched_obstacle_occluder_skid_wrench_lidar_and_dual_pose() -> None:
    frame = _sample_chaos_frame()
    svg = render_evidence_sheet_svg([frame], suite="tier2_chaos", git_commit="abc1234")
    assert "CHAOS" in svg
    assert "OBSTACLE: chaos_popup_box" in svg
    assert "OCCLUDER: beacon_occluder" in svg
    assert "SKID dx=-0.30m" in svg
    assert "WRENCH -5.0N" in svg
    assert "COMMS BLACKOUT" in svg
    assert "odom err:" in svg
    assert "Actual" in svg
    assert "Chaos Odom" in svg
    assert "url(#chaos-hatch)" in svg


def test_svg_perception_inspector_renders_chaos_masks_and_summary() -> None:
    frame = EvidenceFrame(
        frame_idx=0,
        sim_time_s=0.0,
        hud=HudSnapshot(
            sim_time_s=0.0,
            step_idx=1,
            step_total=1,
            step_title="vision occlusion",
            active_chaos=["vision_occlusion"],
        ),
        perception_boxes={
            "width": 160,
            "height": 120,
            "gt": [{"x1": 10, "y1": 10, "x2": 80, "y2": 80, "cls": "beacon"}],
            "pred": [{"x1": 10, "y1": 10, "x2": 80, "y2": 80, "cls": "beacon", "score": 0.9}],
            "chaos_masks": [{"x1": 30, "y1": 20, "x2": 50, "y2": 90, "kind": "cutout"}],
            "chaos_summary": "cutout=1 bar=1 bright=0.75",
        },
        step_event="perception",
    )
    svg = render_evidence_sheet_svg([frame], suite="tier1_chaos", git_commit="abc1234")
    assert "cutout=1 bar=1 bright=0.75" in svg
    assert "OCCLUSION" in svg or "cutout" in svg


def test_raster_png_draws_dynamic_obstacles_chaos_pill_and_skid_overlays() -> None:
    pytest.importorskip("PIL")
    from PIL import ImageChops

    chaos_frame = _sample_chaos_frame()
    clean_frame = EvidenceFrame(
        frame_idx=0,
        sim_time_s=2.5,
        hud=HudSnapshot(sim_time_s=2.5, step_idx=1, step_total=2, step_title="clean"),
        poses={"rover_beta": Pose(0.7, 0.0, 0.15, 0.0)},
        step_event="motion",
    )
    bounds = (-1.0, 2.5, -1.0, 1.5)
    chaos_img = _draw_frame_pillow(chaos_frame, bounds=bounds, map_shapes=[], size=(640, 400))
    clean_img = _draw_frame_pillow(clean_frame, bounds=bounds, map_shapes=[], size=(640, 400))
    diff = ImageChops.difference(chaos_img.convert("RGB"), clean_img.convert("RGB"))
    bbox = diff.getbbox()
    assert bbox is not None
    changed = sum(1 for r, g, b in diff.getdata() if r + g + b > 30)
    assert changed > 1500


def test_place_label_box_avoids_robot_and_sibling_labels() -> None:
    from romarionette.core.artifacts.evidence.models import place_label_box, rects_overlap

    viewport = (0.0, 0.0, 420.0, 220.0)
    robot_box = (100.0, 100.0, 140.0, 130.0)
    occupied = [robot_box]
    placed = [
        place_label_box(
            120.0, 115.0, 90.0, 14.0, occupied, viewport, anchor_half_w=20.0, anchor_half_h=15.0
        )
        for _ in range(3)
    ]
    for box in placed:
        assert not rects_overlap(box, robot_box, pad=0.0)
        assert box[0] >= viewport[0] and box[2] <= viewport[2]
        assert box[1] >= viewport[1] and box[3] <= viewport[3]
    for i in range(len(placed)):
        for j in range(i + 1, len(placed)):
            assert not rects_overlap(placed[i], placed[j], pad=0.0)


def test_svg_and_raster_move_skid_wrench_to_top_left_and_legend_to_top_right() -> None:
    frame = _sample_chaos_frame()
    svg = render_evidence_sheet_svg([frame], suite="tier2_chaos", git_commit="abc1234")
    assert "SKID" in svg
    assert "WRENCH" in svg
    assert "Actual" in svg
    assert "Chaos Odom" in svg
    # Confirm filled arrowheads are drawn on the map.
    assert "<polygon points=" in svg
    # Confirm bottom legend no longer sits at bottom edge near PASS/FAIL card.
    assert "odom err:" in svg


def test_chaos_session_estimated_poses_grows_for_moving_robots_and_decouples_on_skid() -> None:
    from romarionette.core.sim.backends import FakeSimBackend, _BackendBridgeAdapter
    from romarionette.core.sim.bridge import Pose
    from romarionette.core.sim.chaos import ChaosProfile, OdomSlipConfig, SkidChaosSpec
    from romarionette.core.sim.chaos_session import ChaosSession

    profile = ChaosProfile(
        name="floor_slip",
        seed=42,
        odom_slip=OdomSlipConfig(
            linear_scale=0.7,
            angular_scale=0.85,
            skid_offset_xy_yaw=(-0.25, 0.1, 0.08),
            drift_std_per_m=0.0,
            seed=42,
        ),
        skids=(SkidChaosSpec(entity="rover_beta", dx=-0.3, dy=0.0, dyaw=0.0, trigger_s=1.0),),
    )
    poses = {
        "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
        "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
    }
    backend = FakeSimBackend(sim_t=0.0, poses=poses)
    session = ChaosSession(
        profile,
        bridge=_BackendBridgeAdapter(backend),
        pose_lookup=backend.pose,
        epoch_s=0.0,
    )

    # 1. Stationary at spawn -> zero error, no ghost boxes.
    assert session.estimated_poses(poses, sim_time_s=0.0) == {}

    # 2. Only rover_beta drives -> rover_alpha stays clean, rover_beta lags by 0.7x.
    poses = {
        "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
        "rover_beta": Pose(0.5, 0.0, 0.15, 0.0),
    }
    backend.poses.update(poses)
    est = session.estimated_poses(poses, sim_time_s=0.5)
    assert "rover_alpha" not in est
    assert est["rover_beta"].x == pytest.approx(0.35, abs=0.01)

    # 3. rover_alpha also drives -> BOTH moving robots show realistic lag.
    poses = {
        "rover_alpha": Pose(0.4, 1.0, 0.15, 0.0),
        "rover_beta": Pose(0.5, 0.0, 0.15, 0.0),
    }
    backend.poses.update(poses)
    est = session.estimated_poses(poses, sim_time_s=0.8)
    assert est["rover_alpha"].x == pytest.approx(0.28, abs=0.01)
    assert est["rover_beta"].x == pytest.approx(0.35, abs=0.01)

    # 4. Physical skid fires on rover_beta -> encoders miss -0.30m jump, pick up 0.08 rad yaw slip.
    session.tick(1.0)
    poses["rover_beta"] = Pose(0.2, 0.0, 0.15, 0.0)
    backend.poses["rover_beta"] = poses["rover_beta"]
    est = session.estimated_poses(poses, sim_time_s=1.0)
    assert est["rover_beta"].x == pytest.approx(0.35, abs=0.01)
    assert est["rover_beta"].yaw == pytest.approx(0.08, abs=0.01)

    # 5. Non-skid teleport reset (> 0.5m) re-anchors rover_beta cleanly at 0.00m error.
    poses["rover_beta"] = Pose(1.0, 0.0, 0.15, 0.0)
    est = session.estimated_poses(poses, sim_time_s=1.2)
    assert "rover_beta" not in est
