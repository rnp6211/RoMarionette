"""Deterministic sim-time actuation and ``cmd_vel`` chaos mutator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.network import _validate_non_negative_finite
from romarionette.core.sim.chaos.physics import _validate_finite


@dataclass(frozen=True, slots=True)
class ActuationChaosConfig:
    """Configuration for deterministic sim-time velocity command faults."""

    deadzone_vx: float = 0.0
    deadzone_wz: float = 0.0
    velocity_scale: float = 1.0
    max_vx: float | None = None
    max_wz: float | None = None
    yaw_bias_per_vx: float = 0.0
    dropout_windows: tuple[SimWindow, ...] = ()
    hold_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_non_negative_finite("deadzone_vx", self.deadzone_vx)
        _validate_non_negative_finite("deadzone_wz", self.deadzone_wz)
        _validate_non_negative_finite("velocity_scale", self.velocity_scale)
        if self.max_vx is not None:
            _validate_non_negative_finite("max_vx", self.max_vx)
        if self.max_wz is not None:
            _validate_non_negative_finite("max_wz", self.max_wz)
        _validate_finite("yaw_bias_per_vx", self.yaw_bias_per_vx)


class CmdVelChaosMutator:
    """Deterministic mutator injecting deadzones, brownout, asymmetry, clamping, dropout, and hold."""

    def __init__(
        self,
        config: ActuationChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "actuation_cmd_vel",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)
        self._last_cmd: tuple[float, float] | None = None

    @property
    def config(self) -> ActuationChaosConfig:
        """Return the immutable actuation chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def mutate(self, vx: float, wz: float, *, sim_time_s: float = 0.0) -> tuple[float, float]:
        """Apply actuation faults to ``(vx, wz)`` and return the mutated command pair."""
        epoch_s = self._engine.epoch_s
        if any(w.is_active(sim_time_s, epoch_s) for w in self._config.dropout_windows):
            self._engine.record(sim_time_s, "actuation", self._fault_id, "dropout")
            self._engine.bump("actuation_dropped")
            return (0.0, 0.0)

        if (
            any(w.is_active(sim_time_s, epoch_s) for w in self._config.hold_windows)
            and self._last_cmd is not None
        ):
            self._engine.record(sim_time_s, "actuation", self._fault_id, "hold")
            self._engine.bump("actuation_held")
            return self._last_cmd

        in_vx = float(vx)
        in_wz = float(wz)

        out_vx = 0.0 if abs(in_vx) < self._config.deadzone_vx else in_vx
        out_wz = 0.0 if abs(in_wz) < self._config.deadzone_wz else in_wz

        out_vx *= self._config.velocity_scale
        out_wz *= self._config.velocity_scale

        out_wz += self._config.yaw_bias_per_vx * out_vx

        if self._config.max_vx is not None:
            out_vx = max(-self._config.max_vx, min(self._config.max_vx, out_vx))
        if self._config.max_wz is not None:
            out_wz = max(-self._config.max_wz, min(self._config.max_wz, out_wz))

        self._last_cmd = (out_vx, out_wz)

        if (out_vx, out_wz) != (in_vx, in_wz):
            self._engine.record(
                sim_time_s,
                "actuation",
                self._fault_id,
                "mutate",
                {"vx": out_vx, "wz": out_wz},
            )
            self._engine.bump("actuation_mutated")

        return (out_vx, out_wz)

    def mutate_ros_twist(self, msg: Any, *, sim_time_s: float = 0.0) -> Any:
        """Mutate a duck-typed ROS ``Twist`` message in place and return it."""
        out_vx, out_wz = self.mutate(
            float(msg.linear.x),
            float(msg.angular.z),
            sim_time_s=sim_time_s,
        )
        msg.linear.x = out_vx
        msg.angular.z = out_wz
        return msg
