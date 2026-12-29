"""Unit tests for the core ChaosEngine, SimWindow, and NetworkFaultEngine."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.sim.chaos import (
    ChaosEngine,
    ChaosEvent,
    ChaosRelayQueue,
    ChaosStats,
    NetworkFaultConfig,
    NetworkFaultEngine,
    SimWindow,
    child_rng,
)


def test_child_rng_isolation() -> None:
    """Adding a second fault ID does not alter the first fault's random stream."""
    engine_single = ChaosEngine(seed=42)
    stream_single = [engine_single.rng("sensor_a").random() for _ in range(20)]

    engine_multi = ChaosEngine(seed=42)
    _ = [engine_multi.rng("sensor_b").random() for _ in range(50)]
    stream_multi = [engine_multi.rng("sensor_a").random() for _ in range(20)]

    assert stream_single == stream_multi
    direct_rng = child_rng(42, "sensor_a")
    assert stream_single == [direct_rng.random() for _ in range(20)]
    assert stream_single != [engine_multi.rng("sensor_b").random() for _ in range(20)]


def test_relative_sim_window_fires_at_nonzero_epoch() -> None:
    """Relative SimWindow shifts by epoch_s; absolute SimWindow ignores epoch_s."""
    rel_win = SimWindow(1.0, 3.0, relative=True)
    assert not rel_win.is_active(44.9, epoch_s=45.0)
    assert rel_win.is_active(46.0, epoch_s=45.0)
    assert rel_win.is_active(46.5, epoch_s=45.0)
    assert rel_win.is_active(48.0, epoch_s=45.0)
    assert not rel_win.is_active(48.1, epoch_s=45.0)

    abs_win = SimWindow(1.0, 3.0, relative=False)
    assert not abs_win.is_active(0.9, epoch_s=45.0)
    assert abs_win.is_active(2.0, epoch_s=45.0)
    assert not abs_win.is_active(46.5, epoch_s=45.0)

    with pytest.raises(FrozenInstanceError):
        rel_win.start_s = 2.0  # type: ignore[misc]


def test_chaos_engine_events_and_stats() -> None:
    """ChaosEngine records events, increments counters, and tracks backend info."""
    engine = ChaosEngine(seed=99, epoch_s=10.0)
    assert engine.seed == 99
    assert engine.epoch_s == 10.0
    assert isinstance(engine.stats, ChaosStats)
    assert engine.events == []

    evt = engine.record(12.5, "network", "lidar_link", "drop", {"reason": "blackout"})
    assert isinstance(evt, ChaosEvent)
    assert evt.sim_time_s == 12.5
    assert evt.domain == "network"
    assert evt.fault_id == "lidar_link"
    assert evt.action == "drop"
    assert evt.detail == {"reason": "blackout"}

    engine.bump("network_dropped")
    engine.bump("network_dropped", 2)
    engine.set_backend("ros2", "offline_mock")

    assert len(engine.events) == 1
    assert engine.stats.events_fired == 1
    assert engine.stats.counts["network_dropped"] == 3
    assert engine.stats.backend_info["ros2"] == "offline_mock"


def test_network_blackout_and_recovery() -> None:
    """Messages inside blackout window are 100% dropped; before and after are delivered."""
    engine = ChaosEngine(seed=7, epoch_s=0.0)
    cfg = NetworkFaultConfig(blackout_windows=(SimWindow(2.0, 4.0),))
    net = NetworkFaultEngine(cfg, engine=engine, fault_id="cmd_vel")

    assert net.apply(1.5, "before") == [(1.5, "before")]
    for idx in range(5):
        t = 2.0 + idx * 0.4
        assert net.apply(t, f"during_{idx}") == []
    assert net.apply(4.5, "after") == [(4.5, "after")]

    assert engine.stats.counts["network_dropped"] == 5
    assert engine.stats.events_fired == 5


def test_network_gilbert_elliott_burst_loss() -> None:
    """Gilbert-Elliott burst model produces deterministic consecutive drop runs."""
    cfg_a = NetworkFaultConfig(burst_enter_prob=0.5, burst_exit_prob=0.2, seed=123)
    cfg_b = NetworkFaultConfig(burst_enter_prob=0.5, burst_exit_prob=0.2, seed=123)

    net_a = NetworkFaultEngine(cfg_a)
    net_b = NetworkFaultEngine(cfg_b)

    outcomes_a = [len(net_a.apply(i * 0.1, f"m{i}")) for i in range(200)]
    outcomes_b = [len(net_b.apply(i * 0.1, f"m{i}")) for i in range(200)]

    assert outcomes_a == outcomes_b

    # Verify at least one consecutive drop run of length >= 3 occurs
    max_run = 0
    current_run = 0
    for count in outcomes_a:
        if count == 0:
            current_run += 1
            max_run = max(max_run, current_run)
        else:
            current_run = 0
    assert max_run >= 3


def test_network_duplicate_spike_and_freeze() -> None:
    """Duplication returns 2 copies, spike adds spike_ms, and freeze repeats last payload."""
    engine_dup = ChaosEngine(seed=10)
    net_dup = NetworkFaultEngine(
        NetworkFaultConfig(latency_ms=10.0, duplicate_rate=1.0),
        engine=engine_dup,
    )
    dup_out = net_dup.apply(5.0, "pkt")
    assert len(dup_out) == 2
    assert all(payload == "pkt" for _, payload in dup_out)
    assert all(ts == pytest.approx(5.01) for ts, _ in dup_out)
    assert engine_dup.stats.counts["network_duplicated"] == 1

    net_spike = NetworkFaultEngine(
        NetworkFaultConfig(latency_ms=50.0, spike_prob=1.0, spike_ms=200.0),
    )
    spike_out = net_spike.apply(1.0, "spiked")
    assert len(spike_out) == 1
    assert spike_out[0][0] == pytest.approx(1.25)
    assert spike_out[0][1] == "spiked"

    engine_freeze = ChaosEngine(seed=11)
    net_freeze = NetworkFaultEngine(
        NetworkFaultConfig(freeze_windows=(SimWindow(2.0, 4.0),)),
        engine=engine_freeze,
    )
    assert net_freeze.apply(1.0, "fresh_1") == [(1.0, "fresh_1")]
    assert net_freeze.apply(2.5, "stale_ignored_1") == [(2.5, "fresh_1")]
    assert net_freeze.apply(3.5, "stale_ignored_2") == [(3.5, "fresh_1")]
    assert net_freeze.apply(4.5, "fresh_2") == [(4.5, "fresh_2")]
    assert engine_freeze.stats.counts["network_frozen"] == 2


@pytest.mark.parametrize(
    "kwargs",
    [
        {"latency_ms": -0.1},
        {"latency_ms": float("nan")},
        {"latency_ms": float("inf")},
        {"jitter_ms": -1.0},
        {"jitter_ms": float("nan")},
        {"spike_ms": -5.0},
        {"spike_ms": float("inf")},
        {"spike_prob": -0.01},
        {"spike_prob": 1.01},
        {"spike_prob": float("nan")},
        {"drop_rate": -0.1},
        {"drop_rate": 1.1},
        {"burst_enter_prob": -0.1},
        {"burst_enter_prob": 1.1},
        {"burst_exit_prob": -0.1},
        {"burst_exit_prob": 1.1},
        {"duplicate_rate": -0.1},
        {"duplicate_rate": 1.1},
    ],
)
def test_network_validation_errors(kwargs: dict[str, float]) -> None:
    """Invalid NetworkFaultConfig values and invalid SimWindow bounds raise ValueError."""
    cfg = NetworkFaultConfig(**kwargs)
    with pytest.raises(ValueError):
        NetworkFaultEngine(cfg)


@pytest.mark.parametrize(
    ("start_s", "end_s"),
    [
        (3.0, 1.0),
        (float("nan"), 1.0),
        (1.0, float("inf")),
        (float("-inf"), 1.0),
    ],
)
def test_sim_window_validation_errors(start_s: float, end_s: float) -> None:
    """Invalid SimWindow bounds raise ValueError."""
    with pytest.raises(ValueError):
        SimWindow(start_s, end_s)


def test_chaos_relay_queue_delays_and_pops_in_order() -> None:
    """ChaosRelayQueue schedules messages and pops them in delivery-time order."""
    cfg = NetworkFaultConfig(latency_ms=125.0, jitter_ms=0.0, seed=42)
    queue = ChaosRelayQueue(cfg)

    ts1 = queue.enqueue(1.0, "msg_1")
    assert ts1 == [pytest.approx(1.125)]
    ts2 = queue.enqueue(1.25, "msg_2")
    assert ts2 == [pytest.approx(1.375)]

    assert queue.pop_ready(1.1) == []
    assert queue.pop_ready(1.125) == ["msg_1"]
    assert queue.pop_ready(1.35) == []
    assert queue.pop_ready(1.375) == ["msg_2"]

    # Out-of-order delivery within a single queue via jitter reordering
    jitter_queue = ChaosRelayQueue(NetworkFaultConfig(latency_ms=100.0, jitter_ms=80.0, seed=42))
    delivered_pairs: list[tuple[float, str]] = []
    for i in range(10):
        t_in = 1.0 + i * 0.01
        for t_out in jitter_queue.enqueue(t_in, f"m{i}"):
            delivered_pairs.append((t_out, f"m{i}"))

    expected_order = [label for _, label in sorted(delivered_pairs, key=lambda item: item[0])]
    assert jitter_queue.pop_ready(10.0) == expected_order
