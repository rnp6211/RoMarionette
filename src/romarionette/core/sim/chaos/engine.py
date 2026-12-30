"""Core deterministic sim-time chaos engine, windows, events, and isolated RNGs."""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class SimWindow:
    """Time window in sim-time seconds, relative to an epoch or absolute."""

    start_s: float
    end_s: float
    relative: bool = True

    def __post_init__(self) -> None:
        if not math.isfinite(self.start_s) or not math.isfinite(self.end_s):
            raise ValueError(
                f"SimWindow bounds must be finite, got ({self.start_s!r}, {self.end_s!r})"
            )
        if self.end_s < self.start_s:
            raise ValueError(
                f"SimWindow end_s ({self.end_s!r}) must be >= start_s ({self.start_s!r})"
            )

    def is_active(self, sim_time_s: float, epoch_s: float = 0.0) -> bool:
        """Return True when ``sim_time_s`` falls inside this window."""
        t = sim_time_s - epoch_s if self.relative else sim_time_s
        return self.start_s <= t <= self.end_s


@dataclass(frozen=True, slots=True)
class ChaosEvent:
    """Immutable record of a single chaos fault action in sim-time."""

    sim_time_s: float
    domain: str
    fault_id: str
    action: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RecoveryEvent:
    """Immutable record of a detected or annotated robot recovery during chaos."""

    sim_time_s: float
    kind: str  # "kinematic" | "counter_steer" | "obstacle_resumed" | "link_restored" | "manual"
    label: str
    entity: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ChaosStats:
    """Aggregated counters and backend metadata for a ``ChaosEngine`` run."""

    counts: dict[str, int] = field(default_factory=dict)
    backend_info: dict[str, str] = field(default_factory=dict)
    events_fired: int = 0


def child_rng(base_seed: int, fault_id: str) -> random.Random:
    """Create an isolated deterministic ``random.Random`` seeded from ``base_seed:fault_id``."""
    digest = hashlib.sha256(f"{base_seed}:{fault_id}".encode()).digest()
    return random.Random(digest)


class ChaosEngine:
    """Coordinator owning isolated child RNGs, sim-time epoch, event log, and stats."""

    def __init__(self, seed: int = 42, epoch_s: float = 0.0) -> None:
        self._seed = seed
        self._epoch_s = epoch_s
        self._rngs: dict[str, random.Random] = {}
        self._events: list[ChaosEvent] = []
        self._stats = ChaosStats()

    @property
    def seed(self) -> int:
        """Return the base seed used to derive per-fault child RNGs."""
        return self._seed

    @property
    def epoch_s(self) -> float:
        """Return the sim-time epoch in seconds for relative ``SimWindow`` checks."""
        return self._epoch_s

    @property
    def events(self) -> list[ChaosEvent]:
        """Return a shallow copy of recorded chaos events."""
        return list(self._events)

    @property
    def stats(self) -> ChaosStats:
        """Return the live ``ChaosStats`` summary."""
        return self._stats

    def rng(self, fault_id: str) -> random.Random:
        """Return the cached isolated child RNG for ``fault_id``."""
        if fault_id not in self._rngs:
            self._rngs[fault_id] = child_rng(self._seed, fault_id)
        return self._rngs[fault_id]

    def record(
        self,
        sim_time_s: float,
        domain: str,
        fault_id: str,
        action: str,
        detail: dict[str, Any] | None = None,
    ) -> ChaosEvent:
        """Append a ``ChaosEvent``, increment ``events_fired``, and return the event."""
        event = ChaosEvent(
            sim_time_s=sim_time_s,
            domain=domain,
            fault_id=fault_id,
            action=action,
            detail={} if detail is None else dict(detail),
        )
        self._events.append(event)
        self._stats.events_fired += 1
        return event

    def bump(self, metric: str, n: int = 1) -> None:
        """Increment a named counter in ``stats.counts`` by ``n``."""
        self._stats.counts[metric] = self._stats.counts.get(metric, 0) + n

    def set_backend(self, key: str, value: str) -> None:
        """Record backend metadata in ``stats.backend_info``."""
        self._stats.backend_info[key] = value
