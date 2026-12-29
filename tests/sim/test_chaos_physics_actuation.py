"""Unit tests for physics (odom slip, IMU, LaserScan) and actuation (CmdVel) chaos mutators."""

from __future__ import annotations

import math
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from romarionette.core.sim.chaos import (
    ActuationChaosConfig,
    ChaosEngine,
    CmdVelChaosMutator,
    ImuChaosConfig,
    ImuChaosMutator,
    LaserScanChaosConfig,
    LaserScanChaosMutator,
    OdomSlipConfig,
    OdomSlipMutator,
    OdomState,
    SimWindow,
)


def _make_ros_odom(
    x: float = 0.0,
    y: float = 0.0,
    yaw: float = 0.0,
    vx: float = 0.0,
    vy: float = 0.0,
    wz: float = 0.0,
) -> SimpleNamespace:
    return SimpleNamespace(
        pose=SimpleNamespace(
            pose=SimpleNamespace(
                position=SimpleNamespace(x=x, y=y, z=0.0),
                orientation=SimpleNamespace(
                    x=0.0,
                    y=0.0,
                    z=math.sin(yaw * 0.5),
                    w=math.cos(yaw * 0.5),
                ),
            )
        ),
        twist=SimpleNamespace(
            twist=SimpleNamespace(
                linear=SimpleNamespace(x=vx, y=vy, z=0.0),
                angular=SimpleNamespace(x=0.0, y=0.0, z=wz),
            )
        ),
    )


def test_odom_slip_scales_and_applies_skid_in_window() -> None:
    """OdomSlipMutator scales velocities and adds skid offset only inside active slip_windows."""
    engine = ChaosEngine(seed=11, epoch_s=5.0)
    cfg = OdomSlipConfig(
        linear_scale=0.6,
        angular_scale=0.5,
        skid_offset_xy_yaw=(0.25, -0.15, 0.1),
        slip_windows=(SimWindow(2.0, 4.0, relative=True),),
    )
    mut = OdomSlipMutator(cfg, engine=engine)
    state = OdomState(x=1.0, y=2.0, yaw=0.5, vx=1.0, vy=0.4, wz=0.8)

    # Outside window (sim_time=6.0 -> relative 1.0 < 2.0): returned unchanged.
    out_before = mut.mutate(state, sim_time_s=6.0)
    assert out_before == state
    assert engine.stats.events_fired == 0

    # Inside window (sim_time=7.5 -> relative 2.5 in [2.0, 4.0]): scaled + offset.
    out_active = mut.mutate(state, sim_time_s=7.5)
    assert out_active.x == pytest.approx(1.25)
    assert out_active.y == pytest.approx(1.85)
    assert out_active.yaw == pytest.approx(0.6)
    assert out_active.vx == pytest.approx(0.6)
    assert out_active.vy == pytest.approx(0.24)
    assert out_active.wz == pytest.approx(0.4)
    assert engine.stats.counts["physics_odom_mutated"] == 1
    assert engine.events[-1].domain == "physics"

    # After window (sim_time=10.0 -> relative 5.0 > 4.0): returned unchanged.
    out_after = mut.mutate(state, sim_time_s=10.0)
    assert out_after == state


def test_odom_slip_ros_duck_type_and_drift() -> None:
    """OdomSlipMutator accumulates deterministic drift and mutates ROS Odometry objects."""
    cfg = OdomSlipConfig(
        linear_scale=0.8,
        skid_offset_xy_yaw=(0.1, 0.0, 0.2),
        drift_std_per_m=0.05,
        seed=77,
    )
    mut_a = OdomSlipMutator(cfg, engine=ChaosEngine(seed=77))
    mut_b = OdomSlipMutator(cfg, engine=ChaosEngine(seed=77))

    steps = [
        OdomState(x=0.0, y=0.0, yaw=0.0, vx=1.0, vy=0.0, wz=0.0),
        OdomState(x=2.0, y=0.0, yaw=0.0, vx=1.0, vy=0.0, wz=0.0),
        OdomState(x=5.0, y=4.0, yaw=0.1, vx=1.0, vy=0.0, wz=0.0),
    ]
    outs_a = [mut_a.mutate(s, sim_time_s=float(i)) for i, s in enumerate(steps)]
    outs_b = [mut_b.mutate(s, sim_time_s=float(i)) for i, s in enumerate(steps)]
    assert outs_a == outs_b
    # Drift should move x, y away from base + skid_offset.
    assert outs_a[-1].x != pytest.approx(5.1)

    # ROS Odometry duck-type mutation
    ros_mut = OdomSlipMutator(
        OdomSlipConfig(linear_scale=0.5, angular_scale=0.25, skid_offset_xy_yaw=(0.3, -0.2, 0.4)),
        engine=ChaosEngine(seed=10),
    )
    msg = _make_ros_odom(x=1.0, y=2.0, yaw=0.1, vx=2.0, vy=-1.0, wz=0.8)
    returned = ros_mut.mutate_ros_odom(msg, sim_time_s=1.0)
    assert returned is msg
    assert msg.pose.pose.position.x == pytest.approx(1.3)
    assert msg.pose.pose.position.y == pytest.approx(1.8)
    q = msg.pose.pose.orientation
    yaw_out = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
    assert yaw_out == pytest.approx(0.5)
    assert msg.twist.twist.linear.x == pytest.approx(1.0)
    assert msg.twist.twist.linear.y == pytest.approx(-0.5)
    assert msg.twist.twist.angular.z == pytest.approx(0.2)


def test_imu_bias_noise_and_spike() -> None:
    """ImuChaosMutator injects bias, Gaussian noise, and deterministic spikes within windows."""
    # Outside window -> pass-through
    win_engine = ChaosEngine(seed=5)
    win_mut = ImuChaosMutator(
        ImuChaosConfig(
            wz_bias_rad_s=0.1,
            active_windows=(SimWindow(1.0, 2.0, relative=False),),
        ),
        engine=win_engine,
    )
    assert win_mut.mutate(0.5, -0.2, 0.3, sim_time_s=0.5) == (0.5, -0.2, 0.3)
    assert win_mut.mutate(0.5, -0.2, 0.3, sim_time_s=1.5) == pytest.approx((0.5, -0.2, 0.4))

    # Deterministic noise + guaranteed spike
    engine = ChaosEngine(seed=99)
    mut = ImuChaosMutator(
        ImuChaosConfig(
            wz_bias_rad_s=0.05,
            wz_noise_std=0.01,
            accel_noise_std=0.1,
            spike_prob=1.0,
            spike_rad_s=2.0,
        ),
        engine=engine,
    )
    ax, ay, wz = mut.mutate(0.0, 0.0, 0.1, sim_time_s=2.0)
    assert ax != 0.0
    assert ay != 0.0
    # 0.1 + 0.05 bias + 2.0 spike + tiny noise (~0.01)
    assert 2.05 < wz < 2.25
    assert engine.stats.counts["physics_imu_mutated"] == 1

    # ROS IMU duck-type mutation
    imu_msg = SimpleNamespace(
        linear_acceleration=SimpleNamespace(x=1.0, y=-1.0, z=9.81),
        angular_velocity=SimpleNamespace(x=0.0, y=0.0, z=0.2),
    )
    bias_mut = ImuChaosMutator(ImuChaosConfig(wz_bias_rad_s=-0.05))
    ret = bias_mut.mutate_ros_imu(imu_msg, sim_time_s=3.0)
    assert ret is imu_msg
    assert imu_msg.linear_acceleration.x == pytest.approx(1.0)
    assert imu_msg.linear_acceleration.y == pytest.approx(-1.0)
    assert imu_msg.angular_velocity.z == pytest.approx(0.15)


def test_laserscan_sector_occlusion_drop_and_phantom() -> None:
    """LaserScanChaosMutator handles occluded sectors, drops, phantoms, and noise."""
    ranges = [2.0, 2.0, 2.0, 2.0, 2.0]
    angle_min = -1.0
    angle_increment = 0.5  # angles: -1.0, -0.5, 0.0, 0.5, 1.0

    # Occluded sector [-0.6, 0.1] covers indices 1 (-0.5) and 2 (0.0)
    occ_engine = ChaosEngine(seed=12)
    occ_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(
            occluded_sectors_rad=((-0.6, 0.1),),
            drop_value=float("inf"),
        ),
        engine=occ_engine,
    )
    out_occ = occ_mut.mutate(ranges, angle_min, angle_increment, 0.1, 10.0, sim_time_s=1.0)
    assert out_occ[0] == pytest.approx(2.0)
    assert math.isinf(out_occ[1])
    assert math.isinf(out_occ[2])
    assert out_occ[3] == pytest.approx(2.0)
    assert out_occ[4] == pytest.approx(2.0)
    assert occ_engine.stats.counts["physics_laserscan_mutated"] == 1

    # Full ray drop
    drop_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(ray_drop_rate=1.0, drop_value=0.0),
    )
    assert drop_mut.mutate(ranges, angle_min, angle_increment, 0.1, 10.0) == [0.0] * 5

    # Full phantom spike clamped to [range_min, range_max]
    phantom_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(phantom_spike_rate=1.0, phantom_range_m=0.05),
    )
    assert phantom_mut.mutate(ranges, angle_min, angle_increment, 0.2, 10.0) == [0.2] * 5

    # Gaussian noise stays finite and clamped, and preserves non-finite rays
    noisy_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(range_noise_std_m=0.5),
        engine=ChaosEngine(seed=33),
    )
    mixed = [0.2, float("inf"), 9.9]
    out_noisy = noisy_mut.mutate(mixed, -0.5, 0.5, 0.2, 10.0)
    assert 0.2 <= out_noisy[0] <= 10.0
    assert math.isinf(out_noisy[1])
    assert 0.2 <= out_noisy[2] <= 10.0

    # ROS LaserScan duck-type and active_windows check
    scan_msg = SimpleNamespace(
        ranges=[3.0, 3.0, 3.0],
        angle_min=-0.5,
        angle_increment=0.5,
        range_min=0.1,
        range_max=8.0,
    )
    win_mut = LaserScanChaosMutator(
        LaserScanChaosConfig(
            phantom_spike_rate=1.0,
            phantom_range_m=0.35,
            active_windows=(SimWindow(5.0, 6.0, relative=False),),
        )
    )
    win_mut.mutate_ros_scan(scan_msg, sim_time_s=1.0)
    assert scan_msg.ranges == [3.0, 3.0, 3.0]
    win_mut.mutate_ros_scan(scan_msg, sim_time_s=5.5)
    assert scan_msg.ranges == [0.35, 0.35, 0.35]


def test_cmd_vel_deadzone_brownout_asymmetry_dropout_and_hold() -> None:
    """CmdVelChaosMutator applies deadzone, scale, yaw bias, clamp, dropout, and hold."""
    engine = ChaosEngine(seed=42)
    cfg = ActuationChaosConfig(
        deadzone_vx=0.1,
        deadzone_wz=0.05,
        velocity_scale=0.5,
        max_vx=0.4,
        max_wz=0.6,
        yaw_bias_per_vx=0.2,
        dropout_windows=(SimWindow(5.0, 6.0, relative=False),),
        hold_windows=(SimWindow(2.0, 3.0, relative=False),),
    )
    mut = CmdVelChaosMutator(cfg, engine=engine)

    # Deadzone zeroes small commands
    assert mut.mutate(0.05, 0.02, sim_time_s=0.5) == (0.0, 0.0)

    # Normal shaping: vx=1.0 -> scaled 0.5 -> clamped 0.4?
    # Note: yaw_bias_per_vx * vx_after_scale = 0.2 * 0.5 = 0.1; wz = 1.0*0.5 + 0.1 = 0.6
    # Wait: test both clamping and non-clamping clearly:
    vx1, wz1 = mut.mutate(0.6, 0.4, sim_time_s=1.0)
    # scaled: vx=0.3, wz=0.2; yaw_bias: wz += 0.2 * 0.3 = 0.26; within limits [0.4, 0.6]
    assert vx1 == pytest.approx(0.3)
    assert wz1 == pytest.approx(0.26)

    # Hold window [2.0, 3.0]: repeats last command (0.3, 0.26) ignoring new input
    held = mut.mutate(1.0, -1.0, sim_time_s=2.5)
    assert held == pytest.approx((0.3, 0.26))
    assert engine.stats.counts["actuation_held"] == 1

    # Clamping when exceeding max_vx / max_wz
    vx_clamped, wz_clamped = mut.mutate(2.0, 2.0, sim_time_s=4.0)
    assert vx_clamped == pytest.approx(0.4)
    assert wz_clamped == pytest.approx(0.6)

    # Dropout window [5.0, 6.0]: outputs (0.0, 0.0)
    dropped = mut.mutate(0.5, 0.5, sim_time_s=5.5)
    assert dropped == (0.0, 0.0)
    assert engine.stats.counts["actuation_dropped"] == 1

    # ROS Twist duck-type mutation
    twist = SimpleNamespace(
        linear=SimpleNamespace(x=0.6, y=0.0, z=0.0),
        angular=SimpleNamespace(x=0.0, y=0.0, z=0.4),
    )
    ret = mut.mutate_ros_twist(twist, sim_time_s=7.0)
    assert ret is twist
    assert twist.linear.x == pytest.approx(0.3)
    assert twist.angular.z == pytest.approx(0.26)


def test_physics_and_actuation_validation_errors() -> None:
    """Configs are frozen and validate finite bounds, non-negative limits, and probabilities."""
    with pytest.raises(FrozenInstanceError):
        OdomState(0.0, 0.0, 0.0).x = 1.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        OdomSlipConfig().seed = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        ImuChaosConfig().seed = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        LaserScanChaosConfig().seed = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        ActuationChaosConfig().seed = 1  # type: ignore[misc]

    for bad_odom in [
        {"linear_scale": float("nan")},
        {"angular_scale": float("inf")},
        {"skid_offset_xy_yaw": (float("nan"), 0.0, 0.0)},
        {"skid_offset_xy_yaw": (0.0, 0.0)},
        {"drift_std_per_m": -0.1},
        {"drift_std_per_m": float("inf")},
    ]:
        with pytest.raises(ValueError):
            OdomSlipConfig(**bad_odom)  # type: ignore[arg-type]

    for bad_imu in [
        {"wz_bias_rad_s": float("nan")},
        {"wz_noise_std": -0.01},
        {"accel_noise_std": -0.1},
        {"spike_prob": -0.1},
        {"spike_prob": 1.1},
        {"spike_rad_s": float("inf")},
    ]:
        with pytest.raises(ValueError):
            ImuChaosConfig(**bad_imu)  # type: ignore[arg-type]

    for bad_scan in [
        {"range_noise_std_m": -0.1},
        {"ray_drop_rate": -0.01},
        {"ray_drop_rate": 1.5},
        {"phantom_spike_rate": -0.1},
        {"phantom_spike_rate": 1.1},
        {"phantom_range_m": -0.2},
        {"occluded_sectors_rad": ((1.0, 0.5),)},
        {"occluded_sectors_rad": ((float("nan"), 1.0),)},
    ]:
        with pytest.raises(ValueError):
            LaserScanChaosConfig(**bad_scan)  # type: ignore[arg-type]

    for bad_act in [
        {"deadzone_vx": -0.1},
        {"deadzone_wz": -0.1},
        {"velocity_scale": -0.5},
        {"velocity_scale": float("nan")},
        {"max_vx": -1.0},
        {"max_wz": -0.1},
        {"yaw_bias_per_vx": float("inf")},
    ]:
        with pytest.raises(ValueError):
            ActuationChaosConfig(**bad_act)  # type: ignore[arg-type]
