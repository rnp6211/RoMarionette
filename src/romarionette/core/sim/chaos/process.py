"""Deterministic sim-time process, timestamp, lifecycle, and compute stress chaos."""

from __future__ import annotations

import atexit
import math
import os
import signal
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from typing_extensions import Self

from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.network import (
    _validate_non_negative_finite,
    _validate_probability,
)
from romarionette.core.sim.chaos.physics import _validate_finite

_MAX_SAFE_MEMORY_MB = 512
_STRESS_PERIOD_S = 0.05
_THREAD_JOIN_TIMEOUT_S = 1.0
_VALID_PROCESS_ACTIONS = ("freeze", "terminate")


def _validate_non_negative_int(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")


def _cpu_stress_worker(duty_cycle: float, stop_event: threading.Event) -> None:
    """Run bounded CPU duty-cycle work until ``stop_event`` is set."""
    busy_s = _STRESS_PERIOD_S * duty_cycle
    idle_s = _STRESS_PERIOD_S - busy_s
    acc = 1.0001
    while not stop_event.is_set():
        if busy_s > 0.0:
            deadline = time.monotonic() + busy_s
            while time.monotonic() < deadline and not stop_event.is_set():
                acc = math.sqrt(acc * 1.0001 + 1.0)
        if idle_s > 0.0 and not stop_event.is_set():
            stop_event.wait(idle_s)


@dataclass(frozen=True, slots=True)
class TimestampChaosConfig:
    """Configuration for deterministic sim-time timestamp skew, jitter, and TF drops."""

    stamp_offset_s: float = 0.0
    stamp_jitter_s: float = 0.0
    dropped_tf_frames: tuple[str, ...] = ()
    active_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_finite("stamp_offset_s", self.stamp_offset_s)
        _validate_non_negative_finite("stamp_jitter_s", self.stamp_jitter_s)


class TimestampChaosMutator:
    """Deterministic mutator injecting timestamp skew/jitter and TF frame dropouts."""

    def __init__(
        self,
        config: TimestampChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "process_timestamp",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)

    @property
    def config(self) -> TimestampChaosConfig:
        """Return the immutable timestamp chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def _is_active(self, sim_time_s: float) -> bool:
        if not self._config.active_windows:
            return True
        epoch_s = self._engine.epoch_s
        return any(w.is_active(sim_time_s, epoch_s) for w in self._config.active_windows)

    def mutate_stamp(self, stamp_s: float, *, sim_time_s: float = 0.0) -> float:
        """Apply configured offset and jitter to ``stamp_s`` when active."""
        base = float(stamp_s)
        if not self._is_active(sim_time_s):
            return base

        jitter = (
            self._rng.uniform(-self._config.stamp_jitter_s, self._config.stamp_jitter_s)
            if self._config.stamp_jitter_s > 0.0
            else 0.0
        )
        mutated = base + self._config.stamp_offset_s + jitter
        if mutated != base:
            self._engine.record(
                sim_time_s,
                "process",
                self._fault_id,
                "skew_stamp",
                {"stamp_s": mutated},
            )
            self._engine.bump("process_stamp_mutated")
        return mutated

    def should_drop_tf(self, frame_id: str, *, sim_time_s: float = 0.0) -> bool:
        """Return True when ``frame_id`` should be dropped at ``sim_time_s``."""
        if not self._is_active(sim_time_s):
            return False
        if frame_id in self._config.dropped_tf_frames:
            self._engine.record(
                sim_time_s,
                "process",
                self._fault_id,
                "drop_tf",
                {"frame_id": frame_id},
            )
            self._engine.bump("process_tf_dropped")
            return True
        return False

    def mutate_ros_header(self, msg: Any, *, sim_time_s: float = 0.0) -> Any:
        """Mutate ``msg.header.stamp.sec`` and ``.nanosec`` safely if present."""
        header = getattr(msg, "header", None)
        stamp = getattr(header, "stamp", None) if header is not None else None
        if stamp is not None and hasattr(stamp, "sec") and hasattr(stamp, "nanosec"):
            orig_s = float(stamp.sec) + float(stamp.nanosec) * 1e-9
            mutated_s = self.mutate_stamp(orig_s, sim_time_s=sim_time_s)
            total_ns = round(mutated_s * 1_000_000_000)
            sec, nanosec = divmod(total_ns, 1_000_000_000)
            stamp.sec = int(sec)
            stamp.nanosec = int(nanosec)
        return msg


@dataclass(frozen=True, slots=True)
class ProcessFaultSpec:
    """Target specification and sim-time window for a process freeze/terminate fault."""

    process_name: str | None = None
    pid: int | None = None
    action: Literal["freeze", "terminate"] = "freeze"
    window: SimWindow = field(default_factory=lambda: SimWindow(1.0, 2.0))

    def __post_init__(self) -> None:
        if self.action not in _VALID_PROCESS_ACTIONS:
            raise ValueError(f"action must be one of {_VALID_PROCESS_ACTIONS}, got {self.action!r}")
        if self.pid is not None and (
            isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid <= 0
        ):
            raise ValueError(f"pid must be a positive integer when provided, got {self.pid!r}")


class ProcessChaosController:
    """Sim-time controller injecting SIGSTOP/SIGCONT freezes and SIGTERM terminations."""

    def __init__(
        self,
        specs: Sequence[ProcessFaultSpec],
        *,
        signal_fn: Callable[[int, int], None] | None = None,
        pid_resolver: Callable[[str], list[int]] | None = None,
        engine: ChaosEngine | None = None,
    ) -> None:
        self._specs = tuple(specs)
        self._signal_fn: Callable[[int, int], None] = (
            signal_fn if signal_fn is not None else os.kill
        )
        self._pid_resolver = pid_resolver
        self._engine = engine if engine is not None else ChaosEngine()
        self._frozen_by_spec: dict[int, list[int]] = {i: [] for i in range(len(self._specs))}
        self._terminated_by_spec: dict[int, set[int]] = {i: set() for i in range(len(self._specs))}
        self._last_sim_time_s = 0.0

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this controller."""
        return self._engine

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.cleanup()

    def _resolve_pids(self, spec: ProcessFaultSpec) -> list[int]:
        pids: list[int] = []
        if spec.pid is not None:
            pids.append(spec.pid)
        if spec.process_name is not None and self._pid_resolver is not None:
            pids.extend(self._pid_resolver(spec.process_name))
        return list(dict.fromkeys(pids))

    def _send_signal(self, pid: int, sig: int | None, *, ignore_missing: bool = False) -> bool:
        if sig is None:
            return False
        try:
            self._signal_fn(pid, sig)
        except ProcessLookupError:
            if not ignore_missing:
                raise
            return False
        return True

    def tick(self, sim_time_s: float) -> list[str]:
        """Advance process fault state to ``sim_time_s`` and return action labels taken."""
        self._last_sim_time_s = sim_time_s
        epoch_s = self._engine.epoch_s
        actions: list[str] = []
        sigstop = getattr(signal, "SIGSTOP", None)
        sigcont = getattr(signal, "SIGCONT", None)
        sigterm = getattr(signal, "SIGTERM", None)

        for idx, spec in enumerate(self._specs):
            active = spec.window.is_active(sim_time_s, epoch_s)
            if spec.action == "freeze":
                frozen_list = self._frozen_by_spec[idx]
                if active:
                    for pid in self._resolve_pids(spec):
                        if pid in frozen_list:
                            continue
                        if self._send_signal(pid, sigstop):
                            frozen_list.append(pid)
                            self._engine.record(
                                sim_time_s,
                                "process",
                                f"process:{pid}",
                                "freeze",
                                {"pid": pid, "process_name": spec.process_name},
                            )
                            self._engine.bump("process_frozen")
                            actions.append(f"freeze:{pid}")
                elif frozen_list:
                    for pid in frozen_list:
                        if self._send_signal(pid, sigcont, ignore_missing=True):
                            self._engine.record(
                                sim_time_s,
                                "process",
                                f"process:{pid}",
                                "resume",
                                {"pid": pid, "process_name": spec.process_name},
                            )
                            self._engine.bump("process_resumed")
                            actions.append(f"resume:{pid}")
                    frozen_list.clear()
            elif active:
                terminated = self._terminated_by_spec[idx]
                for pid in self._resolve_pids(spec):
                    if pid in terminated:
                        continue
                    if self._send_signal(pid, sigterm):
                        terminated.add(pid)
                        self._engine.record(
                            sim_time_s,
                            "process",
                            f"process:{pid}",
                            "terminate",
                            {"pid": pid, "process_name": spec.process_name},
                        )
                        self._engine.bump("process_terminated")
                        actions.append(f"terminate:{pid}")

        return actions

    def cleanup(self) -> None:
        """Resume every still-frozen PID via ``SIGCONT``."""
        sigcont = getattr(signal, "SIGCONT", None)
        resumed: set[int] = set()
        for idx, frozen_list in self._frozen_by_spec.items():
            spec = self._specs[idx]
            for pid in frozen_list:
                if pid in resumed:
                    continue
                if self._send_signal(pid, sigcont, ignore_missing=True):
                    self._engine.record(
                        self._last_sim_time_s,
                        "process",
                        f"process:{pid}",
                        "resume",
                        {"pid": pid, "process_name": spec.process_name},
                    )
                    self._engine.bump("process_resumed")
                resumed.add(pid)
            frozen_list.clear()


@dataclass(frozen=True, slots=True)
class ComputeStressConfig:
    """Configuration for bounded CPU duty-cycle and memory pressure stress."""

    cpu_workers: int = 0
    cpu_duty_cycle: float = 0.5
    memory_mb: int = 0
    allow_high_memory: bool = False
    window: SimWindow = field(default_factory=lambda: SimWindow(1.0, 2.0))

    def __post_init__(self) -> None:
        _validate_non_negative_int("cpu_workers", self.cpu_workers)
        _validate_probability("cpu_duty_cycle", self.cpu_duty_cycle)
        _validate_non_negative_int("memory_mb", self.memory_mb)
        if self.memory_mb > _MAX_SAFE_MEMORY_MB and not self.allow_high_memory:
            raise ValueError(
                f"memory_mb={self.memory_mb} exceeds safety cap {_MAX_SAFE_MEMORY_MB} MB; "
                "set allow_high_memory=True to override"
            )


class ComputeStressController:
    """Sim-time bounded CPU worker and memory allocation stress controller."""

    def __init__(
        self,
        config: ComputeStressConfig,
        *,
        engine: ChaosEngine | None = None,
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine()
        self._active = False
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._memory_buf: bytearray | None = None
        self._last_sim_time_s = 0.0
        atexit.register(self.cleanup)
        self._atexit_registered = True

    @property
    def config(self) -> ComputeStressConfig:
        """Return the immutable compute stress configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this controller."""
        return self._engine

    @property
    def effective_cpu_workers(self) -> int:
        """Return clamped worker count leaving headroom for the host/simulator."""
        if self._config.cpu_workers <= 0:
            return 0
        cap = max(1, (os.cpu_count() or 2) - 2)
        return min(self._config.cpu_workers, cap)

    @property
    def is_active(self) -> bool:
        """Return True while stress workers or memory allocation are active."""
        return self._active

    @property
    def allocated_bytes(self) -> int:
        """Return number of bytes currently held in the stress buffer."""
        return len(self._memory_buf) if self._memory_buf is not None else 0

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.cleanup()

    def _start_stress(self) -> None:
        self._stop_event.clear()
        workers = self.effective_cpu_workers
        for idx in range(workers):
            thread = threading.Thread(
                target=_cpu_stress_worker,
                args=(self._config.cpu_duty_cycle, self._stop_event),
                name=f"marionette-cpu-stress-{idx}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

        if self._config.memory_mb > 0:
            size_bytes = self._config.memory_mb * 1024 * 1024
            buf = bytearray(size_bytes)
            if size_bytes > 0:
                buf[0] = 1
                buf[-1] = 1
            self._memory_buf = buf

        self._active = True

    def _stop_stress(self) -> None:
        self._stop_event.set()
        for thread in self._threads:
            thread.join(timeout=_THREAD_JOIN_TIMEOUT_S)
        self._threads.clear()
        self._memory_buf = None
        self._active = False

    def tick(self, sim_time_s: float) -> list[str]:
        """Activate or deactivate CPU/memory stress based on ``sim_time_s``."""
        self._last_sim_time_s = sim_time_s
        in_window = self._config.window.is_active(sim_time_s, self._engine.epoch_s)
        if in_window and not self._active:
            self._start_stress()
            self._engine.record(
                sim_time_s,
                "process",
                "compute_stress",
                "activate",
                {
                    "cpu_workers": len(self._threads),
                    "memory_mb": self._config.memory_mb,
                },
            )
            self._engine.bump("compute_stress_activated")
            return ["compute_stress_start"]

        if not in_window and self._active:
            self._stop_stress()
            self._engine.record(
                sim_time_s,
                "process",
                "compute_stress",
                "deactivate",
            )
            self._engine.bump("compute_stress_deactivated")
            return ["compute_stress_stop"]

        return []

    def cleanup(self) -> None:
        """Stop all worker threads, free allocated memory, and unregister ``atexit``."""
        was_active = self._active or bool(self._threads) or self._memory_buf is not None
        self._stop_stress()
        if was_active:
            self._engine.record(
                self._last_sim_time_s,
                "process",
                "compute_stress",
                "cleanup",
            )
        if self._atexit_registered:
            atexit.unregister(self.cleanup)
            self._atexit_registered = False
