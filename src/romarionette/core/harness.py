"""Sim-time test harness helpers, offline backend, bag inspection, and session managers."""

from __future__ import annotations

import math
import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict
from types import TracebackType
from typing import Any, Protocol, runtime_checkable

from romarionette.core.recorder import MARKER_TOPIC, RecordedEvent
from romarionette.core.runner import ScenarioSequence
from romarionette.core.sim_bridge import Pose

_DEFAULT_SPIN_DT = 0.05
_SIM_EPS = 1e-12
_MAX_STALLED_SPINS = 1000
_DEFAULT_SHUTDOWN_TIMEOUT_S = 5.0


def _validate_non_negative_finite(value: float, name: str) -> float:
    """Validate that ``value`` is a finite non-negative number and return it as ``float``."""
    if isinstance(value, bool) or not math.isfinite(value) or value < 0.0:
        raise ValueError(f"Invalid {name} {value!r}: must be a finite number >= 0.")
    return float(value)


def _validate_non_empty_str(value: str, name: str) -> str:
    """Validate that ``value`` is a non-empty string."""
    if not value or not value.strip():
        raise ValueError(f"{name} must be a non-empty string.")
    return value


def _validate_domain_id(domain_id: int) -> int:
    """Validate that ``domain_id`` is a non-negative integer."""
    if isinstance(domain_id, bool) or not isinstance(domain_id, int) or domain_id < 0:
        raise ValueError(f"Invalid domain_id {domain_id!r}: must be a non-negative integer.")
    return domain_id


@runtime_checkable
class SimBackend(Protocol):
    """Protocol abstracting a simulation clock, topic freshness, and entity pose backend."""

    def sim_time(self) -> float:
        """Return the current simulation time in seconds."""
        ...

    def spin_once(self, timeout_s: float = 0.05) -> None:
        """Pump simulation callbacks and advance simulation state up to ``timeout_s``."""
        ...

    def topic_age_s(self, topic: str) -> float | None:
        """Return seconds since the last message on ``topic``, or ``None`` if unseen."""
        ...

    def pose(self, entity: str) -> Pose | None:
        """Return the latest known pose for ``entity``, or ``None`` if unavailable."""
        ...

    def pause(self) -> bool:
        """Pause simulation physics."""
        ...

    def unpause(self) -> bool:
        """Resume simulation physics."""
        ...

    def set_entity_pose(self, entity: str, pose: Pose) -> bool:
        """Move ``entity`` to ``pose`` in the simulation world."""
        ...


class FakeSimBackend:
    """In-memory offline simulation backend for deterministic, Gazebo-free testing."""

    def __init__(
        self,
        sim_t: float = 0.0,
        dt: float = _DEFAULT_SPIN_DT,
        paused: bool = False,
        poses: dict[str, Pose] | None = None,
        topic_ages: dict[str, float] | None = None,
    ) -> None:
        if isinstance(sim_t, bool) or not math.isfinite(sim_t):
            raise ValueError(f"Invalid sim_t {sim_t!r}: must be a finite number.")
        self.sim_t: float = float(sim_t)
        self.dt: float = _validate_non_negative_finite(dt, "dt")
        self.paused: bool = bool(paused)
        self.poses: dict[str, Pose] = dict(poses) if poses is not None else {}
        self.topic_ages: dict[str, float] = dict(topic_ages) if topic_ages is not None else {}

    def sim_time(self) -> float:
        """Return current in-memory simulation time."""
        return self.sim_t

    def spin_once(self, timeout_s: float = _DEFAULT_SPIN_DT) -> None:
        """Advance ``sim_t`` by ``timeout_s`` unless paused."""
        step = _validate_non_negative_finite(timeout_s, "timeout_s")
        if not self.paused:
            self.sim_t += step

    def topic_age_s(self, topic: str) -> float | None:
        """Return the recorded age for ``topic``, or ``None`` if absent."""
        return self.topic_ages.get(topic)

    def pose(self, entity: str) -> Pose | None:
        """Return the stored ``Pose`` for ``entity``, or ``None`` if absent."""
        return self.poses.get(entity)

    def pause(self) -> bool:
        """Mark the fake simulation as paused."""
        self.paused = True
        return True

    def unpause(self) -> bool:
        """Mark the fake simulation as running."""
        self.paused = False
        return True

    def set_entity_pose(self, entity: str, pose: Pose) -> bool:
        """Update ``poses[entity]`` in memory."""
        _validate_non_empty_str(entity, "entity")
        self.poses[entity] = pose
        return True


class MarionetteSimHelper:
    """High-level sim-time synchronization, control, and forensics helper."""

    def __init__(self, backend: SimBackend) -> None:
        self._backend: SimBackend = backend
        self.metrics: dict[str, float] = {}

    def sim_time(self) -> float:
        """Return the current simulation time from the backend."""
        return self._backend.sim_time()

    def _step_dt(self) -> float:
        dt = getattr(self._backend, "dt", _DEFAULT_SPIN_DT)
        if (
            isinstance(dt, (int, float))
            and not isinstance(dt, bool)
            and math.isfinite(dt)
            and dt > 0.0
        ):
            return float(dt)
        return _DEFAULT_SPIN_DT

    def _spin_until(
        self,
        *,
        target_t: float,
        predicate: Callable[[], bool] | None = None,
        on_stall: Callable[[float], Exception],
    ) -> bool:
        """Advance backend via ``spin_once`` until ``target_t`` or ``predicate()`` holds."""
        stalled_spins = 0
        while self._backend.sim_time() + _SIM_EPS < target_t:
            before = self._backend.sim_time()
            remaining = target_t - before
            step = min(self._step_dt(), remaining) if remaining > 0.0 else self._step_dt()
            self._backend.spin_once(step)
            after = self._backend.sim_time()

            if predicate is not None and predicate():
                return True

            if after <= before:
                stalled_spins += 1
                if stalled_spins >= _MAX_STALLED_SPINS:
                    raise on_stall(after)
            else:
                stalled_spins = 0

        return False

    def wait_sim(self, seconds: float) -> float:
        """Advance simulation time by ``seconds`` strictly via ``backend.spin_once()``."""
        duration = _validate_non_negative_finite(seconds, "seconds")
        if duration == 0.0:
            return self._backend.sim_time()

        target_t = self._backend.sim_time() + duration
        self._spin_until(
            target_t=target_t,
            on_stall=lambda current_t: RuntimeError(
                f"Simulation time stalled at {current_t:.3f}s while waiting {duration:.3f}s."
            ),
        )
        return self._backend.sim_time()

    def wait_until(
        self,
        predicate: Callable[[], bool],
        *,
        sim_timeout_s: float,
        description: str = "condition",
    ) -> float:
        """Spin until ``predicate()`` returns True or ``sim_timeout_s`` elapses in sim-time."""
        timeout = _validate_non_negative_finite(sim_timeout_s, "sim_timeout_s")
        start_t = self._backend.sim_time()
        if predicate():
            return start_t

        target_t = start_t + timeout
        matched = self._spin_until(
            target_t=target_t,
            predicate=predicate,
            on_stall=lambda current_t: AssertionError(
                f"Timed out waiting for {description!r}: sim-time stalled at {current_t:.3f}s "
                f"(start={start_t:.3f}s, timeout={timeout:.3f}s)"
            ),
        )
        if matched:
            return self._backend.sim_time()

        current_t = self._backend.sim_time()
        elapsed = current_t - start_t
        raise AssertionError(
            f"Timed out waiting for {description!r} after {elapsed:.3f}s sim-time "
            f"(start={start_t:.3f}s, current={current_t:.3f}s, timeout={timeout:.3f}s)"
        )

    def pause(self) -> bool:
        """Pause the simulation backend."""
        return self._backend.pause()

    def unpause(self) -> bool:
        """Unpause the simulation backend."""
        return self._backend.unpause()

    def teleport(self, entity: str, pose: Pose) -> bool:
        """Pause simulation, set ``entity`` pose, and always unpause afterward."""
        if not self._backend.pause():
            return False
        try:
            moved = self._backend.set_entity_pose(entity, pose)
        finally:
            unpaused = self._backend.unpause()
        return moved and unpaused

    def sequence(self) -> ScenarioSequence:
        """Return a fresh ``ScenarioSequence`` for sim-time stage timing."""
        return ScenarioSequence()

    def record_metric(self, name: str, value: float) -> None:
        """Record a finite scalar metric value under ``name``."""
        _validate_non_empty_str(name, "Metric name")
        if isinstance(value, bool) or not math.isfinite(value):
            raise ValueError(f"Metric value for {name!r} must be finite, got {value!r}.")
        self.metrics[name] = float(value)

    def assert_topic_fresh(self, topic: str, max_age_s: float = 1.0) -> float:
        """Assert ``topic`` has been seen within ``max_age_s`` and return its age in seconds."""
        _validate_non_empty_str(topic, "topic")
        limit = _validate_non_negative_finite(max_age_s, "max_age_s")

        age = self._backend.topic_age_s(topic)
        if age is None:
            raise AssertionError(
                f"Topic {topic!r} has no recorded messages at sim_time={self.sim_time():.3f}s."
            )
        if not math.isfinite(age) or age < 0.0:
            raise AssertionError(
                f"Topic {topic!r} reported invalid age {age!r} at sim_time={self.sim_time():.3f}s."
            )
        if age > limit:
            raise AssertionError(
                f"Topic {topic!r} is stale: age={age:.3f}s exceeds max_age_s={limit:.3f}s "
                f"at sim_time={self.sim_time():.3f}s."
            )
        return float(age)

    def capture_forensics(self, entities: Sequence[str] = ()) -> dict[str, object]:
        """Capture a JSON-serializable snapshot of sim time, metrics, and entity poses."""
        poses: dict[str, dict[str, float] | None] = {}
        for entity in entities:
            pose = self._backend.pose(entity)
            poses[entity] = asdict(pose) if pose is not None else None
        return {
            "sim_time": self.sim_time(),
            "metrics": dict(self.metrics),
            "poses": poses,
        }


class MarionetteBagHelper:
    """In-memory event bag inspector for filtering topics, markers, and sim duration."""

    def __init__(self, events: Sequence[RecordedEvent] = ()) -> None:
        self._events: list[RecordedEvent] = list(events)

    def events(self) -> list[RecordedEvent]:
        """Return a snapshot copy of all recorded events."""
        return list(self._events)

    def filter_topic(self, topic: str) -> list[RecordedEvent]:
        """Return events matching ``topic`` in recorded order."""
        return [event for event in self._events if event.topic == topic]

    def markers(self) -> list[RecordedEvent]:
        """Return all ``/marionette/marker`` events."""
        return self.filter_topic(MARKER_TOPIC)

    def sim_duration_s(self) -> float:
        """Return ``max(sim_time) - min(sim_time)`` across events, or ``0.0`` if empty."""
        if not self._events:
            return 0.0
        times = [event.sim_time for event in self._events]
        return max(times) - min(times)


class ManagedSimSession:
    """Context manager owning a launched simulation process with ``ROS_DOMAIN_ID`` isolation."""

    def __init__(
        self,
        launch_cmd: list[str],
        domain_id: int,
        *,
        popen_factory: Callable[..., Any] = subprocess.Popen,
        shutdown_timeout_s: float = _DEFAULT_SHUTDOWN_TIMEOUT_S,
    ) -> None:
        if not launch_cmd:
            raise ValueError("launch_cmd must be a non-empty command list.")
        self.launch_cmd: list[str] = list(launch_cmd)
        self.domain_id: int = _validate_domain_id(domain_id)
        self._popen_factory = popen_factory
        self._shutdown_timeout_s: float = _validate_non_negative_finite(
            shutdown_timeout_s, "shutdown_timeout_s"
        )
        self.process: Any | None = None

    def __enter__(self) -> ManagedSimSession:  # noqa: PYI034
        if self.process is not None:
            raise RuntimeError("ManagedSimSession is already active.")
        env = dict(os.environ)
        env["ROS_DOMAIN_ID"] = str(self.domain_id)
        self.process = self._popen_factory(list(self.launch_cmd), env=env)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        proc = self.process
        if proc is None:
            return
        try:
            if type(proc.poll()) is not int:
                proc.terminate()
                try:
                    proc.wait(timeout=self._shutdown_timeout_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        finally:
            self.process = None


class AttachedSimSession:
    """Context manager attaching to an external simulation without signaling or killing it."""

    def __init__(self, domain_id: int) -> None:
        self.domain_id: int = _validate_domain_id(domain_id)
        self.active: bool = False

    def __enter__(self) -> AttachedSimSession:  # noqa: PYI034
        self.active = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.active = False


__all__ = [
    "AttachedSimSession",
    "FakeSimBackend",
    "ManagedSimSession",
    "MarionetteBagHelper",
    "MarionetteSimHelper",
    "SimBackend",
]
