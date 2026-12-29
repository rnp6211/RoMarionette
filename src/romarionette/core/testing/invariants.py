"""Post-step invariant auditing for simulation verification steps."""

from __future__ import annotations

import math
from typing import Any

from romarionette.core.testing.expectations import ExpectationResult, _extract_log_sim_time
from romarionette.core.workspace.schema import TestingInvariantsConfig


class PostStepInvariantAuditor:
    """Evaluates automatic safety and health invariants after each scenario step."""

    def __init__(self, config: TestingInvariantsConfig | None = None) -> None:
        self.config = config if config is not None else TestingInvariantsConfig()
        self._exempt_pose_jumps: set[str] = set()

    def exempt_next_pose_jump(self, entity: str) -> None:
        """Exempt ``entity`` from the pose-jump invariant on the next ``audit_step`` only."""
        if entity and entity.strip():
            self._exempt_pose_jumps.add(entity)

    def audit_step(
        self,
        backend: Any,
        *,
        step_idx: int,
        step_title: str,
        start_sim_s: float,
        end_sim_s: float,
        start_poses: dict[str, Any],
        start_log_idx: int,
        allowed_ros_errors: int = 0,
    ) -> list[ExpectationResult]:
        """Run all enabled invariants and return structured ``ExpectationResult`` items."""
        exempt_entities = self._exempt_pose_jumps
        self._exempt_pose_jumps = set()
        if not self.config.enabled:
            return []

        results: list[ExpectationResult] = []

        if self.config.clock_advancing:
            paused = bool(getattr(backend, "paused", False))
            advancing = paused or (end_sim_s > start_sim_s)
            results.append(
                ExpectationResult(
                    name="invariant:clock_advancing",
                    passed=advancing,
                    expected=f"sim_time > {start_sim_s:.3f}s (or paused)",
                    actual=f"sim_time={end_sim_s:.3f}s (paused={paused})",
                    delta=end_sim_s - start_sim_s,
                    unit="s",
                    sim_time_s=end_sim_s,
                    step_idx=step_idx,
                    step_title=step_title,
                    severity="invariant",
                )
            )

        if self.config.no_fatal_ros_logs:
            lines_fn = getattr(backend, "log_lines", None)
            all_lines = list(lines_fn()) if callable(lines_fn) else []
            new_lines = all_lines[start_log_idx:]
            runtime_errors: list[str] = []
            for line in new_lines:
                if "[FATAL]" not in line and "[ERROR]" not in line:
                    continue
                log_t = _extract_log_sim_time(line)
                if log_t is not None and log_t < self.config.bringup_grace_sim_s:
                    continue
                runtime_errors.append(line)
            passed = len(runtime_errors) <= max(0, int(allowed_ros_errors))
            results.append(
                ExpectationResult(
                    name="invariant:no_fatal_ros_logs",
                    passed=passed,
                    expected=f"<= {allowed_ros_errors} [ERROR]/[FATAL] log(s) after t={self.config.bringup_grace_sim_s:g}s",
                    actual=(
                        f"{len(runtime_errors)} error(s): {runtime_errors[0]}"
                        if runtime_errors
                        else "0 errors"
                    ),
                    delta=float(len(runtime_errors) - allowed_ros_errors),
                    sim_time_s=end_sim_s,
                    step_idx=step_idx,
                    step_title=step_title,
                    severity="invariant",
                )
            )

        if self.config.min_rtf is not None:
            rtf_fn = getattr(backend, "rtf_sample", None)
            rtf = float(rtf_fn()) if callable(rtf_fn) and rtf_fn() is not None else None
            if rtf is not None:
                results.append(
                    ExpectationResult(
                        name="invariant:min_rtf",
                        passed=rtf >= self.config.min_rtf,
                        expected=f">= {self.config.min_rtf:g}",
                        actual=f"{rtf:.3f}",
                        delta=rtf - self.config.min_rtf,
                        tolerance=self.config.min_rtf,
                        sim_time_s=end_sim_s,
                        step_idx=step_idx,
                        step_title=step_title,
                        severity="invariant",
                    )
                )

        if self.config.max_pose_jump_m is not None:
            for entity, start_pose in start_poses.items():
                if entity in exempt_entities:
                    continue
                end_pose = backend.pose(entity)
                if start_pose is None or end_pose is None:
                    continue
                jump = math.hypot(end_pose.x - start_pose.x, end_pose.y - start_pose.y)
                results.append(
                    ExpectationResult(
                        name=f"invariant:pose_jump({entity})",
                        passed=jump <= self.config.max_pose_jump_m,
                        expected=f"<= {self.config.max_pose_jump_m:g}m",
                        actual=f"{jump:.4f}m",
                        delta=jump,
                        unit="m",
                        tolerance=self.config.max_pose_jump_m,
                        sim_time_s=end_sim_s,
                        step_idx=step_idx,
                        step_title=step_title,
                        entity=entity,
                        severity="invariant",
                    )
                )

        return results


__all__ = ["PostStepInvariantAuditor"]
