"""Simulation backend protocol, offline FakeSimBackend, and shared validation helpers."""

from __future__ import annotations

import math
import os
from typing import Any, Protocol, runtime_checkable

from romarionette.core.sim.bridge import Pose


def _sample_rss_mb() -> float | None:
    """Return current process RSS in MB using stdlib (zero heavy deps)."""
    statm = "/proc/self/statm"
    if os.path.exists(statm):
        try:
            with open(statm, encoding="utf-8") as handle:
                pages = int(handle.read().split()[1])
            page_size = os.sysconf("SC_PAGE_SIZE")
            return (pages * page_size) / (1024.0 * 1024.0)
        except (OSError, ValueError, IndexError):
            return None
    return None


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
        self.last_cmd_vel: tuple[float, float, float] | None = None
        self.last_cmd_vel_by_topic: dict[str, tuple[float, float, float]] = {}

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

    def clear_topic_cache(self) -> None:
        """Clear cached topic ages/messages in memory."""
        self.topic_ages.clear()
        if hasattr(self, "messages"):
            self.messages.clear()

    def publish_cmd_vel(
        self, vx: float, vy: float = 0.0, wz: float = 0.0, *, topic: str | None = None
    ) -> bool:
        """Record the last commanded velocity tuple in memory (optionally per topic)."""
        cmd = (float(vx), float(vy), float(wz))
        if topic is not None:
            self.last_cmd_vel_by_topic[topic] = cmd
        else:
            self.last_cmd_vel = cmd
            self.last_cmd_vel_by_topic["/cmd_vel"] = cmd
        return True

    def latest_message(self, topic: str) -> tuple[float, Any] | None:
        """Return ``(stamp_sim_s, payload)`` for ``topic``, or ``None`` if unseen."""
        msgs = getattr(self, "messages", {})
        return msgs.get(topic)

    def lifecycle_state(self, node: str) -> str | None:
        """Return configured lifecycle state string for ``node``, or ``None``."""
        states = getattr(self, "lifecycle_states", {})
        return states.get(node)

    def tf_available(self, parent: str, child: str) -> bool:
        """Return whether the TF transform ``(parent, child)`` is marked available."""
        tfs = getattr(self, "tfs", set())
        return (parent, child) in tfs

    def log_lines(self) -> list[str]:
        """Return in-memory simulation log lines."""
        return list(getattr(self, "logs", []))


class _BackendBridgeAdapter:
    """Offline fallback bridge adapter for backends without a Gazebo ``SimBridgeClient``."""

    is_offline_adapter: bool = True

    def __init__(self, backend: SimBackend) -> None:
        self._backend = backend

    def spawn_box_obstacle(
        self,
        name: str,
        pose: Pose,
        size_xyz: tuple[float, float, float],
        *,
        static: bool = True,
    ) -> bool:
        _ = (name, pose, size_xyz, static)
        return True

    def remove_entity(self, name: str) -> bool:
        _ = name
        return True

    def apply_wrench(
        self,
        entity: str,
        *,
        force_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
        torque_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> bool:
        _ = (entity, force_xyz, torque_xyz)
        return True

    def skid_entity(
        self,
        entity: str,
        current_pose: Pose,
        *,
        dx: float = 0.0,
        dy: float = 0.0,
        dyaw: float = 0.0,
    ) -> bool:
        new_pose = Pose(
            current_pose.x + dx,
            current_pose.y + dy,
            current_pose.z,
            current_pose.yaw + dyaw,
        )
        return bool(self._backend.set_entity_pose(entity, new_pose))


__all__ = [
    "FakeSimBackend",
    "SimBackend",
    "_BackendBridgeAdapter",
]
