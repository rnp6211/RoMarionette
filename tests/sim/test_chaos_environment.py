"""Unit tests for EnvironmentChaosController and discrete Gazebo perturbation specs."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos import (
    ChaosEngine,
    EnvironmentChaosController,
    ObstacleChaosSpec,
    SimWindow,
    SkidChaosSpec,
    WrenchChaosSpec,
)


class _RecordingBridge:
    """Fake SimBridgeClient recording obstacle, wrench, and skid invocations."""

    def __init__(self) -> None:
        self.spawned: list[tuple[str, Pose, tuple[float, float, float], bool]] = []
        self.removed: list[str] = []
        self.wrenches: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]] = []
        self.skids: list[tuple[str, Pose, float, float, float]] = []

    def spawn_box_obstacle(
        self,
        name: str,
        pose: Pose,
        size_xyz: tuple[float, float, float],
        *,
        static: bool = True,
    ) -> bool:
        self.spawned.append((name, pose, size_xyz, static))
        return True

    def remove_entity(self, name: str) -> bool:
        self.removed.append(name)
        return True

    def apply_wrench(
        self,
        entity: str,
        *,
        force_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
        torque_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> bool:
        self.wrenches.append((entity, force_xyz, torque_xyz))
        return True

    def skid_entity(
        self,
        entity: str,
        current_pose: Pose,
        *,
        dx: float = 0.0,
        dy: float = 0.0,
        dyaw: float = 0.0,
    ) -> bool:
        self.skids.append((entity, current_pose, dx, dy, dyaw))
        return True


def test_environment_spawns_and_removes_on_window() -> None:
    """Obstacles spawn once on window entry, appear in active_map_shapes, and remove on exit."""
    with pytest.raises(FrozenInstanceError):
        ObstacleChaosSpec(
            name="crate",
            pose=Pose(1.0, 2.0),
            size_xyz=(0.5, 0.6, 1.0),
        ).name = "other"  # type: ignore[misc]

    bridge = _RecordingBridge()
    engine = ChaosEngine(seed=10, epoch_s=100.0)
    spec = ObstacleChaosSpec(
        name="crate_a",
        pose=Pose(x=2.0, y=-1.5, z=0.5, yaw=0.4),
        size_xyz=(0.8, 0.4, 1.0),
        static=True,
        window=SimWindow(start_s=2.0, end_s=5.0, relative=True),
    )
    ctrl = EnvironmentChaosController(bridge, obstacles=[spec], engine=engine)

    # Before window: not spawned, no active shapes
    assert ctrl.tick(101.5) == []
    assert bridge.spawned == []
    assert ctrl.active_map_shapes() == []

    # Enter window: spawns once and shows up in active_map_shapes
    actions_enter = ctrl.tick(102.0)
    assert len(actions_enter) == 1
    assert len(bridge.spawned) == 1
    assert bridge.spawned[0] == ("crate_a", spec.pose, (0.8, 0.4, 1.0), True)

    shapes = ctrl.active_map_shapes()
    assert len(shapes) == 1
    assert shapes[0].name == "crate_a"
    assert shapes[0].kind == "box"
    assert shapes[0].x == 2.0
    assert shapes[0].y == -1.5
    assert shapes[0].yaw == 0.4
    assert shapes[0].width == 0.8
    assert shapes[0].depth == 0.4
    assert shapes[0].is_floor is False
    assert shapes[0].is_static is True

    # Subsequent tick inside window does not re-spawn
    assert ctrl.tick(104.0) == []
    assert len(bridge.spawned) == 1

    # Exit window: removes once and clears active_map_shapes
    actions_exit = ctrl.tick(105.5)
    assert len(actions_exit) == 1
    assert bridge.removed == ["crate_a"]
    assert ctrl.active_map_shapes() == []

    # Subsequent ticks & cleanup do not re-remove
    assert ctrl.tick(107.0) == []
    ctrl.cleanup()
    assert bridge.removed == ["crate_a"]


def test_environment_cleanup_on_exception() -> None:
    """Context manager removes every still-spawned obstacle when an exception is raised."""
    bridge = _RecordingBridge()
    specs = [
        ObstacleChaosSpec(
            name="block_1",
            pose=Pose(0.0, 0.0),
            size_xyz=(1.0, 1.0, 1.0),
            window=SimWindow(1.0, 10.0),
        ),
        ObstacleChaosSpec(
            name="block_2",
            pose=Pose(3.0, 0.0),
            size_xyz=(1.0, 1.0, 1.0),
            window=SimWindow(1.0, 10.0),
        ),
    ]

    with (
        pytest.raises(RuntimeError, match="sim crashed"),
        EnvironmentChaosController(bridge, obstacles=specs) as ctrl,
    ):
        ctrl.tick(2.0)
        assert len(ctrl.active_map_shapes()) == 2
        raise RuntimeError("sim crashed")

    assert bridge.removed == ["block_1", "block_2"]
    assert ctrl.active_map_shapes() == []


def test_environment_wrench_and_skid_fire_once() -> None:
    """Wrench and skid specs fire once when sim_time_s >= trigger_abs and invoke on_skid."""
    bridge = _RecordingBridge()
    engine = ChaosEngine(seed=7, epoch_s=10.0)
    skid_callbacks: list[tuple[str, Pose]] = []

    wrench = WrenchChaosSpec(
        entity="rover_01",
        force_xyz=(10.0, 0.0, 0.0),
        torque_xyz=(0.0, 0.0, 2.5),
        trigger_s=3.0,
        relative=True,
    )
    skid = SkidChaosSpec(
        entity="rover_01",
        dx=0.25,
        dy=-0.15,
        dyaw=0.5,
        trigger_s=15.0,
        relative=False,
    )
    poses = {"rover_01": Pose(x=1.0, y=2.0, z=0.05, yaw=0.1)}

    ctrl = EnvironmentChaosController(
        bridge,
        wrenches=[wrench],
        skids=[skid],
        pose_lookup=poses.get,
        on_skid=lambda entity, new_pose: skid_callbacks.append((entity, new_pose)),
        engine=engine,
    )

    # Before relative wrench trigger (10.0 + 3.0 = 13.0)
    assert ctrl.tick(12.5) == []
    assert bridge.wrenches == []
    assert bridge.skids == []

    # Wrench fires once at 13.0
    actions_wrench = ctrl.tick(13.0)
    assert len(actions_wrench) == 1
    assert bridge.wrenches == [("rover_01", (10.0, 0.0, 0.0), (0.0, 0.0, 2.5))]
    assert bridge.skids == []

    # Does not re-fire before skid trigger (absolute 15.0)
    assert ctrl.tick(14.5) == []
    assert len(bridge.wrenches) == 1

    # Skid fires once at 15.0 and invokes on_skid with displaced pose
    actions_skid = ctrl.tick(15.0)
    assert len(actions_skid) == 1
    assert bridge.skids == [("rover_01", poses["rover_01"], 0.25, -0.15, 0.5)]
    expected_new_pose = Pose(x=1.25, y=1.85, z=0.05, yaw=0.6)
    assert skid_callbacks == [("rover_01", expected_new_pose)]

    # Later ticks do not re-fire either wrench or skid
    assert ctrl.tick(20.0) == []
    assert len(bridge.wrenches) == 1
    assert len(bridge.skids) == 1
    assert engine.stats.events_fired == 2


def test_environment_skid_skips_when_pose_missing() -> None:
    """Skid faults skip gracefully when pose_lookup is absent or returns None."""
    bridge = _RecordingBridge()
    skid_callbacks: list[tuple[str, Pose]] = []
    skid = SkidChaosSpec(entity="ghost_bot", dx=0.5, trigger_s=1.0, relative=False)

    ctrl_no_lookup = EnvironmentChaosController(
        bridge,
        skids=[skid],
        pose_lookup=None,
        on_skid=lambda e, p: skid_callbacks.append((e, p)),
    )
    assert ctrl_no_lookup.tick(2.0) == []

    ctrl_none_pose = EnvironmentChaosController(
        bridge,
        skids=[skid],
        pose_lookup=lambda _entity: None,
        on_skid=lambda e, p: skid_callbacks.append((e, p)),
    )
    assert ctrl_none_pose.tick(2.0) == []
    assert bridge.skids == []
    assert skid_callbacks == []
