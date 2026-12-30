"""Unit tests for process, timestamp, lifecycle, and compute stress chaos."""

from __future__ import annotations

import os
import signal
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from romarionette.core.sim.chaos import (
    ChaosEngine,
    ComputeStressConfig,
    ComputeStressController,
    ProcessChaosController,
    ProcessFaultSpec,
    SimWindow,
    TimestampChaosConfig,
    TimestampChaosMutator,
)


def _ensure_posix_stop_cont(monkeypatch: pytest.MonkeyPatch) -> tuple[int, int]:
    """Ensure ``signal.SIGSTOP`` and ``signal.SIGCONT`` exist on Windows during tests."""
    sigstop = getattr(signal, "SIGSTOP", None)
    sigcont = getattr(signal, "SIGCONT", None)
    if sigstop is None:
        sigstop = 19
        monkeypatch.setattr(signal, "SIGSTOP", sigstop, raising=False)
    if sigcont is None:
        sigcont = 18
        monkeypatch.setattr(signal, "SIGCONT", sigcont, raising=False)
    return int(sigstop), int(sigcont)


def test_timestamp_skew_and_tf_dropout() -> None:
    """TimestampChaosMutator applies deterministic skew/jitter, TF dropout, and ROS header mutation."""
    with pytest.raises(FrozenInstanceError):
        TimestampChaosConfig().stamp_offset_s = 1.0  # type: ignore[misc]

    for bad_kwargs in (
        {"stamp_offset_s": float("nan")},
        {"stamp_offset_s": float("inf")},
        {"stamp_jitter_s": -0.01},
        {"stamp_jitter_s": float("nan")},
        {"stamp_jitter_s": float("inf")},
    ):
        with pytest.raises(ValueError):
            TimestampChaosConfig(**bad_kwargs)  # type: ignore[arg-type]

    cfg = TimestampChaosConfig(
        stamp_offset_s=0.25,
        stamp_jitter_s=0.05,
        dropped_tf_frames=("camera_link", "imu_link"),
        active_windows=(SimWindow(1.0, 3.0),),
        seed=77,
    )
    engine_a = ChaosEngine(seed=77)
    engine_b = ChaosEngine(seed=77)
    mut_a = TimestampChaosMutator(cfg, engine=engine_a)
    mut_b = TimestampChaosMutator(cfg, engine=engine_b)

    # Outside active_windows: stamp untouched, TF not dropped
    assert mut_a.mutate_stamp(10.0, sim_time_s=0.5) == 10.0
    assert not mut_a.should_drop_tf("camera_link", sim_time_s=0.5)

    # Inside active_windows: deterministic skew + bounded jitter, configured TF dropped
    stamps_a = [mut_a.mutate_stamp(10.0 + i * 0.1, sim_time_s=1.5) for i in range(10)]
    stamps_b = [mut_b.mutate_stamp(10.0 + i * 0.1, sim_time_s=1.5) for i in range(10)]
    assert stamps_a == stamps_b
    for i, mutated in enumerate(stamps_a):
        base = 10.0 + i * 0.1 + 0.25
        assert base - 0.05 <= mutated <= base + 0.05

    assert mut_a.should_drop_tf("camera_link", sim_time_s=2.0) is True
    assert mut_a.should_drop_tf("imu_link", sim_time_s=2.0) is True
    assert mut_a.should_drop_tf("base_link", sim_time_s=2.0) is False

    # Mutate duck-typed ROS message header safely
    det_mut = TimestampChaosMutator(
        TimestampChaosConfig(stamp_offset_s=0.5, stamp_jitter_s=0.0),
    )
    ros_msg = SimpleNamespace(
        header=SimpleNamespace(stamp=SimpleNamespace(sec=10, nanosec=750_000_000))
    )
    returned = det_mut.mutate_ros_header(ros_msg, sim_time_s=1.0)
    assert returned is ros_msg
    assert ros_msg.header.stamp.sec == 11
    assert ros_msg.header.stamp.nanosec == 250_000_000

    # Messages without header/stamp are returned safely untouched
    no_header = SimpleNamespace(data=42)
    assert det_mut.mutate_ros_header(no_header, sim_time_s=1.0) is no_header


def test_process_freeze_and_resume_with_mock_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    """ProcessChaosController freezes on window entry, resumes on exit, and supports terminate."""
    sigstop, sigcont = _ensure_posix_stop_cont(monkeypatch)
    sent_signals: list[tuple[int, int]] = []

    specs = [
        ProcessFaultSpec(
            process_name="nav2_controller",
            action="freeze",
            window=SimWindow(2.0, 4.0),
        ),
        ProcessFaultSpec(
            pid=999,
            action="terminate",
            window=SimWindow(3.0, 5.0),
        ),
    ]
    engine = ChaosEngine(seed=1)
    ctrl = ProcessChaosController(
        specs,
        signal_fn=lambda pid, sig: sent_signals.append((pid, sig)),
        pid_resolver=lambda name: [101, 102] if name == "nav2_controller" else [],
        engine=engine,
    )

    assert ctrl.tick(1.0) == []
    assert sent_signals == []

    # Entering freeze window sends SIGSTOP once per resolved PID
    actions_enter = ctrl.tick(2.0)
    assert len(actions_enter) == 2
    assert sent_signals == [(101, sigstop), (102, sigstop)]

    # Staying in freeze window does not duplicate SIGSTOP; entering terminate window sends SIGTERM
    actions_mid = ctrl.tick(3.5)
    assert len(actions_mid) == 1
    assert sent_signals == [(101, sigstop), (102, sigstop), (999, int(signal.SIGTERM))]

    # Exiting freeze window sends SIGCONT once per frozen PID
    actions_exit = ctrl.tick(4.5)
    assert len(actions_exit) == 2
    assert sent_signals == [
        (101, sigstop),
        (102, sigstop),
        (999, int(signal.SIGTERM)),
        (101, sigcont),
        (102, sigcont),
    ]

    # Subsequent ticks & cleanup do not re-signal already resumed/terminated PIDs
    assert ctrl.tick(6.0) == []
    ctrl.cleanup()
    assert len(sent_signals) == 5

    # Windows SIGSTOP=None guard never crashes
    monkeypatch.setattr(signal, "SIGSTOP", None, raising=False)
    monkeypatch.setattr(signal, "SIGCONT", None, raising=False)
    guarded_calls: list[tuple[int, int]] = []
    guarded_ctrl = ProcessChaosController(
        [ProcessFaultSpec(pid=555, action="freeze", window=SimWindow(1.0, 2.0))],
        signal_fn=lambda pid, sig: guarded_calls.append((pid, sig)),
    )
    guarded_ctrl.tick(1.5)
    guarded_ctrl.tick(2.5)
    guarded_ctrl.cleanup()
    assert guarded_calls == []


def test_process_resume_on_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    """ProcessChaosController context manager resumes all still-frozen PIDs on exception."""
    sigstop, sigcont = _ensure_posix_stop_cont(monkeypatch)
    sent_signals: list[tuple[int, int]] = []

    spec = ProcessFaultSpec(pid=4242, action="freeze", window=SimWindow(1.0, 10.0))
    with (
        pytest.raises(RuntimeError, match="boom"),
        ProcessChaosController(
            [spec],
            signal_fn=lambda pid, sig: sent_signals.append((pid, sig)),
        ) as ctrl,
    ):
        ctrl.tick(2.0)
        assert sent_signals == [(4242, sigstop)]
        raise RuntimeError("boom")

    assert sent_signals == [(4242, sigstop), (4242, sigcont)]


def test_compute_stress_safety_caps_and_cleanup() -> None:
    """ComputeStressController enforces safety caps, clamps workers, and cleans up on exit/error."""
    with pytest.raises(ValueError):
        ComputeStressConfig(memory_mb=1024)

    high_mem_cfg = ComputeStressConfig(memory_mb=1024, allow_high_memory=True)
    assert high_mem_cfg.memory_mb == 1024

    for bad_cfg in (
        {"cpu_workers": -1},
        {"cpu_duty_cycle": -0.1},
        {"cpu_duty_cycle": 1.1},
        {"cpu_duty_cycle": float("nan")},
        {"memory_mb": -1},
    ):
        with pytest.raises(ValueError):
            ComputeStressConfig(**bad_cfg)  # type: ignore[arg-type]

    expected_cap = max(1, (os.cpu_count() or 2) - 2)
    capped_ctrl = ComputeStressController(ComputeStressConfig(cpu_workers=999))
    assert capped_ctrl.effective_cpu_workers == expected_cap
    capped_ctrl.cleanup()

    zero_ctrl = ComputeStressController(ComputeStressConfig(cpu_workers=0))
    assert zero_ctrl.effective_cpu_workers == 0
    zero_ctrl.cleanup()

    cfg = ComputeStressConfig(
        cpu_workers=1,
        cpu_duty_cycle=0.2,
        memory_mb=4,
        window=SimWindow(1.0, 2.0),
    )
    with ComputeStressController(cfg) as ctrl:
        assert not ctrl.is_active
        assert ctrl.allocated_bytes == 0

        assert ctrl.tick(0.5) == []
        assert not ctrl.is_active
        assert ctrl.allocated_bytes == 0

        start_actions = ctrl.tick(1.5)
        assert start_actions != []
        assert ctrl.is_active
        assert ctrl.allocated_bytes == 4 * 1024 * 1024

        stop_actions = ctrl.tick(2.5)
        assert stop_actions != []
        assert not ctrl.is_active
        assert ctrl.allocated_bytes == 0

    # Exception inside context manager still cleans up active memory & worker threads
    exc_ctrl = ComputeStressController(cfg)
    with pytest.raises(RuntimeError, match="abort"), exc_ctrl:
        exc_ctrl.tick(1.2)
        assert exc_ctrl.is_active
        assert exc_ctrl.allocated_bytes == 4 * 1024 * 1024
        raise RuntimeError("abort")

    assert not exc_ctrl.is_active
    assert exc_ctrl.allocated_bytes == 0
