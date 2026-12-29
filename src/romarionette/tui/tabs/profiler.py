"""Profiler tab view-model summarizing configured performance budgets and sparklines."""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from pathlib import Path

from romarionette.tui.tabs._shared import load_optional_config

TAB_ID = "profiler"
TAB_TITLE = "Profiler"
DEFAULT_CLI_COMMAND = "romarionette test --profile deep"

_SPARK_BLOCKS = "▁▂▃▄▅▆▇█"


@dataclass(frozen=True, slots=True)
class NodeBudgetRow:
    """Table row describing one node's performance budget."""

    node: str
    max_rss_mb: str
    p95_latency_ms: str
    min_hz: str


@dataclass(frozen=True, slots=True)
class ProfilerSnapshot:
    """Structured snapshot for the Profiler tab."""

    project: str
    min_rtf: str
    max_rss_growth: str
    max_idle_cpu: str
    node_rows: list[NodeBudgetRow]
    rtf_sparkline: str
    rss_sparkline: str
    live_rss_mb: float | None = None
    live_cpu_pct: float | None = None
    live_ros_nodes: int = 0
    last_sampled_at: str = ""
    error: str | None = None


def render_sparkline(values: list[float] | tuple[float, ...]) -> str:
    """Render a sequence of numeric values as a compact Unicode sparkline."""
    if not values:
        return ""
    lo = min(values)
    hi = max(values)
    span = hi - lo
    if span <= 0.0:
        return _SPARK_BLOCKS[0] * len(values)
    chars: list[str] = []
    for val in values:
        idx = round(((val - lo) / span) * (len(_SPARK_BLOCKS) - 1))
        chars.append(_SPARK_BLOCKS[max(0, min(len(_SPARK_BLOCKS) - 1, idx))])
    return "".join(chars)


def _read_series_from_artifacts(workspace_root: Path) -> tuple[list[float], list[float]]:
    """Read recent RTF and RSS series from ``.marionette/artifacts/*/profiles/*.csv``."""
    artifacts_dir = workspace_root / ".marionette" / "artifacts"
    rtf_values: list[float] = []
    rss_values: list[float] = []
    if not artifacts_dir.is_dir():
        return rtf_values, rss_values
    for csv_path in sorted(artifacts_dir.glob("*/profiles/*.csv")):
        try:
            with csv_path.open("r", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    if row.get("rtf"):
                        rtf_values.append(float(row["rtf"]))
                    if row.get("rss_mb"):
                        rss_values.append(float(row["rss_mb"]))
        except (OSError, ValueError):
            continue
    return rtf_values[-32:], rss_values[-32:]


def load_profiler_snapshot(workspace_root: Path) -> ProfilerSnapshot:
    """Load performance budgets, artifact sparklines, and optional live process metrics."""
    from datetime import datetime

    from romarionette.core.artifacts.profiler import sample_live_ros_processes

    config, error = load_optional_config(workspace_root)
    rtf_vals, rss_vals = _read_series_from_artifacts(workspace_root)
    sampled_at = datetime.now().strftime("%H:%M:%S")
    live_ros_nodes = len(sample_live_ros_processes())

    live_rss: float | None = None
    live_cpu: float | None = None
    try:
        from romarionette.core.artifacts.profiler import sample_process_metrics

        sample = sample_process_metrics(os.getpid())
        live_rss = float(sample.get("rss_mb")) if isinstance(sample, dict) else None
        live_cpu = float(sample.get("cpu_pct")) if isinstance(sample, dict) else None
    except Exception:  # noqa: BLE001, S110
        pass

    if error is not None:
        return ProfilerSnapshot(
            project=workspace_root.name,
            min_rtf="unset",
            max_rss_growth="unset",
            max_idle_cpu="unset",
            node_rows=[],
            rtf_sparkline=render_sparkline(rtf_vals),
            rss_sparkline=render_sparkline(rss_vals),
            live_rss_mb=live_rss,
            live_cpu_pct=live_cpu,
            live_ros_nodes=live_ros_nodes,
            last_sampled_at=sampled_at,
            error=error,
        )
    if config is None:
        return ProfilerSnapshot(
            project=workspace_root.name,
            min_rtf="unset",
            max_rss_growth="unset",
            max_idle_cpu="unset",
            node_rows=[],
            rtf_sparkline=render_sparkline(rtf_vals),
            rss_sparkline=render_sparkline(rss_vals),
            live_rss_mb=live_rss,
            live_cpu_pct=live_cpu,
            live_ros_nodes=live_ros_nodes,
            last_sampled_at=sampled_at,
        )

    budgets = config.performance_budgets
    node_rows = [
        NodeBudgetRow(
            node=name,
            max_rss_mb=str(nb.max_rss_mb) if nb.max_rss_mb is not None else "unset",
            p95_latency_ms=str(nb.p95_latency_ms) if nb.p95_latency_ms is not None else "unset",
            min_hz=str(nb.min_hz) if nb.min_hz is not None else "unset",
        )
        for name, nb in sorted(budgets.nodes.items())
    ]
    return ProfilerSnapshot(
        project=config.project,
        min_rtf=str(budgets.min_rtf) if budgets.min_rtf is not None else "unset",
        max_rss_growth=(
            str(budgets.max_rss_growth_mb_per_min)
            if budgets.max_rss_growth_mb_per_min is not None
            else "unset"
        ),
        max_idle_cpu=(
            str(budgets.max_idle_cpu_pct) if budgets.max_idle_cpu_pct is not None else "unset"
        ),
        node_rows=node_rows,
        rtf_sparkline=render_sparkline(rtf_vals),
        rss_sparkline=render_sparkline(rss_vals),
        live_rss_mb=live_rss,
        live_cpu_pct=live_cpu,
        live_ros_nodes=live_ros_nodes,
        last_sampled_at=sampled_at,
    )


def build_summary(workspace_root: Path) -> str:
    """Render configured performance budgets for ``workspace_root``."""
    config, error = load_optional_config(workspace_root)
    if error is not None:
        return f"Workspace: {workspace_root}\nInvalid marionette.yaml: {error}"
    if config is None:
        return (
            f"Workspace: {workspace_root}\n"
            "No marionette.yaml found. Performance budgets unavailable until initialized."
        )

    budgets = config.performance_budgets
    lines = [
        f"Project: {config.project}",
        f"min_rtf: {budgets.min_rtf if budgets.min_rtf is not None else 'unset'}",
        (
            "max_rss_growth_mb_per_min: "
            f"{budgets.max_rss_growth_mb_per_min if budgets.max_rss_growth_mb_per_min is not None else 'unset'}"
        ),
        (
            "max_idle_cpu_pct: "
            f"{budgets.max_idle_cpu_pct if budgets.max_idle_cpu_pct is not None else 'unset'}"
        ),
        f"Node budgets: {len(budgets.nodes)}",
    ]
    for node_name in sorted(budgets.nodes):
        node_budget = budgets.nodes[node_name]
        lines.append(
            f"  {node_name}: max_rss_mb={node_budget.max_rss_mb}, "
            f"p95_latency_ms={node_budget.p95_latency_ms}, min_hz={node_budget.min_hz}"
        )
    return "\n".join(lines)
