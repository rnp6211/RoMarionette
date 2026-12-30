"""Expectation-vs-reality contract ledger, soft assertions, and structured failures."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

_LOG_TIME_RE = re.compile(r"\[t=([0-9]+(?:\.[0-9]+)?)\]")


def _extract_log_sim_time(line: str) -> float | None:
    """Extract optional ``[t=12.34]`` sim-time prefix from a ROS log line."""
    match = _LOG_TIME_RE.search(line)
    if match is None:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _yaw_error(actual_yaw: float, target_yaw: float) -> float:
    """Return shortest absolute angular distance in radians."""
    diff = actual_yaw - target_yaw
    return abs(math.atan2(math.sin(diff), math.cos(diff)))


@dataclass(frozen=True, slots=True)
class ExpectationResult:
    """Structured record comparing an expected condition against observed reality."""

    name: str
    passed: bool
    expected: str
    actual: str
    delta: float | None = None
    unit: str = ""
    tolerance: float | None = None
    sim_time_s: float = 0.0
    step_idx: int = 0
    step_title: str = ""
    entity: str | None = None
    topic: str | None = None
    severity: str = "error"  # "error" | "invariant" | "warning"
    context: dict[str, Any] = field(default_factory=dict)

    def format_block(self) -> str:
        """Format a human-readable EXPECTED / ACTUAL / DELTA / CONTEXT diagnostic block."""
        status = "PASS" if self.passed else "FAIL"
        lines = [
            f"[{status}] {self.name} (step {self.step_idx}: {self.step_title}, t={self.sim_time_s:.2f}s)"
        ]
        lines.append(f"  EXPECTED: {self.expected}")
        lines.append(f"  ACTUAL:   {self.actual}")
        if self.delta is not None:
            tol_str = f" (tol={self.tolerance:g}{self.unit})" if self.tolerance is not None else ""
            lines.append(f"  DELTA:    {self.delta:.4f}{self.unit}{tol_str}")
        if self.entity:
            lines.append(f"  ENTITY:   {self.entity}")
        if self.topic:
            lines.append(f"  TOPIC:    {self.topic}")
        if self.context and not self.passed:
            ctx_parts = []
            if self.context.get("poses"):
                ctx_parts.append(f"poses={self.context['poses']}")
            if self.context.get("last_cmd_vel") is not None:
                ctx_parts.append(f"last_cmd_vel={self.context['last_cmd_vel']}")
            if self.context.get("topic_hz"):
                ctx_parts.append(f"topic_hz={self.context['topic_hz']}")
            if ctx_parts:
                lines.append(f"  CONTEXT:  {'; '.join(ctx_parts)}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class StepRecord:
    """Structured record for a single named scenario step."""

    step_idx: int
    step_total: int
    title: str
    sim_start_s: float
    sim_end_s: float
    sim_duration_s: float
    wall_duration_s: float
    passed: bool
    expectations: list[ExpectationResult] = field(default_factory=list)
    invariants: list[ExpectationResult] = field(default_factory=list)
    error: str | None = None


class ExpectationFailure(AssertionError):
    """AssertionError carrying one or more failed ``ExpectationResult`` entries."""

    def __init__(self, results: list[ExpectationResult] | tuple[ExpectationResult, ...]) -> None:
        self.results: tuple[ExpectationResult, ...] = tuple(results)
        header = (
            f"{len(self.results)} expectation(s) failed:"
            if len(self.results) != 1
            else "Expectation failed:"
        )
        body = "\n\n".join(res.format_block() for res in self.results)
        super().__init__(f"{header}\n{body}")


class ExpectationLedger:
    """Append-only collector for expectations, post-step invariants, and scenario steps."""

    def __init__(self) -> None:
        self.results: list[ExpectationResult] = []
        self.steps: list[StepRecord] = []
        self.current_step_idx: int = 0
        self.current_step_total: int = 0
        self.current_step_title: str = ""
        self._active_step_start_sim_s: float = 0.0
        self._active_step_expectations: list[ExpectationResult] = []
        self._active_step_invariants: list[ExpectationResult] = []

    def begin_step(
        self,
        step_idx: int,
        step_total: int,
        title: str,
        *,
        sim_start_s: float,
    ) -> None:
        """Start tracking expectations and invariants for a new step."""
        self.current_step_idx = step_idx
        self.current_step_total = step_total
        self.current_step_title = title
        self._active_step_start_sim_s = float(sim_start_s)
        self._active_step_expectations = []
        self._active_step_invariants = []

    def record(self, result: ExpectationResult) -> ExpectationResult:
        """Append ``result`` to the ledger and current step bucket."""
        self.results.append(result)
        if result.severity == "invariant":
            self._active_step_invariants.append(result)
        else:
            self._active_step_expectations.append(result)
        return result

    def end_step(
        self,
        *,
        sim_end_s: float,
        wall_duration_s: float,
        passed: bool,
        error: str | None = None,
    ) -> StepRecord:
        """Finalize the active step and append a ``StepRecord``."""
        record = StepRecord(
            step_idx=self.current_step_idx,
            step_total=self.current_step_total,
            title=self.current_step_title,
            sim_start_s=self._active_step_start_sim_s,
            sim_end_s=float(sim_end_s),
            sim_duration_s=max(0.0, float(sim_end_s) - self._active_step_start_sim_s),
            wall_duration_s=max(0.0, float(wall_duration_s)),
            passed=bool(passed),
            expectations=list(self._active_step_expectations),
            invariants=list(self._active_step_invariants),
            error=error,
        )
        self.steps.append(record)
        self._active_step_expectations = []
        self._active_step_invariants = []
        return record

    def has_expectations(self) -> bool:
        """Return True if at least one explicit (non-invariant) expectation was recorded."""
        return any(r.severity != "invariant" for r in self.results)

    def failed_results(self) -> list[ExpectationResult]:
        """Return all failed expectation and invariant results."""
        return [r for r in self.results if not r.passed]

    def summary(self) -> dict[str, int]:
        """Return pass/fail counts across expectations and invariants."""
        expectations = [r for r in self.results if r.severity != "invariant"]
        invariants = [r for r in self.results if r.severity == "invariant"]
        return {
            "total": len(expectations),
            "passed": sum(1 for r in expectations if r.passed),
            "failed": sum(1 for r in expectations if not r.passed),
            "invariants_total": len(invariants),
            "invariants_failed": sum(1 for r in invariants if not r.passed),
            "steps_total": len(self.steps),
            "steps_failed": sum(1 for s in self.steps if not s.passed),
        }

    def to_dict(self) -> dict[str, Any]:
        """Serialize ledger summary, expectations, and invariants to JSON-ready dict."""
        return {
            "summary": self.summary(),
            "has_expectations": self.has_expectations(),
            "expectations": [asdict(r) for r in self.results if r.severity != "invariant"],
            "invariants": [asdict(r) for r in self.results if r.severity == "invariant"],
        }

    def steps_to_list(self) -> list[dict[str, Any]]:
        """Serialize recorded steps to a JSON-ready list."""
        return [asdict(s) for s in self.steps]


class ExpectationFacade:
    """Ergonomic expectation-vs-reality API bound to a ``MarionetteSimHelper`` (or standalone)."""

    def __init__(
        self,
        helper: Any | None = None,
        ledger: ExpectationLedger | None = None,
        evidence_recorder: Any | None = None,
    ) -> None:
        self._helper = helper
        self.ledger = ledger if ledger is not None else ExpectationLedger()
        self.evidence_recorder = evidence_recorder
        self._soft_depth = 0
        self._soft_failures: list[ExpectationResult] = []
        self._on_failure: Any | None = None

    def _sim_time(self) -> float:
        if self._helper is None:
            return 0.0
        return float(self._helper.sim_time())

    def _context(self) -> dict[str, Any]:
        if self._helper is None:
            return {}
        capture = getattr(self._helper, "capture_forensics", None)
        if not callable(capture):
            return {}
        snap = capture()
        return {
            "poses": snap.get("poses", {}),
            "last_cmd_vel": snap.get("last_cmd_vel"),
            "topic_hz": snap.get("topic_hz", {}),
            "rtf": snap.get("rtf"),
        }

    def _commit(self, result: ExpectationResult) -> ExpectationResult:
        self.ledger.record(result)
        if not result.passed:
            if callable(self._on_failure):
                self._on_failure(result)
            if self._soft_depth > 0:
                self._soft_failures.append(result)
            else:
                raise ExpectationFailure([result])
        return result

    @contextmanager
    def soft(self) -> Iterator[None]:
        """Collect all expectation failures within the block and raise once on exit."""
        self._soft_depth += 1
        start_len = len(self._soft_failures)
        try:
            yield
        finally:
            self._soft_depth -= 1
            if self._soft_depth == 0:
                failures = list(self._soft_failures)
                self._soft_failures.clear()
                if failures:
                    raise ExpectationFailure(failures)
            elif len(self._soft_failures) > start_len:
                # Nested soft block defers raising to the outer block.
                pass

    def _make(
        self,
        *,
        name: str,
        passed: bool,
        expected: str,
        actual: str,
        delta: float | None = None,
        unit: str = "",
        tolerance: float | None = None,
        entity: str | None = None,
        topic: str | None = None,
        severity: str = "error",
    ) -> ExpectationResult:
        return ExpectationResult(
            name=name,
            passed=passed,
            expected=expected,
            actual=actual,
            delta=delta,
            unit=unit,
            tolerance=tolerance,
            sim_time_s=self._sim_time(),
            step_idx=self.ledger.current_step_idx,
            step_title=self.ledger.current_step_title,
            entity=entity,
            topic=topic,
            severity=severity,
            context={} if passed else self._context(),
        )

    def _require_helper(self) -> Any:
        if self._helper is None:
            raise RuntimeError("This expectation requires a MarionetteSimHelper backend.")
        return self._helper

    def pose(
        self,
        entity: str,
        target: Any,
        *,
        xy_tol: float = 0.03,
        yaw_tol: float | None = None,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect ``entity`` pose within ``xy_tol`` meters (and optional ``yaw_tol`` rad)."""
        helper = self._require_helper()
        actual_pose = helper._backend.pose(entity)
        name = label or f"pose({entity})"
        if actual_pose is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"({target.x:.3f}, {target.y:.3f}) ±{xy_tol:g}m",
                    actual="missing pose",
                    unit="m",
                    tolerance=xy_tol,
                    entity=entity,
                )
            )
        xy_err = math.hypot(actual_pose.x - target.x, actual_pose.y - target.y)
        passed = xy_err <= xy_tol
        exp_str = f"({target.x:.3f}, {target.y:.3f}) ±{xy_tol:g}m"
        act_str = f"({actual_pose.x:.3f}, {actual_pose.y:.3f})"
        if yaw_tol is not None:
            yaw_err = _yaw_error(actual_pose.yaw, target.yaw)
            passed = passed and (yaw_err <= yaw_tol)
            exp_str += f", yaw={target.yaw:.3f}±{yaw_tol:g}rad"
            act_str += f", yaw={actual_pose.yaw:.3f}rad (Δyaw={yaw_err:.3f}rad)"
        res = self._make(
            name=name,
            passed=passed,
            expected=exp_str,
            actual=act_str,
            delta=xy_err,
            unit="m",
            tolerance=xy_tol,
            entity=entity,
        )
        res.context["target_pose"] = {
            "x": float(target.x),
            "y": float(target.y),
            "yaw": float(getattr(target, "yaw", 0.0)),
            "tol_m": float(xy_tol),
        }
        return self._commit(res)

    def truth_vs_estimated(
        self,
        entity: str,
        estimated: Any,
        *,
        max_pos_m: float = 0.03,
        max_yaw_rad: float = 0.05,
        label: str | None = None,
    ) -> ExpectationResult:
        """Compare ground-truth entity pose against an estimated pose."""
        helper = self._require_helper()
        truth = helper._backend.pose(entity)
        name = label or f"truth_vs_estimated({entity})"
        if truth is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"pos_err <= {max_pos_m:g}m, yaw_err <= {max_yaw_rad:g}rad",
                    actual="ground-truth pose unavailable",
                    unit="m",
                    tolerance=max_pos_m,
                    entity=entity,
                )
            )
        pos_err = math.hypot(estimated.x - truth.x, estimated.y - truth.y)
        yaw_err = _yaw_error(estimated.yaw, truth.yaw)
        passed = pos_err <= max_pos_m and yaw_err <= max_yaw_rad
        return self._commit(
            self._make(
                name=name,
                passed=passed,
                expected=f"pos_err <= {max_pos_m:g}m, yaw_err <= {max_yaw_rad:g}rad",
                actual=f"pos_err={pos_err:.4f}m, yaw_err={yaw_err:.4f}rad",
                delta=pos_err,
                unit="m",
                tolerance=max_pos_m,
                entity=entity,
            )
        )

    def no_drift(
        self,
        entity: str,
        *,
        duration_s: float = 1.0,
        max_drift_m: float = 0.01,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect ``entity`` to stay within ``max_drift_m`` over ``duration_s`` sim-time."""
        helper = self._require_helper()
        helper._drain_backend_callbacks()
        start = helper._backend.pose(entity)
        name = label or f"no_drift({entity})"
        if start is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"drift <= {max_drift_m:g}m over {duration_s:g}s",
                    actual="initial pose missing",
                    unit="m",
                    tolerance=max_drift_m,
                    entity=entity,
                )
            )
        helper.wait_sim(duration_s)
        helper._drain_backend_callbacks()
        end = helper._backend.pose(entity)
        if end is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"drift <= {max_drift_m:g}m over {duration_s:g}s",
                    actual="final pose missing",
                    unit="m",
                    tolerance=max_drift_m,
                    entity=entity,
                )
            )
        drift = math.hypot(end.x - start.x, end.y - start.y)
        return self._commit(
            self._make(
                name=name,
                passed=drift <= max_drift_m,
                expected=f"drift <= {max_drift_m:g}m over {duration_s:g}s",
                actual=f"{drift:.4f}m",
                delta=drift,
                unit="m",
                tolerance=max_drift_m,
                entity=entity,
            )
        )

    def moving(
        self,
        entity: str,
        *,
        duration_s: float = 1.0,
        min_dist_m: float = 0.05,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect ``entity`` to move at least ``min_dist_m`` over ``duration_s`` sim-time."""
        helper = self._require_helper()
        helper._drain_backend_callbacks()
        start = helper._backend.pose(entity)
        name = label or f"moving({entity})"
        if start is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"distance >= {min_dist_m:g}m in {duration_s:g}s",
                    actual="initial pose missing",
                    unit="m",
                    tolerance=min_dist_m,
                    entity=entity,
                )
            )
        helper.wait_sim(duration_s)
        helper._drain_backend_callbacks()
        end = helper._backend.pose(entity)
        if end is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"distance >= {min_dist_m:g}m in {duration_s:g}s",
                    actual="final pose missing",
                    unit="m",
                    tolerance=min_dist_m,
                    entity=entity,
                )
            )
        dist = math.hypot(end.x - start.x, end.y - start.y)
        return self._commit(
            self._make(
                name=name,
                passed=dist >= min_dist_m,
                expected=f"distance >= {min_dist_m:g}m in {duration_s:g}s",
                actual=f"{dist:.4f}m",
                delta=dist - min_dist_m,
                unit="m",
                tolerance=min_dist_m,
                entity=entity,
            )
        )

    def topic_hz(
        self,
        topic: str,
        *,
        min_hz: float = 1.0,
        max_hz: float | None = None,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect observed message rate on ``topic`` within ``[min_hz, max_hz]``."""
        helper = self._require_helper()
        hz_map = getattr(helper._backend, "topic_hz", {}) or {}
        actual_hz = float(hz_map.get(topic, 0.0))
        passed = actual_hz >= min_hz and (max_hz is None or actual_hz <= max_hz)
        exp_str = f">= {min_hz:g}Hz" if max_hz is None else f"[{min_hz:g}, {max_hz:g}]Hz"
        return self._commit(
            self._make(
                name=label or f"topic_hz({topic})",
                passed=passed,
                expected=exp_str,
                actual=f"{actual_hz:.2f}Hz",
                delta=actual_hz - min_hz,
                unit="Hz",
                tolerance=min_hz,
                topic=topic,
            )
        )

    def latency_within(
        self,
        topic: str,
        *,
        max_ms: float = 50.0,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect ``topic`` message age <= ``max_ms`` milliseconds."""
        helper = self._require_helper()
        age_s = helper._backend.topic_age_s(topic)
        name = label or f"latency_within({topic})"
        if age_s is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f"<= {max_ms:g}ms",
                    actual="topic unseen",
                    unit="ms",
                    tolerance=max_ms,
                    topic=topic,
                )
            )
        age_ms = float(age_s) * 1000.0
        return self._commit(
            self._make(
                name=name,
                passed=age_ms <= max_ms,
                expected=f"<= {max_ms:g}ms",
                actual=f"{age_ms:.2f}ms",
                delta=age_ms - max_ms,
                unit="ms",
                tolerance=max_ms,
                topic=topic,
            )
        )

    def rtf_above(self, min_rtf: float = 0.5, *, label: str | None = None) -> ExpectationResult:
        """Expect backend real-time factor >= ``min_rtf``."""
        helper = self._require_helper()
        rtf = helper._rtf()
        name = label or "rtf_above"
        if rtf is None:
            return self._commit(
                self._make(
                    name=name,
                    passed=False,
                    expected=f">= {min_rtf:g}",
                    actual="RTF unavailable",
                    tolerance=min_rtf,
                )
            )
        return self._commit(
            self._make(
                name=name,
                passed=rtf >= min_rtf,
                expected=f">= {min_rtf:g}",
                actual=f"{rtf:.3f}",
                delta=rtf - min_rtf,
                tolerance=min_rtf,
            )
        )

    def log_absent(
        self,
        pattern: str,
        *,
        ignore_bringup_s: float = 3.0,
        label: str | None = None,
    ) -> ExpectationResult:
        """Expect no backend log lines matching ``pattern`` after ``ignore_bringup_s``."""
        helper = self._require_helper()
        lines_fn = getattr(helper._backend, "log_lines", None)
        lines = list(lines_fn()) if callable(lines_fn) else []
        hits: list[str] = []
        for line in lines:
            if pattern not in line:
                continue
            log_t = _extract_log_sim_time(line)
            if log_t is not None and log_t < ignore_bringup_s:
                continue
            hits.append(line)
        return self._commit(
            self._make(
                name=label or f"log_absent({pattern!r})",
                passed=len(hits) == 0,
                expected=f"0 lines matching {pattern!r} (after t={ignore_bringup_s:g}s)",
                actual=f"{len(hits)} match(es): {hits[0]}" if hits else "0 matches",
                delta=float(len(hits)),
            )
        )

    def metric_in_range(
        self,
        name: str,
        actual: float,
        low: float,
        high: float,
        *,
        unit: str = "",
    ) -> ExpectationResult:
        """Expect scalar ``actual`` within inclusive range ``[low, high]``."""
        val = float(actual)
        passed = math.isfinite(val) and low <= val <= high
        return self._commit(
            self._make(
                name=name,
                passed=passed,
                expected=f"[{low:g}, {high:g}]{unit}",
                actual=f"{val:g}{unit}",
                unit=unit,
            )
        )

    def equals(
        self,
        name: str,
        actual: Any,
        expected: Any,
        *,
        unit: str = "",
    ) -> ExpectationResult:
        """Expect ``actual == expected``."""
        delta: float | None = None
        if (
            isinstance(actual, (int, float))
            and not isinstance(actual, bool)
            and isinstance(expected, (int, float))
            and not isinstance(expected, bool)
        ):
            delta = float(actual) - float(expected)
        return self._commit(
            self._make(
                name=name,
                passed=(actual == expected),
                expected=f"{expected}{unit}",
                actual=f"{actual}{unit}",
                delta=delta,
                unit=unit,
            )
        )

    def perception_detections(
        self,
        frames: list[tuple[list[Any], list[Any]]],
        *,
        min_precision: float = 0.9,
        min_recall: float = 0.9,
        max_id_switches: int = 0,
        iou_threshold: float = 0.5,
        image_size: tuple[int, int] = (640, 480),
        raw_boxes_per_frame: list[list[tuple[float, float, float, float]]] | None = None,
        label: str = "perception",
    ) -> dict[str, Any]:
        """Evaluate 2D detection/tracking frames, record expectations, and emit perception evidence frames."""
        from dataclasses import asdict as _asdict

        from romarionette.core.artifacts.evidence import FailureCallout, HudSnapshot
        from romarionette.core.testing.perception_eval import compute_iou, evaluate_detections

        metrics = evaluate_detections(frames, iou_threshold=iou_threshold)
        results: list[ExpectationResult] = []
        any_fail = False
        for cls_name, m in metrics.items():
            r_p = self._make(
                name=f"{label}.precision({cls_name})",
                passed=m.precision >= min_precision,
                expected=f">= {min_precision:.2f}",
                actual=f"{m.precision:.2f}",
                delta=m.precision - min_precision,
            )
            r_r = self._make(
                name=f"{label}.recall({cls_name})",
                passed=m.recall >= min_recall,
                expected=f">= {min_recall:.2f}",
                actual=f"{m.recall:.2f}",
                delta=m.recall - min_recall,
            )
            r_id = self._make(
                name=f"{label}.id_switches({cls_name})",
                passed=m.id_switches <= max_id_switches,
                expected=f"<= {max_id_switches}",
                actual=f"{m.id_switches}",
                delta=float(m.id_switches - max_id_switches),
            )
            for r in (r_p, r_r, r_id):
                if not r.passed:
                    any_fail = True
                results.append(r)

        if self.evidence_recorder is not None:
            class_metrics_dict = {
                c: {
                    "precision": m.precision,
                    "recall": m.recall,
                    "tp": m.tp,
                    "fp": m.fp,
                    "fn": m.fn,
                    "id_switches": m.id_switches,
                }
                for c, m in metrics.items()
            }
            summary_bits = [
                f"{c}: P={m.precision:.2f} R={m.recall:.2f} ID={m.id_switches}"
                for c, m in metrics.items()
            ]
            hud_summary = "  ".join(summary_bits)[:42]
            width, height = image_size
            for idx, (gts, preds) in enumerate(frames):
                pred_dicts: list[dict[str, Any]] = []
                matched_gt: set[int] = set()
                for p in preds:
                    best_iou = 0.0
                    best_g: int | None = None
                    for gi, g in enumerate(gts):
                        if gi in matched_gt or g.cls != p.cls:
                            continue
                        iou = compute_iou(p, g)
                        if iou >= iou_threshold and iou > best_iou:
                            best_iou = iou
                            best_g = gi
                    if best_g is not None:
                        matched_gt.add(best_g)
                        match_status = "TP"
                    else:
                        match_status = "FP"
                    pd = _asdict(p)
                    pd["iou"] = round(best_iou, 3)
                    pd["match_status"] = match_status
                    pred_dicts.append(pd)
                raw_fr = []
                if raw_boxes_per_frame and idx < len(raw_boxes_per_frame):
                    raw_fr = [
                        {"x1": b[0], "y1": b[1], "x2": b[2], "y2": b[3]}
                        for b in raw_boxes_per_frame[idx]
                    ]
                callout = (
                    FailureCallout(
                        label=f"{label} threshold miss",
                        expected=f"P>={min_precision:.2f} R>={min_recall:.2f} ID<={max_id_switches}",
                        actual=hud_summary,
                    )
                    if any_fail and idx == len(frames) - 1
                    else None
                )
                self.evidence_recorder.record(
                    sim_time_s=float(idx),
                    hud=HudSnapshot(
                        sim_time_s=float(idx),
                        step_idx=idx + 1,
                        step_total=len(frames),
                        step_title=f"{label} frame {idx + 1}",
                        expectations_passed=sum(1 for r in results if r.passed),
                        expectations_failed=sum(1 for r in results if not r.passed),
                    ),
                    poses={},
                    keyframe=True,
                    caption=f"{label} frame {idx + 1}/{len(frames)}",
                    callout=callout,
                    step_event="fail" if callout is not None else "perception",
                    perception_boxes={
                        "width": width,
                        "height": height,
                        "gt": [_asdict(b) for b in gts],
                        "pred": pred_dicts,
                        "raw_boxes": raw_fr,
                        "class_metrics": class_metrics_dict,
                        "hud_summary": hud_summary,
                    },
                )

        with self.soft():
            for r in results:
                self._commit(r)
        return metrics

    def chaos_applied(
        self,
        session: Any,
        *,
        min_events: int = 1,
        label: str = "chaos_applied",
    ) -> ExpectationResult:
        """Expect a chaos session to have fired at least ``min_events`` fault actions."""
        if isinstance(min_events, bool) or not isinstance(min_events, int) or min_events < 0:
            raise ValueError(f"min_events must be an int >= 0, got {min_events!r}.")
        if session is None:
            return self._commit(
                self._make(
                    name=label,
                    passed=False,
                    expected=f">= {min_events} chaos event(s)",
                    actual="no active chaos session (None)",
                    delta=float(-min_events),
                    tolerance=float(min_events),
                )
            )
        events_fired = int(session.stats.events_fired)
        passed = events_fired >= min_events
        profile_name = getattr(session, "profile_name", "unknown")
        return self._commit(
            self._make(
                name=label,
                passed=passed,
                expected=f">= {min_events} chaos event(s) (profile={profile_name})",
                actual=f"{events_fired} chaos event(s)",
                delta=float(events_fired - min_events),
                tolerance=float(min_events),
            )
        )

    def chaos_recovered(
        self,
        session: Any,
        *,
        kind: str | None = None,
        entity: str | None = None,
        min_recoveries: int = 1,
        label: str = "chaos_recovered",
    ) -> ExpectationResult:
        """Expect a chaos session to have recorded at least ``min_recoveries`` recoveries."""
        if (
            isinstance(min_recoveries, bool)
            or not isinstance(min_recoveries, int)
            or min_recoveries < 0
        ):
            raise ValueError(f"min_recoveries must be an int >= 0, got {min_recoveries!r}.")
        if session is None:
            return self._commit(
                self._make(
                    name=label,
                    passed=False,
                    expected=f">= {min_recoveries} recovery event(s)",
                    actual="no active chaos session (None)",
                    delta=float(-min_recoveries),
                    tolerance=float(min_recoveries),
                )
            )
        events = list(getattr(session, "recovery_events", ()))
        if kind is not None:
            events = [ev for ev in events if getattr(ev, "kind", None) == kind]
        if entity is not None:
            events = [ev for ev in events if getattr(ev, "entity", None) == entity]
        matched = len(events)
        passed = matched >= min_recoveries
        filter_parts = []
        if kind is not None:
            filter_parts.append(f"kind={kind}")
        if entity is not None:
            filter_parts.append(f"entity={entity}")
        filter_desc = f" ({', '.join(filter_parts)})" if filter_parts else ""
        return self._commit(
            self._make(
                name=label,
                passed=passed,
                expected=f">= {min_recoveries} recovery event(s){filter_desc}",
                actual=f"{matched} recovery event(s){filter_desc}",
                delta=float(matched - min_recoveries),
                tolerance=float(min_recoveries),
            )
        )

    def that(
        self,
        name: str,
        condition: bool,
        *,
        expected: str,
        actual: str,
        unit: str = "",
        entity: str | None = None,
        topic: str | None = None,
    ) -> ExpectationResult:
        """Record a custom boolean expectation with explicit expected/actual strings."""
        return self._commit(
            self._make(
                name=name,
                passed=bool(condition),
                expected=expected,
                actual=actual,
                unit=unit,
                entity=entity,
                topic=topic,
            )
        )


__all__ = [
    "ExpectationFacade",
    "ExpectationFailure",
    "ExpectationLedger",
    "ExpectationResult",
    "StepRecord",
]
