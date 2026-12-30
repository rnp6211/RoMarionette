"""Tier 1 deterministic 6-domain chaos resilience tests for warehouse_fleet_sample."""

from __future__ import annotations

import math
import signal
import sys
from pathlib import Path

import pytest

from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.core.sim.chaos import (
    ActuationChaosConfig,
    AgentLinkChaosConfig,
    ChaosAgentTransport,
    ChaosEngine,
    CmdVelChaosMutator,
    ComputeStressConfig,
    ComputeStressController,
    DetectionChaosConfig,
    DetectionChaosMutator,
    ImageChaosConfig,
    ImageChaosMutator,
    ImuChaosConfig,
    ImuChaosMutator,
    LaserScanChaosConfig,
    LaserScanChaosMutator,
    NetworkFaultConfig,
    NetworkFaultEngine,
    OdomSlipConfig,
    OdomSlipMutator,
    OdomState,
    ProcessChaosController,
    ProcessFaultSpec,
    SimWindow,
    TimestampChaosConfig,
    TimestampChaosMutator,
)
from romarionette.core.testing.perception_eval import BoundingBox
from romarionette.pytest_plugin.markers import marionette_chaos, marionette_covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from beacon_vision.beacon_detector import BeaconDetector
from beacon_vision.beacon_tracker import BeaconTracker
from dock_control.approach_controller import compute_slip_recovery_cmd, estimate_slip_error
from fleet_common.box_merger import merge_occluded_boxes


def _make_synthetic_beacon_rgb(
    width: int = 64,
    height: int = 48,
    box: tuple[int, int, int, int] = (24, 16, 40, 32),
) -> bytes:
    """Create a synthetic RGB image with a bright red beacon rectangle on a dark background."""
    buf = bytearray([20, 20, 20] * (width * height))
    x1, y1, x2, y2 = box
    for y in range(y1, y2):
        for x in range(x1, x2):
            off = (y * width + x) * 3
            buf[off : off + 3] = b"\xff\x14\x14"
    return bytes(buf)


def _apply_center_vertical_bar(
    data: bytes,
    width: int,
    height: int,
    *,
    bar_x1: int = 30,
    bar_x2: int = 34,
) -> bytes:
    """Overlay a dark vertical occluder bar slicing the synthetic beacon in half."""
    buf = bytearray(data)
    for y in range(height):
        for x in range(bar_x1, bar_x2):
            off = (y * width + x) * 3
            buf[off : off + 3] = b"\x00\x00\x00"
    return bytes(buf)


@marionette_chaos
@marionette_covers("vision", "beacon_occlusion_resilience", tier=1)
def test_chaos_image_occlusion_detector() -> None:
    width, height = 64, 48
    clean = _make_synthetic_beacon_rgb(width, height, box=(24, 16, 40, 32))
    split_bar = _apply_center_vertical_bar(clean, width, height, bar_x1=30, bar_x2=34)

    detector = BeaconDetector(max_merge_gap=10.0, min_fragment_pixels=4)
    split_det = detector.detect(width, height, "rgb8", split_bar)
    assert split_det is not None
    assert split_det.fragment_count >= 2
    assert abs(split_det.cx - 31.5) <= 2.5
    assert abs(split_det.cy - 23.5) <= 2.5

    engine = ChaosEngine(seed=42)
    mutator = ImageChaosMutator(
        ImageChaosConfig(
            occluder_count=1,
            occluder_area_frac=0.04,
            occluder_fill="black",
            bar_count=1,
            bar_width_frac=0.05,
            bar_orientation="vertical",
            brightness_scale=0.7,
            salt_pepper_rate=0.01,
            seed=42,
        ),
        engine=engine,
    )
    corrupted = mutator.mutate(width, height, "rgb8", split_bar, sim_time_s=0.5)
    det = detector.detect(width, height, "rgb8", corrupted)
    assert det is not None
    assert abs(det.cx - 31.5) <= 6.0
    assert abs(det.cy - 23.5) <= 6.0
    assert det.confidence > 0.0
    assert engine.stats.events_fired >= 1
    assert engine.stats.counts.get("perception_image_mutated", 0) >= 1


@marionette_chaos
@marionette_covers("vision", "beacon_tracker_chaos_stability", tier=1)
def test_chaos_detection_split_tracker() -> None:
    engine = ChaosEngine(seed=7)
    split_mut = DetectionChaosMutator(
        DetectionChaosConfig(
            bbox_jitter_px=2.0,
            occlusion_split_rate=1.0,
            occlusion_gap_frac=0.2,
            false_negative_rate=0.0,
            image_size=(160, 120),
            seed=7,
        ),
        engine=engine,
        fault_id="det_split",
    )
    gt = [BoundingBox(40.0, 20.0, 100.0, 80.0, cls="beacon", score=0.95, track_id=1)]
    split_boxes = split_mut.mutate(gt, sim_time_s=0.1)
    assert len(split_boxes) == 2

    merged = merge_occluded_boxes(
        [(b.x1, b.y1, b.x2, b.y2) for b in split_boxes],
        max_gap=20.0,
    )
    assert len(merged) == 1
    mx1, my1, mx2, my2 = merged[0]
    assert abs(mx1 - 40.0) <= 3.0
    assert abs(mx2 - 100.0) <= 3.0
    assert abs(my1 - 20.0) <= 3.0
    assert abs(my2 - 80.0) <= 3.0

    drop_mut = DetectionChaosMutator(
        DetectionChaosConfig(dropout_windows=(SimWindow(0.2, 0.35),), seed=7),
        engine=engine,
        fault_id="det_dropout",
    )
    tracker = BeaconTracker(max_lost_frames=3, decay=0.85)
    positions: list[tuple[float, float, float] | None] = []
    for sim_t, raw_x in ((0.0, 1.0), (0.1, 1.1), (0.2, 1.2), (0.3, 1.3), (0.5, 1.5)):
        dets = drop_mut.mutate(gt, sim_time_s=sim_t)
        obs = (raw_x, 0.0, 0.5) if dets else None
        positions.append(tracker.update(obs, dt=0.1))

    assert positions[2] is not None and positions[2][0] > 1.1
    assert positions[3] is not None and positions[3][0] > positions[2][0]
    assert positions[4] == (1.5, 0.0, 0.5)
    assert tracker.confidence == 1.0
    assert engine.stats.counts.get("perception_det_split", 0) >= 1
    assert engine.stats.counts.get("perception_det_dropped", 0) >= 1


@marionette_chaos
@marionette_covers("control", "sensor_slip_recovery", tier=1)
def test_chaos_odom_imu_lidar_slip_recovery() -> None:
    engine = ChaosEngine(seed=11)
    odom_mut = OdomSlipMutator(
        OdomSlipConfig(
            linear_scale=0.6,
            angular_scale=0.8,
            skid_offset_xy_yaw=(-0.25, 0.18, 0.12),
            drift_std_per_m=0.01,
            seed=11,
        ),
        engine=engine,
    )
    true_pose = OdomState(x=0.8, y=0.0, yaw=0.0, vx=0.4, wz=0.1)
    slipped = odom_mut.mutate(true_pose, sim_time_s=0.5)

    beacon_world = (2.0, 0.0)
    expected_offset = (1.0, 0.0)
    beacon_rel_xy = (beacon_world[0] - true_pose.x, beacon_world[1] - true_pose.y)
    slip_err = estimate_slip_error(
        (slipped.x, slipped.y),
        (1.0, 0.0),
        beacon_rel_xy,
        beacon_expected_offset_xy=expected_offset,
    )
    assert math.hypot(*slip_err) >= 0.2

    vx, wz = compute_slip_recovery_cmd(
        (slipped.x, slipped.y),
        (1.0, 0.0),
        heading_yaw=slipped.yaw,
        beacon_rel_xy=beacon_rel_xy,
        beacon_expected_offset_xy=expected_offset,
        max_speed=0.5,
        min_effective_speed=0.06,
    )
    assert vx > 0.0
    assert wz < 0.0  # corrects positive yaw skid back toward beacon line

    imu_mut = ImuChaosMutator(
        ImuChaosConfig(
            wz_bias_rad_s=0.05,
            wz_noise_std=0.01,
            spike_prob=1.0,
            spike_rad_s=0.4,
            seed=11,
        ),
        engine=engine,
    )
    _ax, _ay, noisy_wz = imu_mut.mutate(0.0, 0.0, 0.0, sim_time_s=0.5)
    assert noisy_wz > 0.3

    scan_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(
            occluded_sectors_rad=((-0.5, 0.5),),
            range_noise_std_m=0.02,
            seed=11,
        ),
        engine=engine,
    )
    raw_ranges = [3.0] * 11
    mutated_ranges = scan_mut.mutate(
        raw_ranges,
        angle_min=-1.0,
        angle_increment=0.2,
        range_min=0.1,
        range_max=10.0,
        sim_time_s=0.5,
    )
    assert any(math.isinf(r) for r in mutated_ranges)
    assert any(math.isfinite(r) for r in mutated_ranges)
    assert engine.stats.counts.get("physics_odom_mutated", 0) >= 1
    assert engine.stats.counts.get("physics_imu_spike", 0) >= 1
    assert engine.stats.counts.get("physics_laserscan_mutated", 0) >= 1


@marionette_chaos
@marionette_covers("control", "actuation_brownout_tolerance", tier=1)
def test_chaos_cmd_vel_brownout_asymmetry() -> None:
    engine = ChaosEngine(seed=19)
    act_mut = CmdVelChaosMutator(
        ActuationChaosConfig(
            deadzone_vx=0.06,
            velocity_scale=0.5,
            max_vx=0.25,
            yaw_bias_per_vx=0.3,
            dropout_windows=(SimWindow(0.4, 0.6),),
            seed=19,
        ),
        engine=engine,
    )
    x, y, yaw = 0.0, 0.0, 0.0
    target = (1.0, 0.0)
    dt = 0.1
    dropped_seen = False

    for step_idx in range(150):
        sim_t = round(step_idx * dt, 3)
        raw_vx, raw_wz = compute_slip_recovery_cmd(
            (x, y),
            target,
            heading_yaw=yaw,
            beacon_rel_xy=(2.0 - x, -y),
            beacon_expected_offset_xy=(1.0, 0.0),
            max_speed=0.5,
            min_effective_speed=0.14,
            arrival_tol_m=0.03,
        )
        eff_vx, eff_wz = act_mut.mutate(raw_vx, raw_wz, sim_time_s=sim_t)
        if 0.4 <= sim_t <= 0.6:
            assert (eff_vx, eff_wz) == (0.0, 0.0)
            dropped_seen = True
        x += eff_vx * math.cos(yaw) * dt
        y += eff_vx * math.sin(yaw) * dt
        yaw += eff_wz * dt
        if math.hypot(target[0] - x, target[1] - y) <= 0.05:
            break

    assert dropped_seen is True
    assert math.hypot(target[0] - x, target[1] - y) <= 0.06
    assert engine.stats.counts.get("actuation_dropped", 0) >= 1
    assert engine.stats.counts.get("actuation_mutated", 0) >= 1


@marionette_chaos
@marionette_covers("mission", "process_compute_chaos_resilience", tier=1)
def test_chaos_timestamp_tf_process_and_compute_stress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = ChaosEngine(seed=23)
    ts_mut = TimestampChaosMutator(
        TimestampChaosConfig(
            stamp_offset_s=0.15,
            stamp_jitter_s=0.01,
            dropped_tf_frames=("camera_optical_frame",),
            active_windows=(SimWindow(0.5, 2.0),),
            seed=23,
        ),
        engine=engine,
    )
    assert ts_mut.mutate_stamp(1.0, sim_time_s=0.1) == pytest.approx(1.0)
    skewed = ts_mut.mutate_stamp(1.0, sim_time_s=1.0)
    assert 1.13 <= skewed <= 1.17
    assert ts_mut.should_drop_tf("camera_optical_frame", sim_time_s=1.0) is True
    assert ts_mut.should_drop_tf("base_link", sim_time_s=1.0) is False

    # Use synthetic POSIX signal numbers so freeze/resume state transitions run cross-platform.
    fake_sigstop = 19
    fake_sigcont = 18
    monkeypatch.setattr(signal, "SIGSTOP", fake_sigstop, raising=False)
    monkeypatch.setattr(signal, "SIGCONT", fake_sigcont, raising=False)
    sent_signals: list[tuple[int, int]] = []
    specs = [
        ProcessFaultSpec(
            process_name="beacon_vision_node",
            action="freeze",
            window=SimWindow(1.0, 2.0),
        )
    ]
    with ProcessChaosController(
        specs,
        signal_fn=lambda pid, sig: sent_signals.append((pid, sig)),
        pid_resolver=lambda name: [4242] if name == "beacon_vision_node" else [],
        engine=engine,
    ) as proc_ctrl:
        assert proc_ctrl.tick(0.5) == []
        assert proc_ctrl.tick(1.2) == ["freeze:4242"]
        assert proc_ctrl.tick(2.5) == ["resume:4242"]
    assert sent_signals == [(4242, fake_sigstop), (4242, fake_sigcont)]

    with ComputeStressController(
        ComputeStressConfig(
            cpu_workers=1,
            cpu_duty_cycle=0.1,
            memory_mb=4,
            window=SimWindow(0.5, 1.5),
        ),
        engine=engine,
    ) as stress_ctrl:
        assert stress_ctrl.tick(0.2) == []
        assert stress_ctrl.is_active is False
        assert stress_ctrl.tick(0.6) == ["compute_stress_start"]
        assert stress_ctrl.is_active is True
        assert stress_ctrl.allocated_bytes == 4 * 1024 * 1024
        assert stress_ctrl.tick(1.8) == ["compute_stress_stop"]
        assert stress_ctrl.is_active is False
        assert stress_ctrl.allocated_bytes == 0

    assert engine.stats.counts.get("process_tf_dropped", 0) == 1
    assert engine.stats.counts.get("process_frozen", 0) == 1
    assert engine.stats.counts.get("process_resumed", 0) == 1
    assert engine.stats.counts.get("compute_stress_activated", 0) == 1
    assert engine.stats.counts.get("compute_stress_deactivated", 0) == 1


@marionette_chaos
@marionette_covers("mission", "agent_link_reconnect_resilience", tier=1)
def test_chaos_agent_transport_reconnect() -> None:
    engine = ChaosEngine(seed=42)
    net = NetworkFaultEngine(
        NetworkFaultConfig(
            latency_ms=20.0,
            blackout_windows=(SimWindow(0.5, 0.8),),
            seed=42,
        ),
        engine=engine,
        fault_id="comms_net",
    )
    assert net.apply(0.6, "heartbeat") == []
    assert len(net.apply(0.9, "heartbeat")) == 1

    handler = AgentProtocolHandler(deadman_timeout_s=0.3)
    transport = ChaosAgentTransport(
        handler,
        AgentLinkChaosConfig(
            disconnect_windows=(SimWindow(1.0, 2.0),),
            heartbeat_drop_rate=0.0,
            duplicate_rate=0.0,
            seed=42,
        ),
        engine=engine,
    )
    acq = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=0.0)
    assert len(acq) == 1 and acq[0]["ok"] is True
    cmd_ok = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.3, "wz": 0.0}, now=0.1
    )
    assert len(cmd_ok) == 1 and cmd_ok[0]["ok"] is True

    dropped = transport.send({"type": "heartbeat", "operator_id": "op1"}, now=1.2)
    assert dropped == []
    assert handler.mock.lease.holder_id is None
    assert handler.mock.lease.state == "SAFE_IDLE"
    assert handler.mock.last_cmd_vel == (0.0, 0.0)

    rejected = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.2, "wz": 0.0}, now=2.2
    )
    assert len(rejected) == 1 and rejected[0]["ok"] is False

    reacq = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=2.3)
    assert len(reacq) == 1 and reacq[0]["ok"] is True
    cmd_after = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.2, "wz": 0.0}, now=2.4
    )
    assert len(cmd_after) == 1 and cmd_after[0]["ok"] is True
    assert engine.stats.counts.get("agent_disconnected", 0) >= 1
    assert engine.stats.counts.get("network_dropped", 0) >= 1
