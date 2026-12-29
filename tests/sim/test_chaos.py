"""Unit tests for pure-Python deterministic network/topic chaos proxy."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.sim.chaos import ChaosConfig, ChaosProxy


def test_chaos_config_defaults_and_frozen() -> None:
    cfg = ChaosConfig()
    assert cfg.latency_ms == 0.0
    assert cfg.jitter_ms == 0.0
    assert cfg.drop_rate == 0.0
    assert cfg.seed == 42

    with pytest.raises(FrozenInstanceError):
        cfg.latency_ms = 10.0  # type: ignore[misc]


def test_zero_chaos_passthrough() -> None:
    proxy = ChaosProxy(ChaosConfig())
    timestamps = [0.0, 0.1, 1.25, 42.5, 1000.0]
    for ts in timestamps:
        assert proxy.apply(ts) == pytest.approx(ts)


def test_drop_rate_extremes() -> None:
    never_drop = ChaosProxy(ChaosConfig(drop_rate=0.0, seed=123))
    always_drop = ChaosProxy(ChaosConfig(drop_rate=1.0, seed=123))

    for idx in range(100):
        sim_t = float(idx)
        assert never_drop.apply(sim_t) == pytest.approx(sim_t)
        assert always_drop.apply(sim_t) is None


def test_deterministic_seeded_drop_rate_and_replay() -> None:
    cfg_a = ChaosConfig(latency_ms=15.0, jitter_ms=5.0, drop_rate=0.3, seed=7)
    cfg_b = ChaosConfig(latency_ms=15.0, jitter_ms=5.0, drop_rate=0.3, seed=7)
    cfg_other = ChaosConfig(latency_ms=15.0, jitter_ms=5.0, drop_rate=0.3, seed=99)

    proxy_a = ChaosProxy(cfg_a)
    proxy_b = ChaosProxy(cfg_b)
    proxy_other = ChaosProxy(cfg_other)

    results_a = [proxy_a.apply(i * 0.1) for i in range(1000)]
    results_b = [proxy_b.apply(i * 0.1) for i in range(1000)]
    results_other = [proxy_other.apply(i * 0.1) for i in range(1000)]

    assert results_a == results_b
    assert results_a != results_other

    dropped = sum(1 for item in results_a if item is None)
    observed_rate = dropped / len(results_a)
    assert 0.25 <= observed_rate <= 0.35


def test_fixed_latency_without_jitter() -> None:
    proxy = ChaosProxy(ChaosConfig(latency_ms=50.0, jitter_ms=0.0, drop_rate=0.0, seed=1))
    assert proxy.apply(10.0) == pytest.approx(10.05)
    assert proxy.apply(10.5) == pytest.approx(10.55)


def test_latency_and_jitter_bounds() -> None:
    proxy = ChaosProxy(ChaosConfig(latency_ms=20.0, jitter_ms=5.0, drop_rate=0.0, seed=11))
    sim_t = 12.0
    delays_ms = []
    for _ in range(500):
        delivered = proxy.apply(sim_t)
        assert delivered is not None
        delay_ms = (delivered - sim_t) * 1000.0
        assert 15.0 - 1e-9 <= delay_ms <= 25.0 + 1e-9
        delays_ms.append(delay_ms)

    assert min(delays_ms) < 16.0
    assert max(delays_ms) > 24.0


def test_jitter_never_causes_negative_delay() -> None:
    proxy = ChaosProxy(ChaosConfig(latency_ms=5.0, jitter_ms=20.0, drop_rate=0.0, seed=5))
    sim_t = 3.0
    saw_zero_clamp = False
    for _ in range(500):
        delivered = proxy.apply(sim_t)
        assert delivered is not None
        assert delivered >= sim_t
        assert delivered <= sim_t + 0.025 + 1e-12
        if delivered == sim_t:
            saw_zero_clamp = True

    assert saw_zero_clamp


@pytest.mark.parametrize(
    "kwargs",
    [
        {"drop_rate": -0.01},
        {"drop_rate": 1.01},
        {"drop_rate": float("nan")},
        {"latency_ms": -0.1},
        {"latency_ms": float("nan")},
        {"latency_ms": float("inf")},
        {"jitter_ms": -1.0},
        {"jitter_ms": float("nan")},
        {"jitter_ms": float("inf")},
    ],
)
def test_validation_errors(kwargs: dict[str, float]) -> None:
    cfg = ChaosConfig(**kwargs)
    with pytest.raises(ValueError):
        ChaosProxy(cfg)
