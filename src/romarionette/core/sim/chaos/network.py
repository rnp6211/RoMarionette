"""Deterministic sim-time network fault engine and priority relay queue."""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Any

from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow

_UNSET = object()


def _validate_non_negative_finite(name: str, value: float) -> None:
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{name} must be finite and non-negative, got {value!r}")


def _validate_probability(name: str, value: float) -> None:
    if not (0.0 <= value <= 1.0):
        raise ValueError(f"{name} must be in [0.0, 1.0], got {value!r}")


@dataclass(frozen=True, slots=True)
class NetworkFaultConfig:
    """Configuration for deterministic sim-time network/topic fault injection."""

    latency_ms: float = 0.0
    jitter_ms: float = 0.0
    spike_prob: float = 0.0
    spike_ms: float = 0.0
    drop_rate: float = 0.0
    burst_enter_prob: float = 0.0
    burst_exit_prob: float = 0.5
    blackout_windows: tuple[SimWindow, ...] = ()
    duplicate_rate: float = 0.0
    freeze_windows: tuple[SimWindow, ...] = ()
    seed: int = 42


class NetworkFaultEngine:
    """Sim-time packet fault injector with blackout, freeze, burst loss, jitter, spike, and dup."""

    def __init__(
        self,
        config: NetworkFaultConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "network",
    ) -> None:
        for name in ("latency_ms", "jitter_ms", "spike_ms"):
            _validate_non_negative_finite(name, getattr(config, name))
        for name in (
            "spike_prob",
            "drop_rate",
            "burst_enter_prob",
            "burst_exit_prob",
            "duplicate_rate",
        ):
            _validate_probability(name, getattr(config, name))

        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)
        self._in_burst = False
        self._last_payload: Any = _UNSET

    @property
    def config(self) -> NetworkFaultConfig:
        """Return the immutable network fault configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def apply(self, sim_time_s: float, msg: Any) -> list[tuple[float, Any]]:
        """Apply configured network faults and return 0, 1, or 2 ``(deliver_at_s, payload)`` pairs."""
        epoch_s = self._engine.epoch_s
        if any(w.is_active(sim_time_s, epoch_s) for w in self._config.blackout_windows):
            self._engine.bump("network_dropped")
            self._engine.record(sim_time_s, "network", self._fault_id, "blackout_drop")
            return []

        if (
            any(w.is_active(sim_time_s, epoch_s) for w in self._config.freeze_windows)
            and self._last_payload is not _UNSET
        ):
            payload = self._last_payload
            self._engine.bump("network_frozen")
            self._engine.record(sim_time_s, "network", self._fault_id, "freeze")
        else:
            payload = msg
            self._last_payload = msg

        # Gilbert-Elliott 2-state (good/bad) Markov burst-loss transition.
        if self._in_burst:
            if self._rng.random() < self._config.burst_exit_prob:
                self._in_burst = False
        elif (
            self._config.burst_enter_prob > 0.0
            and self._rng.random() < self._config.burst_enter_prob
        ):
            self._in_burst = True

        if self._in_burst:
            self._engine.bump("network_dropped")
            self._engine.record(sim_time_s, "network", self._fault_id, "burst_drop")
            return []

        if self._config.drop_rate > 0.0 and self._rng.random() < self._config.drop_rate:
            self._engine.bump("network_dropped")
            self._engine.record(sim_time_s, "network", self._fault_id, "drop")
            return []

        jitter = (
            self._rng.uniform(-self._config.jitter_ms, self._config.jitter_ms)
            if self._config.jitter_ms > 0.0
            else 0.0
        )
        spike = 0.0
        if self._config.spike_prob > 0.0 and self._rng.random() < self._config.spike_prob:
            spike = self._config.spike_ms
            self._engine.record(sim_time_s, "network", self._fault_id, "spike", {"spike_ms": spike})

        delay_ms = max(0.0, self._config.latency_ms + jitter) + spike
        deliver_at_s = sim_time_s + delay_ms / 1000.0
        deliveries: list[tuple[float, Any]] = [(deliver_at_s, payload)]

        if self._config.duplicate_rate > 0.0 and self._rng.random() < self._config.duplicate_rate:
            dup_jitter_ms = (
                self._rng.uniform(0.0, self._config.jitter_ms)
                if self._config.jitter_ms > 0.0
                else 0.0
            )
            dup_deliver_at_s = deliver_at_s + dup_jitter_ms / 1000.0
            deliveries.append((dup_deliver_at_s, payload))
            self._engine.bump("network_duplicated")
            self._engine.record(
                sim_time_s,
                "network",
                self._fault_id,
                "duplicate",
                {"deliver_at_s": dup_deliver_at_s},
            )

        return deliveries


class ChaosRelayQueue:
    """Deterministic sim-time min-heap priority queue wrapping ``NetworkFaultEngine``."""

    def __init__(
        self,
        config: NetworkFaultConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "network",
    ) -> None:
        self._fault_engine = NetworkFaultEngine(config, engine=engine, fault_id=fault_id)
        self._queue: list[tuple[float, int, Any]] = []
        self._seq = 0

    @property
    def fault_engine(self) -> NetworkFaultEngine:
        """Return the underlying ``NetworkFaultEngine``."""
        return self._fault_engine

    def enqueue(self, sim_time_s: float, msg: Any) -> list[float]:
        """Apply network faults to ``msg`` and return scheduled delivery timestamps."""
        scheduled = self._fault_engine.apply(sim_time_s, msg)
        timestamps: list[float] = []
        for deliver_at_s, payload in scheduled:
            self._seq += 1
            heapq.heappush(self._queue, (deliver_at_s, self._seq, payload))
            timestamps.append(deliver_at_s)
        return timestamps

    def pop_ready(self, now_sim_s: float) -> list[Any]:
        """Pop and return all payloads with ``deliver_at_s <= now_sim_s`` in delivery order."""
        ready: list[Any] = []
        while self._queue and self._queue[0][0] <= now_sim_s:
            _ts, _seq, payload = heapq.heappop(self._queue)
            ready.append(payload)
        return ready
