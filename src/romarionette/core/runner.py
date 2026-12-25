"""Deterministic wave scheduling, ROS domain isolation, filtering, and sim-time stage timing."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

WAVE_ORDER: tuple[str, ...] = ("readonly-parallel", "mutating-fast", "mutating-slow")


@dataclass(frozen=True, slots=True)
class TestCaseSpec:
    """Metadata describing a selectable, wave-scheduled verification test case."""

    __test__ = False

    id: str
    tier: int | str
    priority: int = 100
    wave: str = "mutating-fast"
    packages: tuple[str, ...] = ()
    stage: str | None = None


def allocate_domain_id(seed: str | None = None, *, base: int = 100, span: int = 100) -> int:
    """Deterministically map ``seed`` (or current PID) into ``[base, base + span - 1]``."""
    if base < 0:
        raise ValueError(f"Invalid base {base!r}: base must be >= 0.")
    if span <= 0:
        raise ValueError(f"Invalid span {span!r}: span must be > 0.")

    key = str(os.getpid()) if seed is None else seed
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    offset = int.from_bytes(digest[:8], "big") % span
    return base + offset


def filter_by_tier(cases: list[TestCaseSpec], tier: int | str | None) -> list[TestCaseSpec]:
    """Filter test cases strictly by tier; priority never participates in filtering."""
    if tier is None:
        return list(cases)
    if isinstance(tier, bool):
        raise ValueError(f"Invalid tier {tier!r}: bool is not a valid tier.")  # noqa: TRY004
    return [case for case in cases if type(case.tier) is type(tier) and case.tier == tier]


def filter_by_changed_packages(
    cases: list[TestCaseSpec],
    changed_packages: set[str],
) -> list[TestCaseSpec]:
    """Select cases intersecting ``changed_packages`` (or empty-package cases if set is empty)."""
    if not changed_packages:
        return [case for case in cases if not case.packages]
    return [case for case in cases if any(pkg in changed_packages for pkg in case.packages)]


def schedule_waves(cases: list[TestCaseSpec]) -> dict[str, list[TestCaseSpec]]:
    """Group test cases into ``WAVE_ORDER`` buckets sorted by ``(priority, id)``."""
    buckets: dict[str, list[TestCaseSpec]] = {wave: [] for wave in WAVE_ORDER}
    for case in cases:
        if case.wave not in buckets:
            raise ValueError(f"Unknown wave {case.wave!r}: expected one of {WAVE_ORDER}.")
        buckets[case.wave].append(case)

    for wave_cases in buckets.values():
        wave_cases.sort(key=lambda case: (case.priority, case.id))
    return buckets


class ScenarioSequence:
    """Lightweight fluent sim-time stage timer driven by an injected ``clock_fn``."""

    def __init__(self) -> None:
        self._stages: list[tuple[str, list[tuple[str, Callable[[], Any]]]]] = []

    def stage(self, name: str) -> ScenarioSequence:
        """Start a new named timing stage and return ``self`` for chaining."""
        if not name or not name.strip():
            raise ValueError("Stage name must be a non-empty string.")
        self._stages.append((name, []))
        return self

    def step(self, label: str, fn: Callable[[], Any]) -> ScenarioSequence:
        """Append a callable step to the current stage and return ``self`` for chaining."""
        if not self._stages:
            raise ValueError("Cannot add a step before starting a stage via stage(name).")
        if not label or not label.strip():
            raise ValueError("Step label must be a non-empty string.")
        self._stages[-1][1].append((label, fn))
        return self

    def run(self, clock_fn: Callable[[], float]) -> list[dict[str, float | str]]:
        """Execute stages sequentially and record per-stage ``sim_time_s`` via ``clock_fn``."""
        results: list[dict[str, float | str]] = []
        for stage_name, steps in self._stages:
            start_s = float(clock_fn())
            for _label, fn in steps:
                fn()
            end_s = float(clock_fn())
            results.append({"stage": stage_name, "sim_time_s": end_s - start_s})
        return results


__all__ = [
    "WAVE_ORDER",
    "ScenarioSequence",
    "TestCaseSpec",
    "allocate_domain_id",
    "filter_by_changed_packages",
    "filter_by_tier",
    "schedule_waves",
]
