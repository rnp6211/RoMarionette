"""Profiler tab view-model summarizing configured performance budgets."""

from __future__ import annotations

from pathlib import Path

from romarionette.tui.tabs._shared import load_optional_config

TAB_ID = "profiler"
TAB_TITLE = "Profiler"
DEFAULT_CLI_COMMAND = "romarionette test --profile deep"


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


_SPARK_BLOCKS = "▁▂▃▄▅▆▇█"


def render_sparkline(values: list[float] | tuple[float, ...]) -> str:
    """Render a sequence of numeric values as a compact ASCII/Unicode sparkline."""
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
