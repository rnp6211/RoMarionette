"""Pure-Python deterministic sim-time chaos proxy for latency, jitter, and packet drops."""

from __future__ import annotations

import heapq
import math
import random
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ChaosConfig:
    """Configuration for deterministic network/topic fault injection in sim-time."""

    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    drop_rate: float = 0.0
    seed: int = 42


class ChaosProxy:
    """Deterministic sim-time packet delay and drop proxy backed by ``random.Random``."""

    def __init__(self, config: ChaosConfig) -> None:
        if not (0.0 <= config.drop_rate <= 1.0):
            raise ValueError(f"drop_rate must be in [0.0, 1.0], got {config.drop_rate!r}")
        if not math.isfinite(config.latency_ms) or config.latency_ms < 0.0:
            raise ValueError(
                f"latency_ms must be finite and non-negative, got {config.latency_ms!r}"
            )
        if not math.isfinite(config.jitter_ms) or config.jitter_ms < 0.0:
            raise ValueError(f"jitter_ms must be finite and non-negative, got {config.jitter_ms!r}")

        self._config = config
        self._rng = random.Random(config.seed)

    @property
    def config(self) -> ChaosConfig:
        """Return the immutable chaos configuration."""
        return self._config

    def apply(self, sim_time_s: float) -> float | None:
        """Return delayed delivery timestamp in sim-time seconds, or ``None`` if dropped."""
        if self._rng.random() < self._config.drop_rate:
            return None

        jitter = self._rng.uniform(-self._config.jitter_ms, self._config.jitter_ms)
        delay_ms = max(0.0, self._config.latency_ms + jitter)
        return sim_time_s + delay_ms / 1000.0


class ChaosRelayQueue:
    """Deterministic sim-time priority queue wrapping ``ChaosProxy`` for topic relay."""

    def __init__(self, config: ChaosConfig) -> None:
        self._proxy = ChaosProxy(config)
        self._queue: list[tuple[float, int, Any]] = []
        self._seq = 0

    def enqueue(self, sim_time_s: float, msg: Any) -> float | None:
        """Apply chaos policy to ``msg``; return scheduled delivery time or ``None`` if dropped."""
        deliver_at = self._proxy.apply(sim_time_s)
        if deliver_at is None:
            return None
        self._seq += 1
        heapq.heappush(self._queue, (deliver_at, self._seq, msg))
        return deliver_at

    def pop_ready(self, now_sim_s: float) -> list[Any]:
        """Return all messages scheduled for delivery at or before ``now_sim_s``."""
        ready: list[Any] = []
        while self._queue and self._queue[0][0] <= now_sim_s:
            _ts, _seq, msg = heapq.heappop(self._queue)
            ready.append(msg)
        return ready


class Ros2ChaosRelay:
    """Lazy ``rclpy`` + ``/clock`` sim-time topic relay wrapping ``ChaosRelayQueue``."""

    def __init__(
        self,
        input_topic: str,
        output_topic: str,
        msg_type: Any,
        config: ChaosConfig,
        *,
        publish_fn: Any | None = None,
    ) -> None:
        self.input_topic = input_topic
        self.output_topic = output_topic
        self.msg_type = msg_type
        self.queue = ChaosRelayQueue(config)
        self._publish_fn = publish_fn
        self._last_sim_time_s = 0.0
        self._node: Any = None

    def on_message(self, msg: Any, *, sim_time_s: float | None = None) -> float | None:
        """Enqueue an incoming message using ``sim_time_s`` (or last observed ``/clock``)."""
        stamp = self._last_sim_time_s if sim_time_s is None else float(sim_time_s)
        return self.queue.enqueue(stamp, msg)

    def on_clock(self, sim_time_s: float) -> list[Any]:
        """Advance observed sim-time and publish any messages due for delivery."""
        self._last_sim_time_s = float(sim_time_s)
        ready = self.queue.pop_ready(self._last_sim_time_s)
        if self._publish_fn is not None:
            for msg in ready:
                self._publish_fn(msg)
        return ready

    def start(self) -> None:
        """Initialize the lazy ``rclpy`` relay node (raises ``RuntimeError`` if unavailable)."""
        try:
            import rclpy
            from rosgraph_msgs.msg import Clock
        except ImportError as exc:
            raise RuntimeError(
                "Ros2ChaosRelay requires rclpy and rosgraph_msgs inside a ROS 2 environment."
            ) from exc

        if not rclpy.ok():
            rclpy.init()
        node = rclpy.create_node("marionette_chaos_relay")
        pub = node.create_publisher(self.msg_type, self.output_topic, 10)
        self._publish_fn = pub.publish
        node.create_subscription(
            Clock,
            "/clock",
            lambda clk: self.on_clock(float(clk.clock.sec) + float(clk.clock.nanosec) * 1e-9),
            10,
        )
        node.create_subscription(
            self.msg_type,
            self.input_topic,
            lambda msg: self.on_message(msg),
            10,
        )
        self._node = node

    def close(self) -> None:
        if self._node is not None:
            self._node.destroy_node()
            self._node = None
