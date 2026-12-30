"""Pytest fixtures for warehouse_fleet_sample providing an offline black-box SimBackend.

NOTE: This offline backend runs the simulated robot controller inside ``spin_once(dt)``
so fast Python CI can execute the exact same black-box Tier 2 tests without Gazebo.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from dock_control.mission_controller import DockMissionController


class WarehouseSimBackend(FakeSimBackend):
    """Offline SimBackend stepping ``DockMissionController`` internally on ``spin_once``."""

    def __init__(self) -> None:
        super().__init__(
            sim_t=0.0,
            dt=0.1,
            poses={
                "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
                "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
            },
            topic_ages={"/odom": 0.0, "/vision/beacons": 0.0},
        )
        self.topic_hz = {"/odom": 20.0, "/vision/beacons": 15.0}
        self.tfs = {("odom", "base_link")}
        self.logs: list[str] = ["INFO: warehouse_sim offline backend ready"]
        self._ctrl = DockMissionController(target_xy=(1.0, 0.0), arrival_tol_m=0.03)
        self._ctrl.start()
        self._cmd_zeroed = False
        self._alpha_cmd: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def set_entity_pose(self, entity: str, pose: Pose) -> bool:
        ok = super().set_entity_pose(entity, pose)
        if entity == "rover_beta":
            self._ctrl = DockMissionController(target_xy=(1.0, 0.0), arrival_tol_m=0.03)
            self._ctrl.pose = (pose.x, pose.y, pose.yaw)
            self._ctrl.start()
            self._cmd_zeroed = False
        elif entity == "rover_alpha":
            self._alpha_cmd = (0.0, 0.0, 0.0)
        return ok

    def publish_cmd_vel(
        self, vx: float, vy: float = 0.0, wz: float = 0.0, *, topic: str | None = None
    ) -> bool:
        if topic == "/rover_alpha/cmd_vel":
            self._alpha_cmd = (float(vx), float(vy), float(wz))
            return super().publish_cmd_vel(vx, vy, wz, topic=topic)
        if topic == "/rover_alpha/cmd_vel_raw":
            scaled_vx = min(0.25, float(vx) * 0.5)
            biased_wz = float(wz) + 0.3 * scaled_vx
            self._alpha_cmd = (scaled_vx, float(vy), biased_wz)
            return super().publish_cmd_vel(vx, vy, wz, topic=topic)
        self._cmd_zeroed = vx == 0.0 and vy == 0.0 and wz == 0.0
        return super().publish_cmd_vel(vx, vy, wz, topic=topic)

    def spin_once(self, timeout_s: float = 0.1) -> None:
        super().spin_once(timeout_s)
        if self.paused:
            return
        if not self._cmd_zeroed:
            self._ctrl.step(dt=timeout_s, beacon_visible=True)
        self.poses["rover_beta"] = Pose(
            x=self._ctrl.pose[0],
            y=self._ctrl.pose[1],
            z=0.0,
            yaw=self._ctrl.pose[2],
        )
        avx, avy, awz = self._alpha_cmd
        if avx != 0.0 or avy != 0.0 or awz != 0.0:
            import math

            cur = self.poses.get("rover_alpha", Pose(0.0, 1.0, 0.15, 0.0))
            nyaw = cur.yaw + awz * timeout_s
            self.poses["rover_alpha"] = Pose(
                x=cur.x + (avx * math.cos(cur.yaw) - avy * math.sin(cur.yaw)) * timeout_s,
                y=cur.y + (avx * math.sin(cur.yaw) + avy * math.cos(cur.yaw)) * timeout_s,
                z=cur.z,
                yaw=nyaw,
            )
        self.topic_ages["/odom"] = 0.01
        self.topic_ages["/rover_alpha/odom"] = 0.01
        self.topic_ages["/vision/beacons"] = 0.02


@pytest.fixture
def marionette_topics() -> dict[str, str]:
    """Return SSoT topics from ``examples/warehouse_fleet_sample/marionette.yaml``."""
    from romarionette.core.workspace.schema import load_workspace_config

    return dict(load_workspace_config(_SAMPLE_ROOT / "marionette.yaml").topics)


@pytest.fixture
def marionette_sim(request: pytest.FixtureRequest):
    """Provide ``WarehouseSimBackend`` offline, or defer to live ``Ros2SimBackend`` when requested."""
    import os

    from romarionette.core.workspace.schema import load_workspace_config
    from romarionette.pytest_plugin.plugin import make_pytest_progress_fn, register_sim_helper

    progress_fn = make_pytest_progress_fn(request.config)
    cfg = load_workspace_config(_SAMPLE_ROOT / "marionette.yaml")
    chaos_profile = request.config.getoption("--marionette-chaos", default=None)
    chaos_seed = request.config.getoption("--marionette-chaos-seed", default=None)
    backend_name = (
        (
            request.config.getoption("--marionette-backend", default=None)
            or os.environ.get("MARIONETTE_SIM_BACKEND")
            or "fake"
        )
        .strip()
        .lower()
    )
    if backend_name == "ros2":
        from romarionette.core.sim.ros_backend import Ros2SimBackend

        domain_id = request.config.getoption("--marionette-domain-id", default=None)
        backend = Ros2SimBackend(cfg, domain_id=domain_id)
        helper = MarionetteSimHelper(
            backend,
            progress_fn=progress_fn,
            invariants_config=cfg.testing.invariants,
            config=cfg,
        )
        register_sim_helper(request.node, helper)
        try:
            if chaos_profile:
                with helper.chaos(chaos_profile, seed_override=chaos_seed):
                    yield helper
            else:
                yield helper
        finally:
            backend.close()
        return
    helper = MarionetteSimHelper(
        WarehouseSimBackend(),
        progress_fn=progress_fn,
        invariants_config=cfg.testing.invariants,
        config=cfg,
    )
    register_sim_helper(request.node, helper)
    if chaos_profile:
        with helper.chaos(chaos_profile, seed_override=chaos_seed):
            yield helper
    else:
        yield helper
