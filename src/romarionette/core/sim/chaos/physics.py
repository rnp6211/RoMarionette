"""Deterministic sim-time physics, odometry slip, IMU, and LaserScan chaos mutators."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from romarionette.core.sim.bridge import _yaw_to_quaternion
from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.network import (
    _validate_non_negative_finite,
    _validate_probability,
)


def _validate_finite(name: str, value: float) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite, got {value!r}")


def _quaternion_to_yaw(qx: float, qy: float, qz: float, qw: float) -> float:
    """Extract planar yaw in radians from an ``(x, y, z, w)`` quaternion."""
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    return math.atan2(siny_cosp, cosy_cosp)


@dataclass(frozen=True, slots=True)
class OdomState:
    """Immutable 2D planar odometry state with body velocities."""

    x: float
    y: float
    yaw: float
    vx: float = 0.0
    vy: float = 0.0
    wz: float = 0.0


@dataclass(frozen=True, slots=True)
class OdomSlipConfig:
    """Configuration for deterministic sim-time wheel slip and odometry drift."""

    linear_scale: float = 1.0
    angular_scale: float = 1.0
    skid_offset_xy_yaw: tuple[float, float, float] = (0.0, 0.0, 0.0)
    drift_std_per_m: float = 0.0
    slip_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_finite("linear_scale", self.linear_scale)
        _validate_finite("angular_scale", self.angular_scale)
        if len(self.skid_offset_xy_yaw) != 3:
            raise ValueError(
                "skid_offset_xy_yaw must be a 3-tuple (dx, dy, dyaw), "
                f"got {self.skid_offset_xy_yaw!r}"
            )
        for idx, val in enumerate(self.skid_offset_xy_yaw):
            _validate_finite(f"skid_offset_xy_yaw[{idx}]", val)
        _validate_non_negative_finite("drift_std_per_m", self.drift_std_per_m)


class OdomSlipMutator:
    """Deterministic odometry slip, skid offset, and random-walk drift injector."""

    def __init__(
        self,
        config: OdomSlipConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "physics_odom",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)
        self._prev_xy: tuple[float, float] | None = None
        self._drift_x = 0.0
        self._drift_y = 0.0

    @property
    def config(self) -> OdomSlipConfig:
        """Return the immutable odometry slip configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def mutate(self, state: OdomState, *, sim_time_s: float = 0.0) -> OdomState:
        """Apply wheel slip scaling, skid offset, and random-walk drift to ``state``."""
        epoch_s = self._engine.epoch_s
        if self._config.slip_windows and not any(
            w.is_active(sim_time_s, epoch_s) for w in self._config.slip_windows
        ):
            self._prev_xy = (state.x, state.y)
            return state

        if self._prev_xy is None:
            step_dist = 0.0
        else:
            step_dist = math.hypot(state.x - self._prev_xy[0], state.y - self._prev_xy[1])
        self._prev_xy = (state.x, state.y)

        if self._config.drift_std_per_m > 0.0:
            scale = self._config.drift_std_per_m * max(1.0, step_dist)
            self._drift_x += self._rng.gauss(0.0, scale)
            self._drift_y += self._rng.gauss(0.0, scale)

        dx, dy, dyaw = self._config.skid_offset_xy_yaw
        mutated = OdomState(
            x=state.x + dx + self._drift_x,
            y=state.y + dy + self._drift_y,
            yaw=state.yaw + dyaw,
            vx=state.vx * self._config.linear_scale,
            vy=state.vy * self._config.linear_scale,
            wz=state.wz * self._config.angular_scale,
        )

        is_configured = (
            self._config.linear_scale != 1.0
            or self._config.angular_scale != 1.0
            or self._config.skid_offset_xy_yaw != (0.0, 0.0, 0.0)
            or self._config.drift_std_per_m > 0.0
        )
        if is_configured:
            self._engine.record(
                sim_time_s,
                "physics",
                self._fault_id,
                "mutate",
                {
                    "linear_scale": self._config.linear_scale,
                    "angular_scale": self._config.angular_scale,
                    "drift_xy": (self._drift_x, self._drift_y),
                },
            )
            self._engine.bump("physics_odom_mutated")

        return mutated

    def mutate_ros_odom(self, msg: Any, *, sim_time_s: float = 0.0) -> Any:
        """Mutate a duck-typed ROS ``Odometry`` message in place and return it."""
        pos = msg.pose.pose.position
        orient = msg.pose.pose.orientation
        lin = msg.twist.twist.linear
        ang = msg.twist.twist.angular

        yaw = _quaternion_to_yaw(
            float(orient.x),
            float(orient.y),
            float(orient.z),
            float(orient.w),
        )
        state = OdomState(
            x=float(pos.x),
            y=float(pos.y),
            yaw=yaw,
            vx=float(lin.x),
            vy=float(lin.y),
            wz=float(ang.z),
        )
        mutated = self.mutate(state, sim_time_s=sim_time_s)

        pos.x = mutated.x
        pos.y = mutated.y
        if mutated.yaw != yaw:
            qx, qy, qz, qw = _yaw_to_quaternion(mutated.yaw)
            orient.x = qx
            orient.y = qy
            orient.z = qz
            orient.w = qw
        lin.x = mutated.vx
        lin.y = mutated.vy
        ang.z = mutated.wz
        return msg


@dataclass(frozen=True, slots=True)
class ImuChaosConfig:
    """Configuration for deterministic sim-time IMU bias, noise, and spike faults."""

    wz_bias_rad_s: float = 0.0
    wz_noise_std: float = 0.0
    accel_noise_std: float = 0.0
    spike_prob: float = 0.0
    spike_rad_s: float = 0.0
    active_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_finite("wz_bias_rad_s", self.wz_bias_rad_s)
        _validate_non_negative_finite("wz_noise_std", self.wz_noise_std)
        _validate_non_negative_finite("accel_noise_std", self.accel_noise_std)
        _validate_probability("spike_prob", self.spike_prob)
        _validate_finite("spike_rad_s", self.spike_rad_s)


class ImuChaosMutator:
    """Deterministic IMU gyro bias, Gaussian noise, and angular-rate spike injector."""

    def __init__(
        self,
        config: ImuChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "physics_imu",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)

    @property
    def config(self) -> ImuChaosConfig:
        """Return the immutable IMU chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def mutate(
        self,
        ax: float,
        ay: float,
        wz: float,
        *,
        sim_time_s: float = 0.0,
    ) -> tuple[float, float, float]:
        """Apply IMU bias, noise, and spikes to ``(ax, ay, wz)``."""
        epoch_s = self._engine.epoch_s
        if self._config.active_windows and not any(
            w.is_active(sim_time_s, epoch_s) for w in self._config.active_windows
        ):
            return (float(ax), float(ay), float(wz))

        out_ax = float(ax)
        out_ay = float(ay)
        out_wz = float(wz) + self._config.wz_bias_rad_s

        if self._config.accel_noise_std > 0.0:
            out_ax += self._rng.gauss(0.0, self._config.accel_noise_std)
            out_ay += self._rng.gauss(0.0, self._config.accel_noise_std)
        if self._config.wz_noise_std > 0.0:
            out_wz += self._rng.gauss(0.0, self._config.wz_noise_std)

        spiked = False
        if self._config.spike_prob > 0.0 and self._rng.random() < self._config.spike_prob:
            out_wz += self._config.spike_rad_s
            spiked = True

        if (
            self._config.wz_bias_rad_s != 0.0
            or self._config.wz_noise_std > 0.0
            or self._config.accel_noise_std > 0.0
            or spiked
        ):
            self._engine.record(
                sim_time_s,
                "physics",
                self._fault_id,
                "mutate",
                {"spiked": spiked},
            )
            self._engine.bump("physics_imu_mutated")
            if spiked:
                self._engine.bump("physics_imu_spike")

        return (out_ax, out_ay, out_wz)

    def mutate_ros_imu(self, msg: Any, *, sim_time_s: float = 0.0) -> Any:
        """Mutate a duck-typed ROS ``Imu`` message in place and return it."""
        lin_acc = msg.linear_acceleration
        ang_vel = msg.angular_velocity
        ax, ay, wz = self.mutate(
            float(lin_acc.x),
            float(lin_acc.y),
            float(ang_vel.z),
            sim_time_s=sim_time_s,
        )
        lin_acc.x = ax
        lin_acc.y = ay
        ang_vel.z = wz
        return msg


@dataclass(frozen=True, slots=True)
class LaserScanChaosConfig:
    """Configuration for deterministic sim-time 2D LiDAR ``LaserScan`` faults."""

    range_noise_std_m: float = 0.0
    ray_drop_rate: float = 0.0
    drop_value: float = float("inf")
    phantom_spike_rate: float = 0.0
    phantom_range_m: float = 0.35
    occluded_sectors_rad: tuple[tuple[float, float], ...] = ()
    active_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_non_negative_finite("range_noise_std_m", self.range_noise_std_m)
        _validate_probability("ray_drop_rate", self.ray_drop_rate)
        _validate_probability("phantom_spike_rate", self.phantom_spike_rate)
        _validate_non_negative_finite("phantom_range_m", self.phantom_range_m)
        for idx, sector in enumerate(self.occluded_sectors_rad):
            if len(sector) != 2:
                raise ValueError(
                    f"occluded_sectors_rad[{idx}] must be (start_rad, end_rad), got {sector!r}"
                )
            start_rad, end_rad = sector
            _validate_finite(f"occluded_sectors_rad[{idx}][0]", start_rad)
            _validate_finite(f"occluded_sectors_rad[{idx}][1]", end_rad)
            if end_rad < start_rad:
                raise ValueError(
                    f"occluded_sectors_rad[{idx}] end ({end_rad!r}) must be >= start ({start_rad!r})"
                )


class LaserScanChaosMutator:
    """Deterministic LiDAR ``LaserScan`` occlusion, ray drop, phantom, and noise injector."""

    def __init__(
        self,
        config: LaserScanChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "physics_laserscan",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)

    @property
    def config(self) -> LaserScanChaosConfig:
        """Return the immutable LaserScan chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def mutate(
        self,
        ranges: Sequence[float],
        angle_min: float,
        angle_increment: float,
        range_min: float,
        range_max: float,
        *,
        sim_time_s: float = 0.0,
    ) -> list[float]:
        """Mutate ``ranges`` deterministically according to configured scan faults."""
        _validate_finite("angle_min", angle_min)
        _validate_finite("angle_increment", angle_increment)
        _validate_finite("range_min", range_min)
        _validate_finite("range_max", range_max)
        if range_max < range_min:
            raise ValueError(f"range_max ({range_max!r}) must be >= range_min ({range_min!r})")

        epoch_s = self._engine.epoch_s
        if self._config.active_windows and not any(
            w.is_active(sim_time_s, epoch_s) for w in self._config.active_windows
        ):
            return [float(r) for r in ranges]

        sectors = self._config.occluded_sectors_rad
        drop_rate = self._config.ray_drop_rate
        drop_val = self._config.drop_value
        phantom_rate = self._config.phantom_spike_rate
        phantom_val = max(range_min, min(range_max, self._config.phantom_range_m))
        noise_std = self._config.range_noise_std_m

        out: list[float] = []
        occluded_count = 0
        dropped_count = 0
        phantom_count = 0
        noisy_count = 0

        for idx, raw_r in enumerate(ranges):
            angle = angle_min + idx * angle_increment
            if any(start_rad <= angle <= end_rad for start_rad, end_rad in sectors):
                out.append(drop_val)
                occluded_count += 1
            elif drop_rate > 0.0 and self._rng.random() < drop_rate:
                out.append(drop_val)
                dropped_count += 1
            elif phantom_rate > 0.0 and self._rng.random() < phantom_rate:
                out.append(phantom_val)
                phantom_count += 1
            elif noise_std > 0.0 and math.isfinite(raw_r):
                noisy = float(raw_r) + self._rng.gauss(0.0, noise_std)
                out.append(max(range_min, min(range_max, noisy)))
                noisy_count += 1
            else:
                out.append(float(raw_r))

        if any((occluded_count, dropped_count, phantom_count, noisy_count)):
            self._engine.record(
                sim_time_s,
                "physics",
                self._fault_id,
                "mutate",
                {
                    "occluded": occluded_count,
                    "dropped": dropped_count,
                    "phantom": phantom_count,
                    "noisy": noisy_count,
                },
            )
            self._engine.bump("physics_laserscan_mutated")

        return out

    def mutate_ros_scan(self, msg: Any, *, sim_time_s: float = 0.0) -> Any:
        """Mutate a duck-typed ROS ``LaserScan`` message in place and return it."""
        msg.ranges = self.mutate(
            msg.ranges,
            float(msg.angle_min),
            float(msg.angle_increment),
            float(msg.range_min),
            float(msg.range_max),
            sim_time_s=sim_time_s,
        )
        return msg
