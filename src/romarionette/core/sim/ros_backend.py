"""Lazy ROS 2 ``SimBackend`` implementation driven directly by ``MarionetteConfig``."""

from __future__ import annotations

import math
import time
from collections import deque
from typing import Any

from romarionette.core.sim.bridge import Pose, SimBridgeClient
from romarionette.core.workspace.schema import MarionetteConfig

_NODE_SEQ = 0
_ROSOUT_LEVELS: dict[int, str] = {
    10: "DEBUG",
    20: "INFO",
    30: "WARN",
    40: "ERROR",
    50: "FATAL",
}


def _next_node_seq() -> int:
    global _NODE_SEQ
    _NODE_SEQ += 1
    return _NODE_SEQ


class Ros2SimBackend:
    """``SimBackend`` backed by live ROS 2 topics (``rclpy`` imported lazily)."""

    def __init__(
        self,
        config: MarionetteConfig,
        *,
        domain_id: int | None = None,
        bridge: SimBridgeClient | None = None,
        sync_clock_timeout_s: float = 5.0,
    ) -> None:
        try:
            import rclpy
            from geometry_msgs.msg import PointStamped, Twist
            from nav_msgs.msg import Odometry
            from rclpy.node import Node
            from rclpy.qos import qos_profile_sensor_data
            from rosgraph_msgs.msg import Clock
        except ImportError as exc:
            raise RuntimeError(
                "ROS 2 Python packages (rclpy) are not available. "
                "Run inside the ROS 2 environment or Docker '--profile ros' container."
            ) from exc

        import os

        if domain_id is not None:
            os.environ["ROS_DOMAIN_ID"] = str(domain_id)
        if not rclpy.ok():
            rclpy.init()

        self._rclpy = rclpy
        self._node = Node(f"marionette_backend_{os.getpid()}_{_next_node_seq()}")
        self._executor: Any = None
        try:
            from rclpy.executors import SingleThreadedExecutor

            self._executor = SingleThreadedExecutor()
            self._executor.add_node(self._node)
        except ImportError:
            self._executor = None
        self._bridge = bridge or SimBridgeClient(
            config.simulation.world_name,
            ros_distro=config.target.ros_distro,
        )
        self._sim_t: float = 0.0
        self._epoch_sim_t: float = 0.0
        self._cb_seq: int = 0
        self._last_rx: dict[str, float] = {}
        self._counts: dict[str, int] = {}
        self._rtf_samples: list[float] = []
        self._prev_clock: tuple[float, float] | None = None
        self._poses: dict[str, Pose] = {}
        self._pose_history: dict[str, deque[dict[str, float]]] = {}
        self._logs: deque[str] = deque(maxlen=2000)
        self.last_cmd_vel: tuple[float, float, float] | None = None

        self.topics: dict[str, str] = dict(config.topics)
        self._topic_clock = self.topics.get("clock", "/clock")
        self._topic_odom = self.topics.get("odom", "/odom")
        self._topic_alpha_odom = self.topics.get("rover_alpha_odom", "/rover_alpha/odom")
        self._topic_beacons = self.topics.get("beacons", "/vision/beacons")
        self._topic_cmd_vel = self.topics.get("cmd_vel", "/cmd_vel")

        self._twist_cls = Twist
        self._node.create_subscription(
            Clock, self._topic_clock, self._on_clock, qos_profile_sensor_data
        )
        self._node.create_subscription(
            Odometry, self._topic_odom, self._on_odom, qos_profile_sensor_data
        )
        self._node.create_subscription(
            Odometry,
            self._topic_alpha_odom,
            self._on_alpha_odom,
            qos_profile_sensor_data,
        )
        self._node.create_subscription(
            PointStamped,
            self._topic_beacons,
            self._on_beacon,
            qos_profile_sensor_data,
        )
        try:
            from rcl_interfaces.msg import Log as RosLog

            self._node.create_subscription(
                RosLog, "/rosout", self._on_rosout, qos_profile_sensor_data
            )
        except ImportError:
            pass
        self._cmd_vel_pub = self._node.create_publisher(Twist, self._topic_cmd_vel, 10)
        self._cmd_vel_pubs: dict[str, Any] = {self._topic_cmd_vel: self._cmd_vel_pub}
        self._messages: dict[str, tuple[float, Any]] = {}
        self.topic_hz: dict[str, float] = {}
        self._robot_entity = "rover_beta"
        self._readiness_topics = tuple(config.readiness.topics)
        if sync_clock_timeout_s > 0.0:
            self.sync_clock(wall_timeout_s=sync_clock_timeout_s)

    def sync_clock(self, wall_timeout_s: float = 5.0) -> bool:
        """Pump ``rclpy.spin_once`` until at least one ``/clock`` sample arrives."""
        deadline = time.monotonic() + max(0.0, wall_timeout_s)
        while self._counts.get(self._topic_clock, 0) == 0 and time.monotonic() < deadline:
            self._rclpy.spin_once(self._node, timeout_sec=0.05)
        self._epoch_sim_t = self._sim_t
        return self._counts.get(self._topic_clock, 0) > 0

    def _record_odom(self, entity: str, topic: str, msg: Any) -> None:
        self._cb_seq += 1
        pos = msg.pose.pose.position
        ori = msg.pose.pose.orientation
        pose = Pose(x=float(pos.x), y=float(pos.y), z=float(pos.z), yaw=self._yaw_from_quat(ori))
        self._poses[entity] = pose
        hist = self._pose_history.setdefault(entity, deque(maxlen=50))
        hist.append(
            {
                "sim_time": round(self._sim_t, 4),
                "x": round(pose.x, 4),
                "y": round(pose.y, 4),
                "z": round(pose.z, 4),
                "yaw": round(pose.yaw, 4),
            }
        )
        prev = self._last_rx.get(topic)
        self._last_rx[topic] = self._sim_t
        self._counts[topic] = self._counts.get(topic, 0) + 1
        self._messages[topic] = (self._sim_t, pose)
        if prev is not None and self._sim_t > prev:
            self.topic_hz[topic] = 1.0 / (self._sim_t - prev)

    def _on_odom(self, msg: Any) -> None:
        self._record_odom(self._robot_entity, self._topic_odom, msg)

    def _on_alpha_odom(self, msg: Any) -> None:
        self._record_odom("rover_alpha", self._topic_alpha_odom, msg)

    def _on_beacon(self, msg: Any) -> None:
        self._cb_seq += 1
        prev = self._last_rx.get(self._topic_beacons)
        self._last_rx[self._topic_beacons] = self._sim_t
        self._counts[self._topic_beacons] = self._counts.get(self._topic_beacons, 0) + 1
        self._messages[self._topic_beacons] = (self._sim_t, msg.point)
        if prev is not None and self._sim_t > prev:
            self.topic_hz[self._topic_beacons] = 1.0 / (self._sim_t - prev)

    def _on_rosout(self, msg: Any) -> None:
        self._cb_seq += 1
        level = _ROSOUT_LEVELS.get(int(getattr(msg, "level", 20)), "INFO")
        name = str(getattr(msg, "name", "ros"))
        text = str(getattr(msg, "msg", ""))
        self._logs.append(f"[{level}] [{name}]: {text}")

    def pose_history(self) -> dict[str, list[dict[str, float]]]:
        """Return recent pose trajectories per entity."""
        return {k: list(v) for k, v in self._pose_history.items()}

    def all_poses(self) -> dict[str, Pose]:
        """Return a shallow snapshot of all known entity poses."""
        return dict(self._poses)

    def topic_counts(self) -> dict[str, int]:
        """Return a shallow snapshot of observed message counts per topic."""
        return dict(self._counts)

    def publish_cmd_vel(
        self, vx: float, vy: float = 0.0, wz: float = 0.0, *, topic: str | None = None
    ) -> bool:
        target = topic or self._topic_cmd_vel
        pub = self._cmd_vel_pubs.get(target)
        if pub is None:
            pub = self._node.create_publisher(self._twist_cls, target, 10)
            self._cmd_vel_pubs[target] = pub
        cmd = (float(vx), float(vy), float(wz))
        if topic is None or target == self._topic_cmd_vel:
            self.last_cmd_vel = cmd
        twist = self._twist_cls()
        twist.linear.x = cmd[0]
        twist.linear.y = cmd[1]
        twist.angular.z = cmd[2]
        pub.publish(twist)
        return True

    def latest_message(self, topic: str) -> tuple[float, Any] | None:
        return self._messages.get(topic)

    def log_lines(self) -> list[str]:
        return list(self._logs)

    def _on_clock(self, msg: Any) -> None:
        self._cb_seq += 1
        now_wall = time.monotonic()
        now_sim = float(msg.clock.sec) + float(msg.clock.nanosec) * 1e-9
        self._sim_t = now_sim
        self._last_rx["/clock"] = now_sim
        self._counts["/clock"] = self._counts.get("/clock", 0) + 1
        if self._prev_clock is not None:
            dt_sim = now_sim - self._prev_clock[0]
            dt_wall = now_wall - self._prev_clock[1]
            if dt_wall > 0.05 and dt_sim >= 0.0:
                self._rtf_samples.append(dt_sim / dt_wall)
                if len(self._rtf_samples) > 100:
                    self._rtf_samples.pop(0)
        self._prev_clock = (now_sim, now_wall)

    @staticmethod
    def _yaw_from_quat(q: Any) -> float:
        return math.atan2(
            2.0 * (q.w * q.z + q.x * q.y),
            1.0 - 2.0 * (q.y * q.y + q.z * q.z),
        )

    def sim_time(self) -> float:
        return self._sim_t

    def _spin_raw(self, timeout_sec: float) -> None:
        if self._executor is not None:
            self._executor.spin_once(timeout_sec=timeout_sec)
        else:
            self._rclpy.spin_once(self._node, timeout_sec=timeout_sec)

    def drain_callbacks(self, max_callbacks: int = 32) -> int:
        """Drain immediately-ready ROS 2 callbacks up to ``max_callbacks`` to keep poses fresh."""
        drained = 0
        for _ in range(max(0, int(max_callbacks))):
            before = self._cb_seq
            self._spin_raw(0.0)
            if self._cb_seq == before:
                break
            drained += 1
        return drained

    def spin_once(self, timeout_s: float = 0.05) -> None:
        self._spin_raw(timeout_s)
        self.drain_callbacks()

    def topic_age_s(self, topic: str) -> float | None:
        last = self._last_rx.get(topic)
        if last is None or last < self._epoch_sim_t:
            return None
        return max(0.0, self._sim_t - last)

    def topic_message_count(self, topic: str) -> int:
        return self._counts.get(topic, 0)

    def clear_topic_cache(self, topics: list[str] | None = None) -> None:
        self._epoch_sim_t = self._sim_t
        if topics is None:
            self._last_rx.clear()
            self._counts.clear()
            self._poses.clear()
            self._messages.clear()
            return
        for topic in topics:
            self._last_rx.pop(topic, None)
            self._counts.pop(topic, None)
            self._messages.pop(topic, None)

    def pose(self, entity: str) -> Pose | None:
        return self._poses.get(entity)

    def rtf_sample(self) -> float | None:
        if not self._rtf_samples:
            return None
        return sum(self._rtf_samples) / len(self._rtf_samples)

    def pause(self) -> bool:
        return self._bridge.pause()

    def unpause(self) -> bool:
        return self._bridge.unpause()

    def set_entity_pose(self, entity: str, pose: Pose) -> bool:
        return self._bridge.set_entity_pose(entity, pose)

    def tf_available(self, parent: str, child: str) -> bool:
        """Check whether a transform from ``parent`` to ``child`` is available via ``tf2_ros``."""
        tf_buffer = getattr(self, "_tf_buffer", None)
        if tf_buffer is None:
            try:
                import tf2_ros

                tf_buffer = tf2_ros.Buffer()
                tf2_ros.TransformListener(tf_buffer, self._node)
                self._tf_buffer = tf_buffer
            except Exception:  # noqa: BLE001
                return False
        try:
            return bool(tf_buffer.can_transform(parent, child, self._rclpy.time.Time()))
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        if self._executor is not None:
            self._executor.remove_node(self._node)
            self._executor.shutdown()
            self._executor = None
        self._node.destroy_node()


__all__ = ["Ros2SimBackend"]
