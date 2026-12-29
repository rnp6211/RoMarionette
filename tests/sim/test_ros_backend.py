"""Unit tests for lazy Ros2SimBackend."""

from __future__ import annotations

import builtins
import sys
import types
from types import SimpleNamespace

import pytest

from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.ros_backend import Ros2SimBackend
from romarionette.core.workspace.schema import MarionetteConfig, TargetConfig


def _sample_config() -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="demo_bot",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
    )


def _install_fake_rclpy(monkeypatch: pytest.MonkeyPatch, *, initial_clock: float = 8.5):
    created_nodes: list[str] = []
    subscriptions: dict[str, object] = {}

    class FakeNode:
        def __init__(self, name: str) -> None:
            created_nodes.append(name)
            self.name = name

        def create_subscription(self, msg_type, topic: str, cb, qos) -> None:
            subscriptions[topic] = cb

        def create_publisher(self, msg_type, topic: str, qos):
            return SimpleNamespace(publish=lambda _msg: None)

        def destroy_node(self) -> None:
            pass

    def fake_spin_once(_node, timeout_sec: float = 0.05) -> None:
        cb = subscriptions.get("/clock")
        if cb is not None:
            sec = int(initial_clock)
            nanosec = int((initial_clock - sec) * 1e9)
            cb(SimpleNamespace(clock=SimpleNamespace(sec=sec, nanosec=nanosec)))

    rclpy_mod = types.ModuleType("rclpy")
    rclpy_mod.ok = lambda: True  # type: ignore[attr-defined]
    rclpy_mod.init = lambda: None  # type: ignore[attr-defined]
    rclpy_mod.spin_once = fake_spin_once  # type: ignore[attr-defined]

    rclpy_node_mod = types.ModuleType("rclpy.node")
    rclpy_node_mod.Node = FakeNode  # type: ignore[attr-defined]

    rclpy_qos_mod = types.ModuleType("rclpy.qos")
    rclpy_qos_mod.qos_profile_sensor_data = object()  # type: ignore[attr-defined]

    geom_mod = types.ModuleType("geometry_msgs")
    geom_msg_mod = types.ModuleType("geometry_msgs.msg")
    geom_msg_mod.Twist = lambda: SimpleNamespace(  # type: ignore[attr-defined]
        linear=SimpleNamespace(x=0.0, y=0.0),
        angular=SimpleNamespace(z=0.0),
    )
    geom_msg_mod.PointStamped = object  # type: ignore[attr-defined]

    nav_mod = types.ModuleType("nav_msgs")
    nav_msg_mod = types.ModuleType("nav_msgs.msg")
    nav_msg_mod.Odometry = object  # type: ignore[attr-defined]

    rosgraph_mod = types.ModuleType("rosgraph_msgs")
    rosgraph_msg_mod = types.ModuleType("rosgraph_msgs.msg")
    rosgraph_msg_mod.Clock = object  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("rclpy", rclpy_mod),
        ("rclpy.node", rclpy_node_mod),
        ("rclpy.qos", rclpy_qos_mod),
        ("geometry_msgs", geom_mod),
        ("geometry_msgs.msg", geom_msg_mod),
        ("nav_msgs", nav_mod),
        ("nav_msgs.msg", nav_msg_mod),
        ("rosgraph_msgs", rosgraph_mod),
        ("rosgraph_msgs.msg", rosgraph_msg_mod),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    return created_nodes, subscriptions


def _odom_msg(x: float, y: float, z: float = 0.15) -> SimpleNamespace:
    return SimpleNamespace(
        pose=SimpleNamespace(
            pose=SimpleNamespace(
                position=SimpleNamespace(x=x, y=y, z=z),
                orientation=SimpleNamespace(x=0.0, y=0.0, z=0.0, w=1.0),
            )
        )
    )


def test_ros2_backend_raises_clear_error_without_rclpy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "rclpy", raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "rclpy" or name.startswith("rclpy."):
            raise ImportError("No module named 'rclpy'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="rclpy"):
        Ros2SimBackend(_sample_config())


def test_ros2_backend_syncs_clock_unique_names_and_clears_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_nodes, subscriptions = _install_fake_rclpy(monkeypatch, initial_clock=8.5)
    b1 = Ros2SimBackend(_sample_config())
    b2 = Ros2SimBackend(_sample_config())

    assert created_nodes[0] != created_nodes[1]
    assert b1.sim_time() == pytest.approx(8.5)
    assert b2.sim_time() == pytest.approx(8.5)

    subscriptions["/odom"](_odom_msg(1.0, 0.0))  # type: ignore[operator]
    subscriptions["/rover_alpha/odom"](_odom_msg(0.0, 1.0))  # type: ignore[operator]
    subscriptions["/vision/beacons"](  # type: ignore[operator]
        SimpleNamespace(point=SimpleNamespace(x=2.0, y=-1.0, z=0.6))
    )

    assert b2.pose("rover_beta") == Pose(1.0, 0.0, 0.15, 0.0)
    assert b2.pose("rover_alpha") == Pose(0.0, 1.0, 0.15, 0.0)
    assert b2.topic_age_s("/vision/beacons") == 0.0
    assert b2.latest_message("/vision/beacons") is not None

    b2.clear_topic_cache()
    assert b2.pose("rover_beta") is None
    assert b2.pose("rover_alpha") is None
    assert b2.latest_message("/vision/beacons") is None
    assert b2.topic_age_s("/odom") is None
