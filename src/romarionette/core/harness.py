"""Sim-time test harness helpers, offline backend, bag inspection, and session managers."""

from __future__ import annotations

import math
import os
import subprocess
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from types import TracebackType
from typing import Any, Protocol, runtime_checkable

from romarionette.core.expectations import (
    ExpectationFacade,
    ExpectationFailure,
    ExpectationLedger,
)
from romarionette.core.invariants import PostStepInvariantAuditor
from romarionette.core.profiler import TelemetrySample
from romarionette.core.recorder import MARKER_TOPIC, RecordedEvent
from romarionette.core.runner import ScenarioSequence
from romarionette.core.schema import TestingInvariantsConfig
from romarionette.core.sim_bridge import Pose
from romarionette.core.visual_evidence import (
    EvidenceRecorder,
    FailureCallout,
    HudSnapshot,
    MapShape,
)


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

    def publish_cmd_vel(self, vx: float, vy: float, wz: float) -> bool:
        """Record the last commanded velocity tuple in memory."""
        self.last_cmd_vel = (float(vx), float(vy), float(wz))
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


class MarionetteSimHelper:
    """High-level sim-time synchronization, control, and forensics helper."""

    def __init__(
        self,
        backend: SimBackend,
        *,
        progress_fn: Callable[[str], None] | None = None,
        heartbeat_wall_s: float = 5.0,
        invariants_config: TestingInvariantsConfig | None = None,
        expectation_ledger: ExpectationLedger | None = None,
        map_shapes: list[MapShape] | None = None,
        evidence_sample_dt_s: float = 0.1,
        evidence_max_frames: int = 600,
    ) -> None:
        self._backend: SimBackend = backend
        self.metrics: dict[str, float] = {}
        self.timeline: list[dict[str, object]] = []
        self.telemetry_samples: list[TelemetrySample] = []
        self.stage_timings: dict[str, float] = {}
        self._progress_fn = progress_fn
        self._heartbeat_wall_s = max(0.2, float(heartbeat_wall_s))
        self._current_stage = "default"
        self._wall_start = time.monotonic()
        self._last_forensics: dict[str, object] | None = None
        self.expectation_ledger: ExpectationLedger = (
            expectation_ledger if expectation_ledger is not None else ExpectationLedger()
        )
        self.expect: ExpectationFacade = ExpectationFacade(self, self.expectation_ledger)
        self._invariants_auditor = PostStepInvariantAuditor(invariants_config)
        self.evidence_recorder = EvidenceRecorder(map_shapes=map_shapes)
        self.expect.evidence_recorder = self.evidence_recorder
        self._evidence_sample_dt_s = max(0.02, float(evidence_sample_dt_s))
        self._evidence_max_frames = max(10, int(evidence_max_frames))
        self._last_evidence_sim_t: float | None = None
        self._step_counter = 0
        self._step_total = 0
        self._allowed_ros_errors = 0
        self.expect._on_failure = self._on_expectation_failure

    def _on_expectation_failure(self, result: Any) -> None:
        poses = self._snapshot_poses()
        actual_pose = None
        if result.entity and result.entity in poses:
            p = poses[result.entity]
            actual_pose = {"x": p.x, "y": p.y, "yaw": p.yaw}
        callout = FailureCallout(
            label=result.name,
            expected=result.expected,
            actual=result.actual,
            delta=f"{result.delta:.4f}{result.unit}" if result.delta is not None else "",
            entity=result.entity,
            target_pose=result.context.get("target_pose"),
            actual_pose=actual_pose,
            tol_m=result.tolerance if result.unit == "m" else None,
        )
        self.capture_evidence_frame(
            caption=f"FAIL: {result.name}",
            keyframe=True,
            callout=callout,
            step_event="fail",
        )

    def capture_evidence_frame(
        self,
        *,
        caption: str = "",
        keyframe: bool = False,
        hold_s: float = 0.0,
        callout: FailureCallout | None = None,
        image_relpath: str | None = None,
        checks: list[dict[str, Any]] | None = None,
        step_event: str = "motion",
    ) -> None:
        """Record a lightweight telemetry-backed evidence frame into ``evidence_recorder``."""
        summary = self.expectation_ledger.summary()
        hz_map = {
            str(k): float(v) for k, v in (getattr(self._backend, "topic_hz", {}) or {}).items()
        }
        history_fn = getattr(self._backend, "pose_history", None)
        pose_hist = history_fn() if callable(history_fn) else {}
        expected_targets = [
            {
                "entity": r.entity,
                "x": float(r.context["target_pose"]["x"]),
                "y": float(r.context["target_pose"]["y"]),
                "tol_m": float(r.context["target_pose"].get("tol_m", r.tolerance or 0.05)),
            }
            for r in self.expectation_ledger._active_step_expectations
            if isinstance(r.context.get("target_pose"), dict)
        ]
        hud = HudSnapshot(
            sim_time_s=self.sim_time(),
            step_idx=self.expectation_ledger.current_step_idx,
            step_total=self._step_total,
            step_title=self.expectation_ledger.current_step_title,
            rtf=self._rtf(),
            topic_hz=hz_map,
            expectations_passed=summary["passed"],
            expectations_failed=summary["failed"],
            ros_errors=summary["invariants_failed"],
        )
        self.evidence_recorder.record(
            sim_time_s=self.sim_time(),
            hud=hud,
            poses=self._snapshot_poses(),
            pose_history=pose_hist,
            keyframe=keyframe,
            hold_s=hold_s,
            caption=caption,
            callout=callout,
            image_relpath=image_relpath,
            checks=checks,
            expected_targets=expected_targets,
            step_event=step_event,
        )
        self._last_evidence_sim_t = self.sim_time()

    def set_total_steps(self, total: int) -> None:
        """Set expected total step count for timeline/evidence HUD overlays."""
        self._step_total = max(0, int(total))

    def allow_ros_errors(self, count: int) -> None:
        """Allow up to ``count`` post-bringup ROS ``[ERROR]``/``[FATAL]`` logs in the active step."""
        self._allowed_ros_errors = max(0, int(count))

    def _snapshot_poses(self) -> dict[str, Pose]:
        all_poses_fn = getattr(self._backend, "all_poses", None)
        if callable(all_poses_fn):
            return dict(all_poses_fn())
        raw = getattr(self._backend, "poses", None)
        if isinstance(raw, dict):
            return dict(raw)
        return {}

    def _log_count(self) -> int:
        lines_fn = getattr(self._backend, "log_lines", None)
        return len(lines_fn()) if callable(lines_fn) else 0

    @contextmanager
    def step(self, title: str, *, audit_invariants: bool = True) -> Iterator[int]:
        """Execute a named scenario step with automatic invariant auditing and timeline events."""
        _validate_non_empty_str(title, "Step title")
        self._step_counter += 1
        step_idx = self._step_counter
        self._allowed_ros_errors = 0
        start_sim_s = self.sim_time()
        start_wall = time.monotonic()
        start_poses = self._snapshot_poses()
        start_log_idx = self._log_count()
        self.expectation_ledger.begin_step(
            step_idx,
            self._step_total,
            title,
            sim_start_s=start_sim_s,
        )
        self._emit_status(
            f"STEP {step_idx} START: {title}", event_type="step_start", step_idx=step_idx
        )
        self.capture_evidence_frame(
            caption=f"START: {title}", keyframe=True, step_event="step_start"
        )
        step_error: str | None = None
        try:
            yield step_idx
            if audit_invariants:
                inv_results = self._invariants_auditor.audit_step(
                    self._backend,
                    step_idx=step_idx,
                    step_title=title,
                    start_sim_s=start_sim_s,
                    end_sim_s=self.sim_time(),
                    start_poses=start_poses,
                    start_log_idx=start_log_idx,
                    allowed_ros_errors=self._allowed_ros_errors,
                )
                failed_invs = []
                for inv in inv_results:
                    self.expectation_ledger.record(inv)
                    if not inv.passed:
                        failed_invs.append(inv)
                if failed_invs:
                    raise ExpectationFailure(failed_invs)
        except BaseException as exc:
            step_error = str(exc)
            self._emit_status(
                f"STEP {step_idx} FAIL: {title} — {step_error}",
                event_type="step_fail",
                step_idx=step_idx,
            )
            raise
        else:
            step_checks = [
                {
                    "name": r.name,
                    "passed": r.passed,
                    "expected": r.expected,
                    "actual": r.actual,
                }
                for r in self.expectation_ledger._active_step_expectations
            ]
            self._emit_status(
                f"STEP {step_idx} END: {title}",
                event_type="step_end",
                step_idx=step_idx,
            )
            self.capture_evidence_frame(
                caption=title,
                keyframe=True,
                checks=step_checks,
                step_event="step_end",
            )
        finally:
            self.expectation_ledger.end_step(
                sim_end_s=self.sim_time(),
                wall_duration_s=time.monotonic() - start_wall,
                passed=(step_error is None),
                error=step_error,
            )

    def _rtf(self) -> float | None:
        fn = getattr(self._backend, "rtf_sample", None)
        if callable(fn):
            val = fn()
            return float(val) if val is not None else None
        return None

    def _emit_status(self, message: str, *, event_type: str = "progress", **data: object) -> None:
        sim_t = self.sim_time()
        wall_t = time.monotonic() - self._wall_start
        rtf = self._rtf()
        rss_mb = _sample_rss_mb()
        self.timeline.append(
            {
                "event": event_type,
                "stage": self._current_stage,
                "sim_time": round(sim_t, 4),
                "wall_time": round(wall_t, 4),
                "rtf": round(rtf, 3) if rtf is not None else None,
                "message": message,
                **data,
            }
        )
        hz_map = dict(getattr(self._backend, "topic_hz", {}) or {})
        self.telemetry_samples.append(
            TelemetrySample(
                sim_time=sim_t,
                wall_time=wall_t,
                stage=self._current_stage,
                rtf=rtf,
                node_rss_mb={"pytest": rss_mb} if rss_mb is not None else {},
                node_hz={k: float(v) for k, v in hz_map.items()},
            )
        )
        if self._progress_fn is not None:
            parts = [f"t={sim_t:.2f}s"]
            if rtf is not None:
                parts.append(f"RTF={rtf:.2f}")
            if rss_mb is not None:
                parts.append(f"RSS={rss_mb:.0f}MB")
            self._progress_fn(f"[marionette]   [{' | '.join(parts)}] {message}")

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
        description: str | None = None,
    ) -> bool:
        """Advance backend via ``spin_once`` until ``target_t`` or ``predicate()`` holds."""
        stalled_spins = 0
        start_t = self._backend.sim_time()
        last_hb = time.monotonic()
        while self._backend.sim_time() + _SIM_EPS < target_t:
            before = self._backend.sim_time()
            remaining = target_t - before
            step = min(self._step_dt(), remaining) if remaining > 0.0 else self._step_dt()
            self._backend.spin_once(step)
            after = self._backend.sim_time()

            # Continuous 10 Hz sim-time sampling for smooth video motion.
            if (
                self.expectation_ledger.current_step_idx > 0
                and len(self.evidence_recorder.frames) < self._evidence_max_frames
                and (
                    self._last_evidence_sim_t is None
                    or after - self._last_evidence_sim_t >= self._evidence_sample_dt_s - _SIM_EPS
                )
            ):
                self.capture_evidence_frame(
                    caption=description or self.expectation_ledger.current_step_title,
                    keyframe=False,
                    step_event="motion",
                )

            if predicate is not None and predicate():
                return True

            if description and (time.monotonic() - last_hb) >= self._heartbeat_wall_s:
                last_hb = time.monotonic()
                elapsed = after - start_t
                total = target_t - start_t
                self._emit_status(
                    f"... waiting '{description}' ({elapsed:.2f}s / {total:.2f}s sim)",
                    event_type="heartbeat",
                )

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
        fail_log: str | None = None,
        stuck_fn: Callable[[], Any] | None = None,
        stuck_s: float | None = None,
    ) -> float:
        """Spin until ``predicate()`` returns True, aborting early on ``fail_log`` or stall."""
        timeout = _validate_non_negative_finite(sim_timeout_s, "sim_timeout_s")
        start_t = self._backend.sim_time()
        if predicate():
            return start_t

        start_log_idx = self._log_count()
        last_val = stuck_fn() if callable(stuck_fn) else None
        last_change_t = start_t
        stuck_limit = (
            _validate_non_negative_finite(stuck_s, "stuck_s") if stuck_s is not None else None
        )

        def _check() -> bool:
            nonlocal last_val, last_change_t
            if predicate():
                return True
            if fail_log:
                lines_fn = getattr(self._backend, "log_lines", None)
                lines = list(lines_fn())[start_log_idx:] if callable(lines_fn) else []
                for line in lines:
                    if fail_log in line:
                        raise AssertionError(
                            f"Aborted waiting for {description!r} (problem_logged): {line}"
                        )
            if callable(stuck_fn) and stuck_limit is not None:
                cur_val = stuck_fn()
                now_t = self._backend.sim_time()
                if cur_val != last_val:
                    last_val = cur_val
                    last_change_t = now_t
                elif now_t - last_change_t >= stuck_limit - _SIM_EPS:
                    raise AssertionError(
                        f"Aborted waiting for {description!r} (stuck): value {cur_val!r} "
                        f"unchanged for {now_t - last_change_t:.3f}s sim-time"
                    )
            return False

        target_t = start_t + timeout
        matched = self._spin_until(
            target_t=target_t,
            predicate=_check,
            description=description,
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

    def run_sequence(
        self,
        seq: ScenarioSequence,
        *,
        audit_invariants: bool = False,
    ) -> dict[str, float]:
        """Run a ``ScenarioSequence`` while recording steps, timeline events, and evidence frames."""
        stages = getattr(seq, "_stages", [])
        total_steps = sum(len(steps) for _, steps in stages)
        if total_steps > 0:
            self.set_total_steps(total_steps)
        stage_timings: dict[str, float] = {}
        for stage_name, steps in stages:
            stage_start = self.sim_time()
            self._emit_status(f"[stage:{stage_name}] start", event_type="stage_start")
            for label, fn in steps:
                with self.step(f"{stage_name}:{label}", audit_invariants=audit_invariants):
                    fn()
            elapsed = self.sim_time() - stage_start
            stage_timings[stage_name] = elapsed
            self._emit_status(
                f"[stage:{stage_name}] end ({elapsed:.2f}s sim)",
                event_type="stage_end",
            )
        self.stage_timings.update(stage_timings)
        return stage_timings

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
        """Capture a JSON-serializable snapshot of sim time, metrics, poses, and topic stats."""
        poses: dict[str, dict[str, float] | None] = {}
        if entities:
            for entity in entities:
                pose = self._backend.pose(entity)
                poses[entity] = asdict(pose) if pose is not None else None
        else:
            all_poses_fn = getattr(self._backend, "all_poses", None)
            if callable(all_poses_fn):
                for entity, pose in all_poses_fn().items():
                    poses[entity] = asdict(pose)
        counts_fn = getattr(self._backend, "topic_counts", None)
        history_fn = getattr(self._backend, "pose_history", None)
        return {
            "sim_time": self.sim_time(),
            "metrics": dict(self.metrics),
            "poses": poses,
            "pose_history": history_fn() if callable(history_fn) else {},
            "last_cmd_vel": getattr(self._backend, "last_cmd_vel", None),
            "stage_timings": dict(self.stage_timings),
            "topic_hz": dict(getattr(self._backend, "topic_hz", {}) or {}),
            "topic_counts": counts_fn() if callable(counts_fn) else {},
            "rtf": self._rtf(),
            "rss_mb": _sample_rss_mb(),
        }

    def latest_forensics(self) -> dict[str, object]:
        """Return pre-teardown forensics snapshot captured before ``isolation_scope`` resets."""
        if self._last_forensics is not None:
            return dict(self._last_forensics)
        return self.capture_forensics()

    def assert_converges(
        self,
        entity: str,
        target: Pose,
        *,
        xy_tol: float,
        sim_timeout_s: float,
        hold_s: float = 0.0,
        max_drift_m: float = 0.02,
    ) -> float:
        """Wait for ``entity`` to reach ``target`` within ``xy_tol`` and optionally hold steady."""
        start_t = self.sim_time()
        self.wait_until(
            lambda: (
                (p := self._backend.pose(entity)) is not None
                and math.hypot(p.x - target.x, p.y - target.y) <= xy_tol
            ),
            sim_timeout_s=sim_timeout_s,
            description=f"{entity} converging to ({target.x:.2f},{target.y:.2f})",
        )
        converge_s = self.sim_time() - start_t
        self.metrics[f"{entity}.convergence_s"] = converge_s
        self.assert_pose_within(entity, target, xy_tol=xy_tol)
        if hold_s > 0.0:
            self.assert_no_drift(entity, duration_s=hold_s, max_drift_m=max_drift_m)
        return converge_s

    def assert_topic_active(
        self, topic: str, *, min_messages: int = 2, duration_s: float = 1.0
    ) -> int:
        """Assert ``topic`` message count increases by at least ``min_messages`` over sim-time."""
        counts_fn = getattr(self._backend, "topic_message_count", None)
        if not callable(counts_fn):
            raise NotImplementedError("Backend does not support topic_message_count().")
        before = int(counts_fn(topic))
        self.wait_sim(duration_s)
        delta = int(counts_fn(topic)) - before
        self.metrics[f"{topic}.delta_msgs"] = float(delta)
        if delta < min_messages:
            raise AssertionError(
                f"Topic {topic!r} received {delta} msgs in {duration_s:.2f}s sim "
                f"(expected >= {min_messages})."
            )
        return delta

    def zero_cmd_vel(self) -> bool:
        """Publish zero velocity command if supported by the backend."""
        fn = getattr(self._backend, "publish_cmd_vel", None)
        if callable(fn):
            return bool(fn(0.0, 0.0, 0.0))
        return False

    def reset_topic_cache(self) -> float:
        """Clear cached topic messages on the backend and return current ``sim_time`` cutoff."""
        fn = getattr(self._backend, "clear_topic_cache", None)
        if callable(fn):
            fn()
        return self.sim_time()

    @contextmanager
    def isolation_scope(
        self,
        entity_poses: dict[str, Pose] | None = None,
        *,
        zero_vel: bool = True,
    ) -> Iterator[float]:
        """4-layer warm-sim reset context: zero vel -> pause -> teleport -> clear cache -> unpause."""
        if zero_vel:
            self.zero_cmd_vel()
        self._backend.pause()
        if entity_poses:
            for entity, pose in entity_poses.items():
                self._backend.set_entity_pose(entity, pose)
        cutoff = self.reset_topic_cache()
        self._backend.unpause()
        if entity_poses:
            summary = ", ".join(f"{k}=({v.x:.2f},{v.y:.2f})" for k, v in entity_poses.items())
            self._emit_status(f"isolation_scope: reset {summary}", event_type="isolation_scope")
        try:
            yield cutoff
        finally:
            self._last_forensics = self.capture_forensics()
            if zero_vel:
                self.zero_cmd_vel()
            self.reset_topic_cache()
            self._backend.unpause()

    def wait_for_topic(self, topic: str, timeout_s: float) -> float:
        """Wait in sim-time until ``topic`` has been seen on the backend."""
        _validate_non_empty_str(topic, "topic")
        timeout = _validate_non_negative_finite(timeout_s, "timeout_s")
        target_t = self.sim_time() + timeout
        self._spin_until(
            target_t=target_t,
            predicate=lambda: self._backend.topic_age_s(topic) is not None,
            description=f"topic {topic}",
            on_stall=lambda now: TimeoutError(f"Topic {topic!r} not seen at sim_time={now:.3f}."),
        )
        if self._backend.topic_age_s(topic) is None:
            raise TimeoutError(f"Timed out waiting for topic {topic!r} after {timeout:.3f}s sim.")
        return self.sim_time()

    def wait_for_fresh_message(
        self,
        topic: str,
        *,
        after_sim_s: float,
        timeout_s: float,
    ) -> Any:
        """Wait in sim-time until a message newer than ``after_sim_s`` arrives on ``topic``."""
        _validate_non_empty_str(topic, "topic")
        timeout = _validate_non_negative_finite(timeout_s, "timeout_s")
        latest_fn = getattr(self._backend, "latest_message", None)
        if not callable(latest_fn):
            raise NotImplementedError("Backend does not support latest_message().")

        def _is_fresh() -> bool:
            item = latest_fn(topic)
            return item is not None and float(item[0]) > after_sim_s

        target_t = self.sim_time() + timeout
        self._spin_until(
            target_t=target_t,
            predicate=_is_fresh,
            on_stall=lambda now: TimeoutError(
                f"No fresh message on {topic!r} > {after_sim_s:.3f}s at sim_time={now:.3f}."
            ),
        )
        item = latest_fn(topic)
        if item is None or float(item[0]) <= after_sim_s:
            raise TimeoutError(f"Timed out waiting for fresh message on {topic!r}.")
        return item[1]

    def wait_for_ready(
        self,
        readiness: Any,
        *,
        abort_check: Callable[[], str | None] | None = None,
    ) -> float:
        """Wait in sim-time for configured readiness topics, TF frames, and optional abort check."""
        timeout = _validate_non_negative_finite(
            float(getattr(readiness, "sim_timeout_s", 20.0)), "sim_timeout_s"
        )
        topics = list(getattr(readiness, "topics", ()))
        tf_frames = list(getattr(readiness, "tf_frames", ()))
        tf_fn = getattr(self._backend, "tf_available", None)

        def _ready() -> bool:
            if abort_check is not None:
                reason = abort_check()
                if reason:
                    raise RuntimeError(f"Readiness aborted: {reason}")
            if any(self._backend.topic_age_s(topic) is None for topic in topics):
                return False
            if tf_frames and callable(tf_fn):
                for pair in tf_frames:
                    if not tf_fn(pair[0], pair[1]):
                        return False
            return True

        target_t = self.sim_time() + timeout
        self._spin_until(
            target_t=target_t,
            predicate=_ready,
            on_stall=lambda now: TimeoutError(f"Readiness stalled at sim_time={now:.3f}."),
        )
        if not _ready():
            raise TimeoutError(f"Readiness timed out after {timeout:.3f}s sim-time.")
        return self.sim_time()

    def assert_topic_hz(self, topic: str, min_hz: float, *, window_s: float = 2.0) -> float:
        """Assert ``topic`` rate meets ``min_hz`` based on observed backend message rates."""
        rates = getattr(self._backend, "topic_hz", {})
        actual = float(rates.get(topic, 0.0))
        self.metrics[f"{topic}.hz"] = actual
        if actual < min_hz:
            raise AssertionError(
                f"Topic {topic!r} Hz {actual:.2f} < min_hz {min_hz:.2f} over {window_s:.1f}s."
            )
        return actual

    def assert_latency_within(self, topic: str, max_ms: float) -> float:
        """Assert latest age/latency on ``topic`` is within ``max_ms`` milliseconds."""
        age_s = self._backend.topic_age_s(topic)
        if age_s is None:
            raise AssertionError(f"Topic {topic!r} has no observed messages.")
        latency_ms = age_s * 1000.0
        self.metrics[f"{topic}.latency_ms"] = latency_ms
        if latency_ms > max_ms:
            raise AssertionError(
                f"Topic {topic!r} latency {latency_ms:.2f}ms > max_ms {max_ms:.2f}ms."
            )
        return latency_ms

    def assert_lifecycle_active(self, node: str, *, timeout_s: float = 5.0) -> None:
        """Assert managed lifecycle ``node`` reaches the ``active`` state within ``timeout_s``."""
        fn = getattr(self._backend, "lifecycle_state", None)
        if not callable(fn):
            raise NotImplementedError("Backend does not support lifecycle_state().")
        target_t = self.sim_time() + _validate_non_negative_finite(timeout_s, "timeout_s")
        self._spin_until(
            target_t=target_t,
            predicate=lambda: fn(node) == "active",
            on_stall=lambda now: TimeoutError(f"Lifecycle {node!r} stalled at {now:.3f}s."),
        )
        if fn(node) != "active":
            raise AssertionError(f"Node {node!r} lifecycle state is {fn(node)!r}, expected active.")

    def assert_pose_within(
        self,
        entity: str,
        target: Pose,
        *,
        xy_tol: float,
        yaw_tol: float | None = None,
    ) -> Pose:
        """Assert ``entity`` pose is within ``xy_tol`` (and optional ``yaw_tol``) of ``target``."""
        pose = self._backend.pose(entity)
        if pose is None:
            raise AssertionError(f"Pose unavailable for entity {entity!r}.")
        dist = math.hypot(pose.x - target.x, pose.y - target.y)
        if dist > xy_tol:
            raise AssertionError(f"{entity!r} XY error {dist:.4f}m > tol {xy_tol:.4f}m.")
        if yaw_tol is not None:
            dyaw = abs(math.atan2(math.sin(pose.yaw - target.yaw), math.cos(pose.yaw - target.yaw)))
            if dyaw > yaw_tol:
                raise AssertionError(f"{entity!r} yaw error {dyaw:.4f}rad > tol {yaw_tol:.4f}rad.")
        return pose

    def assert_no_drift(self, entity: str, *, duration_s: float, max_drift_m: float) -> float:
        """Assert ``entity`` moves no more than ``max_drift_m`` over ``duration_s`` sim-time."""
        start = self._backend.pose(entity)
        if start is None:
            raise AssertionError(f"Pose unavailable for entity {entity!r}.")
        self.wait_sim(duration_s)
        end = self._backend.pose(entity)
        if end is None:
            raise AssertionError(f"Pose unavailable for entity {entity!r} after wait.")
        drift = math.hypot(end.x - start.x, end.y - start.y)
        self.metrics[f"{entity}.drift_m"] = drift
        if drift > max_drift_m:
            raise AssertionError(f"{entity!r} drifted {drift:.4f}m > {max_drift_m:.4f}m.")
        return drift

    def assert_no_slip(
        self, entity: str, expected_dist_m: float, *, max_slip_ratio: float
    ) -> float:
        """Assert distance delta on ``entity`` stays within ``max_slip_ratio`` of expected."""
        actual = self.metrics.get(f"{entity}.distance_m", expected_dist_m)
        if expected_dist_m <= 0.0:
            raise ValueError("expected_dist_m must be > 0.")
        slip_ratio = abs(expected_dist_m - actual) / expected_dist_m
        self.metrics[f"{entity}.slip_ratio"] = slip_ratio
        if slip_ratio > max_slip_ratio:
            raise AssertionError(f"{entity!r} slip ratio {slip_ratio:.3f} > {max_slip_ratio:.3f}.")
        return slip_ratio

    def assert_moving(self, entity: str, *, duration_s: float, min_dist_m: float) -> float:
        """Assert ``entity`` moves at least ``min_dist_m`` over ``duration_s`` sim-time."""
        start = self._backend.pose(entity)
        if start is None:
            raise AssertionError(f"Pose unavailable for entity {entity!r}.")
        self.wait_sim(duration_s)
        end = self._backend.pose(entity)
        if end is None:
            raise AssertionError(f"Pose unavailable for entity {entity!r} after wait.")
        dist = math.hypot(end.x - start.x, end.y - start.y)
        self.metrics[f"{entity}.distance_m"] = dist
        if dist < min_dist_m:
            raise AssertionError(f"{entity!r} moved {dist:.4f}m < min_dist_m {min_dist_m:.4f}m.")
        return dist

    def assert_separation(self, entity_a: str, entity_b: str, *, min_dist_m: float) -> float:
        """Assert Euclidean XY separation between two entities is at least ``min_dist_m``."""
        pose_a = self._backend.pose(entity_a)
        pose_b = self._backend.pose(entity_b)
        if pose_a is None or pose_b is None:
            raise AssertionError(f"Pose unavailable for {entity_a!r} or {entity_b!r}.")
        dist = math.hypot(pose_a.x - pose_b.x, pose_a.y - pose_b.y)
        if dist < min_dist_m:
            raise AssertionError(
                f"Separation between {entity_a!r} and {entity_b!r} is {dist:.4f}m < {min_dist_m:.4f}m."
            )
        return dist

    def assert_holds_for(
        self, predicate: Callable[[], bool], *, duration_s: float, message: str = ""
    ) -> None:
        """Assert ``predicate()`` remains ``True`` for the entire ``duration_s`` sim-time."""
        end_t = self.sim_time() + _validate_non_negative_finite(duration_s, "duration_s")
        dt = self._step_dt()
        while True:
            if not predicate():
                raise AssertionError(
                    message or f"Predicate failed at sim_time={self.sim_time():.3f}s."
                )
            if self.sim_time() >= end_t - _SIM_EPS:
                return
            self._backend.spin_once(min(dt, end_t - self.sim_time()))

    def assert_rtf_above(self, min_rtf: float, *, samples: Sequence[float]) -> float:
        """Assert the minimum real-time factor sample meets ``min_rtf``."""
        if not samples:
            raise ValueError("samples must not be empty.")
        min_observed = min(float(v) for v in samples)
        self.metrics["rtf_min"] = min_observed
        if min_observed < min_rtf:
            raise AssertionError(f"RTF {min_observed:.3f} < min_rtf {min_rtf:.3f}.")
        return min_observed

    def record_series_metrics(self, prefix: str, values: Sequence[float]) -> dict[str, float]:
        """Compute and record ``min``, ``max``, ``mean``, and ``p95`` under ``prefix.*``."""
        if not values:
            raise ValueError("values must not be empty.")
        ordered = sorted(float(v) for v in values)
        n = len(ordered)
        p95_idx = min(n - 1, max(0, math.ceil(0.95 * n) - 1))
        stats = {
            f"{prefix}.min": ordered[0],
            f"{prefix}.max": ordered[-1],
            f"{prefix}.mean": sum(ordered) / n,
            f"{prefix}.p95": ordered[p95_idx],
        }
        self.metrics.update(stats)
        return stats

    def sim_log_text(self) -> str:
        """Return joined simulation log text if supported by the backend."""
        fn = getattr(self._backend, "log_lines", None)
        if not callable(fn):
            return ""
        return "\n".join(fn())

    def assert_log_absent(self, pattern: str) -> None:
        """Assert substring ``pattern`` does not appear in simulation logs."""
        text = self.sim_log_text()
        if pattern in text:
            raise AssertionError(f"Unexpected log pattern found: {pattern!r}")

    def note_event(self, label: str, metadata: dict[str, object] | None = None) -> RecordedEvent:
        """Create and return a ``/marionette/marker`` event tagged at current ``sim_time``."""
        _validate_non_empty_str(label, "label")
        payload: dict[str, object] = {"label": label}
        if metadata is not None:
            payload["metadata"] = dict(metadata)
        return RecordedEvent(sim_time=self.sim_time(), topic=MARKER_TOPIC, payload=payload)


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
