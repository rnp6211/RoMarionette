"""Zero-overhead ROS topic throttling helpers for the optional on-robot agent."""

from __future__ import annotations

import math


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
