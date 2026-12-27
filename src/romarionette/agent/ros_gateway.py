"""Zero-overhead ROS topic throttling helpers for the optional on-robot agent."""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any

BLOCKED_RAW_MSG_TYPES: frozenset[str] = frozenset(
    {
        "sensor_msgs/msg/Image",
        "sensor_msgs/msg/PointCloud2",
        "sensor_msgs/Image",
        "sensor_msgs/PointCloud2",
    }
)
MAX_TOPIC_OBSERVATION_HZ = 15.0


class TopicObservationRegistry:
    """Read-only, allowlisted, throttled multi-topic subscription registry."""

    def __init__(self, allowlist: dict[str, str] | None = None) -> None:
        self._allowlist: dict[str, str] = dict(allowlist or {})
        self._subscribers: dict[str, set[str]] = {}
        self._throttles: dict[str, TopicThrottle] = {}
        self._latest: dict[str, dict[str, Any]] = {}

    @property
    def allowlist(self) -> dict[str, str]:
        """Return a copy of the configured topic allowlist mapping."""
        return dict(self._allowlist)

    def is_blocked(self, topic: str) -> bool:
        """Return True if the topic's declared message type is a raw high-bandwidth stream."""
        msg_type = self._allowlist.get(topic, "")
        return msg_type in BLOCKED_RAW_MSG_TYPES

    def list_topics(self) -> list[dict[str, object]]:
        """Return allowlisted topics with block status, subscriber count, and cache state."""
        return [
            {
                "topic": topic,
                "msg_type": msg_type,
                "blocked": msg_type in BLOCKED_RAW_MSG_TYPES,
                "subscribers": self.subscriber_count(topic),
                "has_sample": topic in self._latest,
            }
            for topic, msg_type in sorted(self._allowlist.items())
        ]

    def subscriber_count(self, topic: str) -> int:
        return len(self._subscribers.get(topic, ()))

    def subscribe(self, operator_id: str, topic: str, *, max_hz: float = 10.0) -> dict[str, Any]:
        """Subscribe ``operator_id`` to an allowlisted non-raw topic."""
        if topic not in self._allowlist:
            raise PermissionError(f"Topic {topic!r} is not in the agent allowlist.")
        if self.is_blocked(topic):
            raise PermissionError(
                f"Raw high-bandwidth sensor stream {topic!r} ({self._allowlist[topic]}) is "
                "blocked on the control-plane WebSocket; use /vision/preview.svg or ROS 2 DDS."
            )
        capped_hz = min(max(float(max_hz), 0.1), MAX_TOPIC_OBSERVATION_HZ)
        self._subscribers.setdefault(topic, set()).add(operator_id)
        existing = self._throttles.get(topic)
        if existing is None or capped_hz > existing.max_hz:
            self._throttles[topic] = TopicThrottle(max_hz=capped_hz)
        return {"topic": topic, "max_hz": capped_hz, "subscribers": self.subscriber_count(topic)}

    def unsubscribe(self, operator_id: str, topic: str) -> None:
        subs = self._subscribers.get(topic)
        if subs is None:
            return
        subs.discard(operator_id)
        if not subs:
            self._subscribers.pop(topic, None)
            self._throttles.pop(topic, None)

    def unsubscribe_all(self, operator_id: str) -> None:
        for topic in list(self._subscribers):
            self.unsubscribe(operator_id, topic)

    def record_sample(self, topic: str, sim_time_s: float, payload: dict[str, Any]) -> bool:
        """Cache a sample if ``topic`` has subscribers and its throttle permits."""
        throttle = self._throttles.get(topic)
        if throttle is None:
            return False
        if not throttle.should_forward(sim_time_s, self.subscriber_count(topic)):
            return False
        self._latest[topic] = {"sim_time_s": float(sim_time_s), "payload": dict(payload)}
        return True

    def get_latest(self, topic: str) -> dict[str, Any] | None:
        sample = self._latest.get(topic)
        return dict(sample) if sample is not None else None


class TopicThrottle:
    """Rate-limit topic forwarding by simulation time and active subscriber count."""

    def __init__(self, max_hz: float = 10.0) -> None:
        if max_hz <= 0:
            raise ValueError("max_hz must be positive.")
        self.max_hz = float(max_hz)
        self._min_interval_s = 1.0 / self.max_hz
        self._last_forwarded_s: float | None = None

    @property
    def min_interval_s(self) -> float:
        """Return the minimum simulation-time interval between forwarded messages."""
        return self._min_interval_s

    def should_forward(self, sim_time_s: float, subscriber_count: int) -> bool:
        """Return ``True`` when at least one subscriber exists and rate limit permits."""
        if subscriber_count <= 0:
            return False

        if self._last_forwarded_s is None:
            self._last_forwarded_s = sim_time_s
            return True

        elapsed = sim_time_s - self._last_forwarded_s
        if elapsed >= self._min_interval_s or math.isclose(
            elapsed, self._min_interval_s, rel_tol=1e-9, abs_tol=1e-12
        ):
            self._last_forwarded_s = sim_time_s
            return True

        return False


class Ros2AgentGateway:
    """Lazy ROS 2 topic bridge forwarding throttled telemetry and publishing ``/cmd_vel``."""

    def __init__(self, *, max_hz: float = 10.0) -> None:
        self.throttle = TopicThrottle(max_hz=max_hz)
        self._latest_odom: dict[str, float] | None = None
        self._cmd_vel_pub = None

    def on_odom(
        self,
        sim_time_s: float,
        subscriber_count: int,
        odom: dict[str, float],
    ) -> dict[str, float] | None:
        """Accept an odom reading and return it only if ``TopicThrottle`` permits forwarding."""
        if not self.throttle.should_forward(sim_time_s, subscriber_count):
            return None
        self._latest_odom = dict(odom)
        return dict(odom)

    def latest_odom(self) -> dict[str, float] | None:
        """Return the most recently forwarded odom snapshot, if any."""
        return dict(self._latest_odom) if self._latest_odom is not None else None

    def bind_cmd_vel_publisher(self, publisher: object) -> None:
        """Attach a ROS 2 publisher (or mock) accepting ``Twist`` messages."""
        self._cmd_vel_pub = publisher

    def publish_cmd_vel(self, vx: float, wz: float, *, twist_factory: object | None = None) -> bool:
        """Publish a planar velocity command to the bound ROS 2 publisher if attached."""
        if self._cmd_vel_pub is None:
            return False
        if callable(twist_factory):
            msg = twist_factory()
            msg.linear.x = float(vx)
            msg.angular.z = float(wz)
        else:
            msg = {"linear_x": float(vx), "angular_z": float(wz)}
        self._cmd_vel_pub.publish(msg)
        return True


class LiveRos2AgentGateway(Ros2AgentGateway):
    """Live ``rclpy`` gateway bridging Gazebo/ROS 2 ``/odom`` and ``/cmd_vel`` in a daemon thread."""

    def __init__(
        self,
        *,
        odom_topic: str = "/odom",
        cmd_vel_topic: str = "/cmd_vel",
        max_hz: float = 10.0,
    ) -> None:
        super().__init__(max_hz=max_hz)
        import rclpy
        from geometry_msgs.msg import Twist
        from nav_msgs.msg import Odometry
        from rclpy.node import Node
        from rclpy.qos import qos_profile_sensor_data

        if not rclpy.ok():
            rclpy.init()
        self._rclpy = rclpy
        self._twist_cls = Twist
        self._node = Node(f"marionette_agent_gateway_{os.getpid()}")
        self._cmd_vel_pub = self._node.create_publisher(Twist, cmd_vel_topic, 10)
        self._node.create_subscription(
            Odometry, odom_topic, self._on_ros_odom, qos_profile_sensor_data
        )
        self._latest_odom = {"x": 0.0, "y": 0.0, "yaw": 0.0}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._spin_loop, daemon=True)
        self._thread.start()

    @staticmethod
    def _yaw_from_quat(q: Any) -> float:
        return math.atan2(
            2.0 * (q.w * q.z + q.x * q.y),
            1.0 - 2.0 * (q.y * q.y + q.z * q.z),
        )

    def _on_ros_odom(self, msg: Any) -> None:
        pos = msg.pose.pose.position
        ori = msg.pose.pose.orientation
        self._latest_odom = {
            "x": round(float(pos.x), 4),
            "y": round(float(pos.y), 4),
            "yaw": round(self._yaw_from_quat(ori), 4),
        }

    def _spin_loop(self) -> None:
        while not self._stop.is_set() and self._rclpy.ok():
            self._rclpy.spin_once(self._node, timeout_sec=0.05)
            time.sleep(0.01)

    def publish_cmd_vel(self, vx: float, wz: float, *, twist_factory: object | None = None) -> bool:
        return super().publish_cmd_vel(vx, wz, twist_factory=twist_factory or self._twist_cls)

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=1.0)
        self._node.destroy_node()
