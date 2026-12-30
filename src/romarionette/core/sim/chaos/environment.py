"""Deterministic sim-time Gazebo environment chaos controller and perturbation specs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import TracebackType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from typing_extensions import Self

from romarionette.core.artifacts.evidence.models import MapShape
from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.physics import _validate_finite


def _validate_non_empty(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")


def _validate_vec3(
    name: str, values: tuple[float, float, float], *, positive: bool = False
) -> None:
    if len(values) != 3:
        raise ValueError(f"{name} must be a 3-tuple, got {values!r}")
    for component in values:
        _validate_finite(name, component)
        if positive and component <= 0.0:
            raise ValueError(f"{name} components must be > 0, got {values!r}")


def _resolve_trigger(trigger_s: float, *, relative: bool, epoch_s: float) -> float:
    return epoch_s + trigger_s if relative else trigger_s


@dataclass(frozen=True, slots=True)
class ObstacleChaosSpec:
    """Dynamic or static box obstacle spawned and removed within a sim-time window."""

    name: str
    pose: Pose
    size_xyz: tuple[float, float, float]
    static: bool = True
    window: SimWindow = field(default_factory=lambda: SimWindow(0.0, 1e9))

    def __post_init__(self) -> None:
        _validate_non_empty("name", self.name)
        _validate_vec3("size_xyz", self.size_xyz, positive=True)


@dataclass(frozen=True, slots=True)
class WrenchChaosSpec:
    """Discrete one-shot force/torque impulse applied to a Gazebo entity at ``trigger_s``."""

    entity: str
    force_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
    torque_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
    trigger_s: float = 1.0
    relative: bool = True

    def __post_init__(self) -> None:
        _validate_non_empty("entity", self.entity)
        _validate_vec3("force_xyz", self.force_xyz)
        _validate_vec3("torque_xyz", self.torque_xyz)
        _validate_finite("trigger_s", self.trigger_s)


@dataclass(frozen=True, slots=True)
class SkidChaosSpec:
    """Discrete lateral/rotational pose slip applied to a Gazebo entity at ``trigger_s``."""

    entity: str
    dx: float = 0.0
    dy: float = 0.0
    dyaw: float = 0.0
    trigger_s: float = 1.0
    relative: bool = True

    def __post_init__(self) -> None:
        _validate_non_empty("entity", self.entity)
        _validate_finite("dx", self.dx)
        _validate_finite("dy", self.dy)
        _validate_finite("dyaw", self.dyaw)
        _validate_finite("trigger_s", self.trigger_s)


class EnvironmentChaosController:
    """Sim-time controller managing obstacle windows, wrench impulses, and entity skids."""

    def __init__(
        self,
        bridge: Any,
        *,
        obstacles: Sequence[ObstacleChaosSpec] = (),
        wrenches: Sequence[WrenchChaosSpec] = (),
        skids: Sequence[SkidChaosSpec] = (),
        pose_lookup: Callable[[str], Pose | None] | None = None,
        on_skid: Callable[[str, Pose], None] | None = None,
        engine: ChaosEngine | None = None,
    ) -> None:
        self._bridge = bridge
        self._obstacles = tuple(obstacles)
        self._wrenches = tuple(wrenches)
        self._skids = tuple(skids)
        self._pose_lookup = pose_lookup
        self._on_skid = on_skid
        self._engine = engine if engine is not None else ChaosEngine()

        self._spawned_obstacles: dict[str, ObstacleChaosSpec] = {}
        self._spawned_once: set[int] = set()
        self._fired_wrenches: set[int] = set()
        self._fired_skids: set[int] = set()
        self._last_sim_time_s = 0.0

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this controller."""
        return self._engine

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.cleanup()

    def _remove_obstacle(self, name: str, sim_time_s: float) -> bool:
        self._spawned_obstacles.pop(name, None)
        if not self._bridge.remove_entity(name):
            return False
        self._engine.record(
            sim_time_s,
            "environment",
            f"obstacle:{name}",
            "remove_obstacle",
            {"name": name},
        )
        self._engine.bump("environment_obstacles_removed")
        return True

    def tick(self, sim_time_s: float) -> list[str]:
        """Advance environment faults to ``sim_time_s`` and return action labels taken."""
        self._last_sim_time_s = sim_time_s
        epoch_s = self._engine.epoch_s
        actions: list[str] = []

        for idx, obs in enumerate(self._obstacles):
            active = obs.window.is_active(sim_time_s, epoch_s)
            if active and idx not in self._spawned_once:
                self._spawned_once.add(idx)
                if self._bridge.spawn_box_obstacle(
                    obs.name,
                    obs.pose,
                    obs.size_xyz,
                    static=obs.static,
                ):
                    self._spawned_obstacles[obs.name] = obs
                    self._engine.record(
                        sim_time_s,
                        "environment",
                        f"obstacle:{obs.name}",
                        "spawn_obstacle",
                        {
                            "name": obs.name,
                            "x": obs.pose.x,
                            "y": obs.pose.y,
                            "z": obs.pose.z,
                            "yaw": obs.pose.yaw,
                            "size_xyz": list(obs.size_xyz),
                            "static": obs.static,
                        },
                    )
                    self._engine.bump("environment_obstacles_spawned")
                    actions.append(f"spawn:{obs.name}")
            elif (
                not active
                and obs.name in self._spawned_obstacles
                and self._remove_obstacle(obs.name, sim_time_s)
            ):
                actions.append(f"remove:{obs.name}")

        for idx, wrench in enumerate(self._wrenches):
            if idx in self._fired_wrenches:
                continue
            trigger_abs = _resolve_trigger(
                wrench.trigger_s,
                relative=wrench.relative,
                epoch_s=epoch_s,
            )
            if sim_time_s < trigger_abs:
                continue
            self._fired_wrenches.add(idx)
            if self._bridge.apply_wrench(
                wrench.entity,
                force_xyz=wrench.force_xyz,
                torque_xyz=wrench.torque_xyz,
            ):
                self._engine.record(
                    sim_time_s,
                    "environment",
                    f"wrench:{wrench.entity}",
                    "apply_wrench",
                    {
                        "entity": wrench.entity,
                        "force_xyz": list(wrench.force_xyz),
                        "torque_xyz": list(wrench.torque_xyz),
                    },
                )
                self._engine.bump("environment_wrenches_applied")
                actions.append(f"wrench:{wrench.entity}")

        for idx, skid in enumerate(self._skids):
            if idx in self._fired_skids:
                continue
            trigger_abs = _resolve_trigger(
                skid.trigger_s,
                relative=skid.relative,
                epoch_s=epoch_s,
            )
            if sim_time_s < trigger_abs:
                continue
            self._fired_skids.add(idx)
            current_pose = self._pose_lookup(skid.entity) if self._pose_lookup is not None else None
            if current_pose is None:
                continue
            if self._bridge.skid_entity(
                skid.entity,
                current_pose,
                dx=skid.dx,
                dy=skid.dy,
                dyaw=skid.dyaw,
            ):
                new_pose = Pose(
                    current_pose.x + skid.dx,
                    current_pose.y + skid.dy,
                    current_pose.z,
                    current_pose.yaw + skid.dyaw,
                )
                if self._on_skid is not None:
                    self._on_skid(skid.entity, new_pose)
                self._engine.record(
                    sim_time_s,
                    "environment",
                    f"skid:{skid.entity}",
                    "skid_entity",
                    {
                        "entity": skid.entity,
                        "dx": skid.dx,
                        "dy": skid.dy,
                        "dyaw": skid.dyaw,
                    },
                )
                self._engine.bump("environment_skids_applied")
                actions.append(f"skid:{skid.entity}")

        return actions

    def active_map_shapes(self) -> list[MapShape]:
        """Return 2D top-down ``MapShape`` descriptors for all currently spawned obstacles."""
        shapes: list[MapShape] = []
        for spec in self._spawned_obstacles.values():
            sx, sy, _sz = spec.size_xyz
            shapes.append(
                MapShape(
                    name=spec.name,
                    kind="box",
                    x=spec.pose.x,
                    y=spec.pose.y,
                    yaw=spec.pose.yaw,
                    width=sx,
                    depth=sy,
                    is_floor=False,
                    is_static=spec.static,
                )
            )
        return shapes

    def cleanup(self) -> None:
        """Remove every still-spawned obstacle from the simulation world."""
        for name in list(self._spawned_obstacles):
            self._remove_obstacle(name, self._last_sim_time_s)
