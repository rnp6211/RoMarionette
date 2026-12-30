"""Lazy multi-topic ROS 2 chaos relay and background-spun relay manager."""

from __future__ import annotations

import importlib
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any

from romarionette.core.sim.chaos.engine import ChaosEngine
from romarionette.core.sim.chaos.network import ChaosRelayQueue, NetworkFaultConfig

if TYPE_CHECKING:
    from typing import Self

_RELAY_SEQ = 0
_RELAY_SEQ_LOCK = threading.Lock()


def _next_relay_seq() -> int:
    global _RELAY_SEQ
    with _RELAY_SEQ_LOCK:
        _RELAY_SEQ += 1
        return _RELAY_SEQ


def _import_rclpy() -> tuple[Any, Any]:
    try:
        import rclpy
        from rosgraph_msgs.msg import Clock
    except ImportError as exc:
        raise RuntimeError(
            "Ros2ChaosRelay requires rclpy and rosgraph_msgs inside a ROS 2 environment."
        ) from exc
    return rclpy, Clock


def _create_node(rclpy: Any, node_name: str) -> Any:
    if not rclpy.ok():
        rclpy.init()
    if hasattr(rclpy, "create_node"):
        return rclpy.create_node(node_name)
    from rclpy.node import Node

    return Node(node_name)


def _resolve_sub_qos() -> Any:
    try:
        from rclpy.qos import qos_profile_sensor_data
    except ImportError:
        return 10
    return qos_profile_sensor_data


def _clock_msg_to_sec(clk: Any) -> float:
    return float(clk.clock.sec) + float(clk.clock.nanosec) * 1e-9


@dataclass(frozen=True, slots=True)
class TopicRelaySpec:
    """Declarative configuration for a single ROS 2 chaos topic relay."""

    input_topic: str
    output_topic: str
    msg_type: str | type[Any]
    network: NetworkFaultConfig | None = None
    payload_mutator: Callable[[Any, float], Any | None] | None = None
    fault_id: str | None = None


def resolve_ros_msg_type(msg_type: str | type[Any]) -> type[Any]:
    """Resolve a ``'pkg/msg/Name'`` string or pass through an existing message class."""
    if not isinstance(msg_type, str):
        return msg_type

    parts = msg_type.split("/")
    if (
        len(parts) != 3
        or parts[1] != "msg"
        or not parts[0].isidentifier()
        or not parts[2].isidentifier()
    ):
        raise ValueError(f"Malformed ROS 2 message type {msg_type!r}; expected 'pkg/msg/Name'.")

    pkg, _kind, name = parts
    module_name = f"{pkg}.msg"
    try:
        mod = importlib.import_module(module_name)
    except ImportError as exc:
        raise RuntimeError(
            f"ROS 2 message package {module_name!r} is unavailable (requires rclpy / ROS 2): "
            f"{msg_type!r}."
        ) from exc

    try:
        resolved = getattr(mod, name)
    except AttributeError as exc:
        raise RuntimeError(
            f"ROS 2 message {name!r} not found in package {module_name!r} "
            f"(requires rclpy / ROS 2): {msg_type!r}."
        ) from exc
    return resolved


class Ros2ChaosRelay:
    """Lazy ``rclpy`` + ``/clock`` sim-time topic relay with optional payload mutator."""

    def __init__(
        self,
        spec: TopicRelaySpec,
        *,
        publish_fn: Callable[[Any], None] | None = None,
        engine: ChaosEngine | None = None,
    ) -> None:
        self.spec = spec
        self.input_topic = spec.input_topic
        self.output_topic = spec.output_topic
        self.msg_type = spec.msg_type
        network = spec.network if spec.network is not None else NetworkFaultConfig()
        self._engine = engine if engine is not None else ChaosEngine(seed=network.seed)
        fault_id = (
            spec.fault_id
            if spec.fault_id is not None
            else f"relay:{spec.input_topic}->{spec.output_topic}"
        )
        self._fault_id = fault_id
        self.queue = ChaosRelayQueue(network, engine=self._engine, fault_id=fault_id)
        self._publish_fn = publish_fn
        self._last_sim_time_s = float(self._engine.epoch_s)
        self._had_drop = False
        self._node: Any = None
        self._node_name: str | None = None
        self._lock = threading.Lock()

    @property
    def engine(self) -> ChaosEngine:
        """Return the ``ChaosEngine`` coordinating this relay."""
        return self._engine

    @property
    def node_name(self) -> str | None:
        """Return the ROS 2 node name created by ``start()``, if started."""
        return self._node_name

    def on_message(self, msg: Any, *, sim_time_s: float | None = None) -> list[float]:
        """Apply optional payload mutator, then enqueue in the sim-time network relay queue."""
        with self._lock:
            stamp = self._last_sim_time_s if sim_time_s is None else float(sim_time_s)
            payload = msg
            if self.spec.payload_mutator is not None:
                payload = self.spec.payload_mutator(payload, stamp)
                if payload is None:
                    self._engine.record(
                        stamp,
                        "relay",
                        self._fault_id,
                        "relay_drop",
                        {"topic": self.spec.output_topic},
                    )
                    self._engine.bump("relay_messages_dropped")
                    return []
                prev_mut = self._engine.stats.counts.get("relay_messages_mutated", 0)
                if prev_mut == 0 or (prev_mut + 1) % 20 == 0:
                    self._engine.record(
                        stamp,
                        "relay",
                        self._fault_id,
                        "relay_mutate",
                        {"topic": self.spec.output_topic, "count": prev_mut + 1},
                    )
                self._engine.bump("relay_messages_mutated")
            deliveries = self.queue.enqueue(stamp, payload)
            if not deliveries:
                if not self._had_drop:
                    self._engine.record(
                        stamp,
                        "relay",
                        self._fault_id,
                        "relay_drop",
                        {"topic": self.spec.output_topic},
                    )
                self._had_drop = True
            return deliveries

    def on_clock(self, sim_time_s: float) -> list[Any]:
        """Advance observed sim-time and publish any messages due for delivery."""
        with self._lock:
            self._last_sim_time_s = float(sim_time_s)
            ready = self.queue.pop_ready(self._last_sim_time_s)
            if ready and self._had_drop:
                self._had_drop = False
                self._engine.record(
                    self._last_sim_time_s,
                    "relay",
                    self._fault_id,
                    "relay_restored",
                    {"topic": self.spec.output_topic},
                )
                self._engine.bump("relay_links_restored")
            publish_fn = self._publish_fn
        if publish_fn is not None:
            for msg in ready:
                publish_fn(msg)
        return ready

    def attach_to_node(
        self,
        node: Any,
        msg_cls: Any,
        *,
        subscribe_clock: bool = True,
        clock_cls: Any = None,
        sub_qos: Any = 10,
    ) -> None:
        """Wire this relay's publisher and subscriptions onto an existing ROS 2 node."""
        pub = node.create_publisher(msg_cls, self.spec.output_topic, 10)
        self._publish_fn = pub.publish
        if subscribe_clock and clock_cls is not None:
            node.create_subscription(
                clock_cls,
                "/clock",
                lambda clk: self.on_clock(_clock_msg_to_sec(clk)),
                sub_qos,
            )
        node.create_subscription(
            msg_cls,
            self.spec.input_topic,
            lambda msg: self.on_message(msg),
            sub_qos,
        )

    def start(self) -> None:
        """Initialize the lazy ``rclpy`` relay node (raises ``RuntimeError`` if unavailable)."""
        if self._node is not None:
            return
        rclpy, Clock = _import_rclpy()
        msg_cls = resolve_ros_msg_type(self.spec.msg_type)
        node_name = f"marionette_chaos_relay_{os.getpid()}_{_next_relay_seq()}"
        node = _create_node(rclpy, node_name)
        self.attach_to_node(
            node,
            msg_cls,
            subscribe_clock=True,
            clock_cls=Clock,
            sub_qos=_resolve_sub_qos(),
        )
        self._node = node
        self._node_name = node_name

    def close(self) -> None:
        """Destroy the ROS 2 node if active."""
        if self._node is not None:
            self._node.destroy_node()
            self._node = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()


class Ros2ChaosRelayManager:
    """Multi-topic ROS 2 chaos relay manager spinning on a dedicated background thread."""

    def __init__(
        self,
        specs: Sequence[TopicRelaySpec],
        *,
        engine: ChaosEngine | None = None,
    ) -> None:
        self._engine = engine if engine is not None else ChaosEngine()
        self._relays: tuple[Ros2ChaosRelay, ...] = tuple(
            Ros2ChaosRelay(spec, engine=self._engine) for spec in specs
        )
        self._rclpy: Any = None
        self._executor: Any = None
        self._node: Any = None
        self._node_name: str | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def engine(self) -> ChaosEngine:
        """Return the shared ``ChaosEngine`` for all managed relays."""
        return self._engine

    @property
    def relays(self) -> tuple[Ros2ChaosRelay, ...]:
        """Return the managed ``Ros2ChaosRelay`` instances."""
        return self._relays

    @property
    def node_name(self) -> str | None:
        """Return the ROS 2 manager node name once started."""
        return self._node_name

    def _on_clock(self, clk: Any) -> None:
        sim_time_s = _clock_msg_to_sec(clk)
        for relay in self._relays:
            relay.on_clock(sim_time_s)

    def _spin_loop(self) -> None:
        while not self._stop_event.is_set():
            rclpy = self._rclpy
            executor = self._executor
            node = self._node
            if rclpy is None or node is None:
                break
            try:
                if not rclpy.ok():
                    break
                if executor is not None:
                    executor.spin_once(timeout_sec=0.01)
                else:
                    rclpy.spin_once(node, timeout_sec=0.01)
            except RuntimeError:
                if self._stop_event.is_set():
                    break
                raise

    def start(self) -> None:
        """Start the single ROS 2 manager node on its own dedicated executor thread."""
        if self._node is not None:
            return
        rclpy, Clock = _import_rclpy()
        resolved_types = [resolve_ros_msg_type(r.spec.msg_type) for r in self._relays]
        node_name = f"marionette_chaos_relay_mgr_{os.getpid()}_{_next_relay_seq()}"
        node = _create_node(rclpy, node_name)
        sub_qos = _resolve_sub_qos()

        node.create_subscription(Clock, "/clock", self._on_clock, sub_qos)
        for relay, msg_cls in zip(self._relays, resolved_types):
            relay.attach_to_node(node, msg_cls, subscribe_clock=False, sub_qos=sub_qos)

        executor: Any = None
        try:
            from rclpy.executors import SingleThreadedExecutor

            executor = SingleThreadedExecutor()
            executor.add_node(node)
        except ImportError:
            executor = None

        self._rclpy = rclpy
        self._executor = executor
        self._node = node
        self._node_name = node_name
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._spin_loop,
            name=f"{node_name}_spin",
            daemon=True,
        )
        self._thread.start()

    def spin_once(self, timeout_s: float = 0.01) -> None:
        """Pump one ``spin_once`` cycle on the manager node's dedicated executor."""
        if self._executor is not None:
            self._executor.spin_once(timeout_sec=timeout_s)
        elif self._node is not None and self._rclpy is not None:
            self._rclpy.spin_once(self._node, timeout_sec=timeout_s)

    def close(self) -> None:
        """Stop the background spin thread, join it, and destroy executor and ROS 2 node."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._executor is not None:
            if self._node is not None:
                self._executor.remove_node(self._node)
            self._executor.shutdown()
            self._executor = None
        if self._node is not None:
            self._node.destroy_node()
            self._node = None
        self._rclpy = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
