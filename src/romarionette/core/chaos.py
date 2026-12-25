"""Pure-Python deterministic sim-time chaos proxy for latency, jitter, and packet drops."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass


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
