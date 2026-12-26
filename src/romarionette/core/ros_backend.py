"""Lazy ROS 2 ``SimBackend`` implementation driven directly by ``MarionetteConfig``."""

from __future__ import annotations

import math
import time
from typing import Any

from romarionette.core.schema import MarionetteConfig
from romarionette.core.sim_bridge import Pose, SimBridgeClient


class Ros2SimBackend:
    """``SimBackend`` backed by live ROS 2 topics (``rclpy`` imported lazily)."""

    def __init__(
        self,
        config: MarionetteConfig,
        *,
        domain_id: int | None = None,
        bridge: SimBridgeClient | None = None,
    ) -> None:
        try:
            import rclpy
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
        self._node = Node(f"marionette_backend_{os.getpid()}")
        self._bridge = bridge or SimBridgeClient(
            config.simulation.world_name,
            ros_distro=config.target.ros_distro,
        )
        self._sim_t: float = 0.0
        self._epoch_sim_t: float = 0.0
        self._last_rx: dict[str, float] = {}
        self._counts: dict[str, int] = {}
        self._rtf_samples: list[float] = []
        self._prev_clock: tuple[float, float] | None = None
        self._poses: dict[str, Pose] = {}

        self._node.create_subscription(Clock, "/clock", self._on_clock, qos_profile_sensor_data)
        self._readiness_topics = tuple(config.readiness.topics)

    def _on_clock(self, msg: Any) -> None:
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

    def spin_once(self, timeout_s: float = 0.05) -> None:
        self._rclpy.spin_once(self._node, timeout_sec=timeout_s)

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
            return
        for topic in topics:
            self._last_rx.pop(topic, None)
            self._counts.pop(topic, None)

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

    def close(self) -> None:
        self._node.destroy_node()


__all__ = ["Ros2SimBackend"]
