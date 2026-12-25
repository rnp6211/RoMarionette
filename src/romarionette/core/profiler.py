"""Telemetry sampling types and performance budget evaluation for Marionette."""

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from romarionette.core.schema import NodeBudgetConfig, PerformanceBudgetsConfig

_DEEP_PROFILE_COMMANDS: dict[str, tuple[str, ...]] = {
    "py-spy": ("py-spy", "record", "--pid", "{pid}", "--output", "{output}"),
    "memray": ("memray", "attach", "--output", "{output}", "{pid}"),
    "ros2_tracing": ("ros2", "trace", "--path", "{output}"),
}


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    """Point-in-time simulation and per-node resource telemetry snapshot."""

    sim_time: float
    wall_time: float
    stage: str
    rtf: float | None = None
    node_rss_mb: dict[str, float] = field(default_factory=dict)
    node_cpu_pct: dict[str, float] = field(default_factory=dict)
    node_latency_ms: dict[str, float] = field(default_factory=dict)
    node_hz: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BudgetBreach:
    """A single performance budget threshold violation."""

    metric: str
    node: str | None
    actual: float
    limit: float
    message: str


def _percentile(values: list[float], pct: float) -> float:
    """Compute the nearest-rank percentile for a non-empty list of floats."""
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[index]


def _check_min_rtf(samples: list[TelemetrySample], min_rtf: float | None) -> list[BudgetBreach]:
    """Evaluate minimum observed real-time factor against ``min_rtf``."""
    if min_rtf is None:
        return []
    rtf_values = [sample.rtf for sample in samples if sample.rtf is not None]
    if not rtf_values:
        return []
    actual = min(rtf_values)
    if actual >= min_rtf:
        return []
    return [
        BudgetBreach(
            metric="min_rtf",
            node=None,
            actual=actual,
            limit=min_rtf,
            message=f"Minimum RTF {actual:.3f} is below budget {min_rtf:.3f}.",
        )
    ]


def _check_rss_growth(
    samples: list[TelemetrySample],
    max_growth_mb_per_min: float | None,
) -> list[BudgetBreach]:
    """Evaluate per-node RSS growth slope in MB/min across ``samples``."""
    if max_growth_mb_per_min is None:
        return []

    first_obs: dict[str, tuple[float, float]] = {}
    last_obs: dict[str, tuple[float, float]] = {}
    for sample in samples:
        for node, rss_mb in sample.node_rss_mb.items():
            point = (sample.sim_time, rss_mb)
            if node not in first_obs:
                first_obs[node] = point
            last_obs[node] = point

    breaches: list[BudgetBreach] = []
    for node in sorted(first_obs):
        first_sim, first_rss = first_obs[node]
        last_sim, last_rss = last_obs[node]
        if last_sim <= first_sim:
            continue
        slope = (last_rss - first_rss) / ((last_sim - first_sim) / 60.0)
        if slope > max_growth_mb_per_min:
            breaches.append(
                BudgetBreach(
                    metric="max_rss_growth_mb_per_min",
                    node=node,
                    actual=slope,
                    limit=max_growth_mb_per_min,
                    message=(
                        f"Node '{node}' RSS growth {slope:.2f} MB/min exceeds "
                        f"budget {max_growth_mb_per_min:.2f} MB/min."
                    ),
                )
            )
    return breaches


def _check_idle_cpu(
    samples: list[TelemetrySample],
    max_idle_cpu_pct: float | None,
) -> list[BudgetBreach]:
    """Evaluate total CPU percentage during ``IDLE`` stage samples."""
    if max_idle_cpu_pct is None:
        return []
    idle_totals = [
        sum(sample.node_cpu_pct.values())
        for sample in samples
        if sample.stage.upper() == "IDLE" and sample.node_cpu_pct
    ]
    if not idle_totals:
        return []
    actual = max(idle_totals)
    if actual <= max_idle_cpu_pct:
        return []
    return [
        BudgetBreach(
            metric="max_idle_cpu_pct",
            node=None,
            actual=actual,
            limit=max_idle_cpu_pct,
            message=f"Idle CPU {actual:.2f}% exceeds budget {max_idle_cpu_pct:.2f}%.",
        )
    ]


def _check_single_node_budget(
    node: str,
    samples: list[TelemetrySample],
    budget: NodeBudgetConfig,
) -> list[BudgetBreach]:
    """Evaluate ``max_rss_mb``, ``p95_latency_ms``, and ``min_hz`` for one node."""
    breaches: list[BudgetBreach] = []

    if budget.max_rss_mb is not None:
        rss_values = [s.node_rss_mb[node] for s in samples if node in s.node_rss_mb]
        if rss_values:
            peak_rss = max(rss_values)
            if peak_rss > budget.max_rss_mb:
                breaches.append(
                    BudgetBreach(
                        metric="max_rss_mb",
                        node=node,
                        actual=peak_rss,
                        limit=budget.max_rss_mb,
                        message=(
                            f"Node '{node}' peak RSS {peak_rss:.2f} MB exceeds "
                            f"budget {budget.max_rss_mb:.2f} MB."
                        ),
                    )
                )

    if budget.p95_latency_ms is not None:
        lat_values = [s.node_latency_ms[node] for s in samples if node in s.node_latency_ms]
        if lat_values:
            p95_lat = _percentile(lat_values, 95.0)
            if p95_lat > budget.p95_latency_ms:
                breaches.append(
                    BudgetBreach(
                        metric="p95_latency_ms",
                        node=node,
                        actual=p95_lat,
                        limit=budget.p95_latency_ms,
                        message=(
                            f"Node '{node}' p95 latency {p95_lat:.2f} ms exceeds "
                            f"budget {budget.p95_latency_ms:.2f} ms."
                        ),
                    )
                )

    if budget.min_hz is not None:
        hz_values = [s.node_hz[node] for s in samples if node in s.node_hz]
        if hz_values:
            min_hz = min(hz_values)
            if min_hz < budget.min_hz:
                breaches.append(
                    BudgetBreach(
                        metric="min_hz",
                        node=node,
                        actual=min_hz,
                        limit=budget.min_hz,
                        message=(
                            f"Node '{node}' min rate {min_hz:.2f} Hz is below "
                            f"budget {budget.min_hz:.2f} Hz."
                        ),
                    )
                )

    return breaches


def evaluate_budgets(
    samples: list[TelemetrySample],
    budgets: PerformanceBudgetsConfig,
) -> list[BudgetBreach]:
    """Evaluate collected telemetry samples against configured performance budgets."""
    if not samples:
        return []

    breaches: list[BudgetBreach] = []
    breaches.extend(_check_min_rtf(samples, budgets.min_rtf))
    breaches.extend(_check_rss_growth(samples, budgets.max_rss_growth_mb_per_min))
    breaches.extend(_check_idle_cpu(samples, budgets.max_idle_cpu_pct))
    for node in sorted(budgets.nodes):
        breaches.extend(_check_single_node_budget(node, samples, budgets.nodes[node]))
    return breaches


def _validate_pid(pid: int) -> int:
    """Validate that ``pid`` is a positive integer (excluding booleans)."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ValueError(f"Invalid pid {pid!r}: must be a positive integer.")
    return pid


def build_deep_profile_command(
    tool: Literal["py-spy", "memray", "ros2_tracing"],
    pid: int,
    output_path: Path,
) -> list[str]:
    """Build a deterministic deep-profiling command for an external profiler tool."""
    validated_pid = _validate_pid(pid)
    template = _DEEP_PROFILE_COMMANDS.get(tool)
    if template is None:
        supported = ", ".join(sorted(_DEEP_PROFILE_COMMANDS))
        raise ValueError(f"Unsupported deep profiling tool {tool!r}. Expected one of: {supported}.")

    replacements = {
        "{pid}": str(validated_pid),
        "{output}": str(Path(output_path)),
    }
    return [replacements.get(token, token) for token in template]


def sample_process_metrics(pid: int) -> dict[str, float]:
    """Sample RSS memory (MB) and CPU percentage for ``pid`` using optional ``psutil``."""
    validated_pid = _validate_pid(pid)
    try:
        import psutil
    except ImportError as exc:
        raise RuntimeError(
            "Install optional dependency: pip install 'romarionette[profiler]'"
        ) from exc

    process = psutil.Process(validated_pid)
    rss_mb = float(process.memory_info().rss) / (1024.0 * 1024.0)
    cpu_pct = float(process.cpu_percent(interval=None))
    return {
        "rss_mb": rss_mb,
        "cpu_pct": cpu_pct,
    }


__all__ = [
    "BudgetBreach",
    "TelemetrySample",
    "build_deep_profile_command",
    "evaluate_budgets",
    "sample_process_metrics",
]
