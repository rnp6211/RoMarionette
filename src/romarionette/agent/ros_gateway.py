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
