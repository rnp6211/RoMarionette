"""Expectation records, step records, failure exception, and ledger storage."""

from __future__ import annotations

import math
import re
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


__all__ = [
    "ExpectationFailure",
    "ExpectationLedger",
    "ExpectationResult",
    "StepRecord",
    "_extract_log_sim_time",
    "_yaw_error",
]
