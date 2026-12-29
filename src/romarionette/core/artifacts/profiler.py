"""Telemetry sampling types and performance budget evaluation for Marionette."""

import cProfile
import html
import io
import math
import os
import pstats
import tracemalloc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from romarionette.core.workspace.schema import NodeBudgetConfig, PerformanceBudgetsConfig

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


def sample_live_ros_processes(
    patterns: tuple[str, ...] = (
        "ign",
        "parameter_bridge",
        "beacon_vision_node",
        "dock_control_node",
    ),
) -> dict[str, dict[str, float]]:
    """Sample RSS MB, CPU time (s), threads, and open FDs from Linux ``/proc`` (zero-dep)."""
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return {}
    clk_tck = float(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else 100.0
    results: dict[str, dict[str, float]] = {}
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmdline = (
                (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "ignore")
            )
            matched = next((pat for pat in patterns if pat in cmdline), None)
            if matched is None:
                continue
            rss_mb = 0.0
            threads = 1.0
            for line in (
                (entry / "status").read_text(encoding="utf-8", errors="ignore").splitlines()
            ):
                if line.startswith("VmRSS:"):
                    rss_mb = float(line.split()[1]) / 1024.0
                elif line.startswith("Threads:"):
                    threads = float(line.split()[1])
            stat_parts = (
                (entry / "stat").read_text(encoding="utf-8", errors="ignore").split(")")[-1].split()
            )
            cpu_time_s = (float(stat_parts[11]) + float(stat_parts[12])) / clk_tck
            fds = float(len(list((entry / "fd").iterdir())))
            results[matched] = {
                "pid": float(entry.name),
                "rss_mb": round(rss_mb, 2),
                "cpu_time_s": round(cpu_time_s, 3),
                "threads": threads,
                "fds": fds,
            }
        except (OSError, ValueError, IndexError):
            continue
    return results


def render_rss_cpu_timeline_svg(samples: list[TelemetrySample]) -> str:
    """Render a self-contained SVG chart of RSS MB and RTF over ``sim_time``."""
    width, height, pad = 720, 220, 36
    if not samples:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"><text x="20" y="40">No telemetry samples</text></svg>'
    times = [s.sim_time for s in samples]
    t_min, t_max = min(times), max(times)
    t_span = max(t_max - t_min, 1e-6)
    rss_vals = [max(s.node_rss_mb.values(), default=0.0) for s in samples]
    rss_max = max(max(rss_vals), 1.0)
    rtf_vals = [s.rtf if s.rtf is not None else 0.0 for s in samples]
    rtf_max = max(max(rtf_vals), 1.0)

    def _xy(t: float, val: float, v_max: float) -> str:
        x = pad + ((t - t_min) / t_span) * (width - 2 * pad)
        y = (height - pad) - (val / v_max) * (height - 2 * pad)
        return f"{x:.1f},{y:.1f}"

    rss_pts = " ".join(_xy(t, v, rss_max) for t, v in zip(times, rss_vals, strict=True))
    rtf_pts = " ".join(_xy(t, v, rtf_max) for t, v in zip(times, rtf_vals, strict=True))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        'style="background:#0f172a;color:#e2e8f0;font-family:monospace;border-radius:6px">'
        f'<text x="{pad}" y="20" fill="#e2e8f0" font-size="12">'
        f"RSS (cyan, max {rss_max:.1f} MB) &amp; RTF (amber, max {rtf_max:.2f}) vs sim_time ({t_min:.1f}s–{t_max:.1f}s)</text>"
        f'<polyline fill="none" stroke="#38bdf8" stroke-width="2" points="{rss_pts}"/>'
        f'<polyline fill="none" stroke="#fbbf24" stroke-width="2" points="{rtf_pts}"/>'
        f"</svg>"
    )


class SessionProfiler:
    """Zero-dep stdlib profiler capturing ``cProfile`` CPU clock + ``tracemalloc`` heap."""

    def __init__(self) -> None:
        self._cp = cProfile.Profile()
        self._active = False
        self._started_tracemalloc = False

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        if not tracemalloc.is_tracing():
            tracemalloc.start()
            self._started_tracemalloc = True
        self._cp.enable()

    def stop(self) -> None:
        if not self._active:
            return
        self._cp.disable()
        self._active = False

    def cpu_profile_text(self, top_n: int = 25) -> str:
        stream = io.StringIO()
        pstats.Stats(self._cp, stream=stream).sort_stats("cumulative").print_stats(top_n)
        return stream.getvalue()

    def heap_summary(self, top_n: int = 15) -> dict[str, object]:
        if not tracemalloc.is_tracing():
            return {"current_mb": 0.0, "peak_mb": 0.0, "top_allocations": []}
        current, peak = tracemalloc.get_traced_memory()
        snap = tracemalloc.take_snapshot()
        top_stats = snap.statistics("lineno")[:top_n]
        if self._started_tracemalloc:
            tracemalloc.stop()
            self._started_tracemalloc = False
        return {
            "current_mb": round(current / (1024.0 * 1024.0), 3),
            "peak_mb": round(peak / (1024.0 * 1024.0), 3),
            "top_allocations": [
                {
                    "location": str(stat.traceback[0]),
                    "size_kb": round(stat.size / 1024.0, 2),
                    "count": stat.count,
                }
                for stat in top_stats
            ],
        }

    def render_cpu_flamegraph_svg(self, top_n: int = 20) -> str:
        """Render a self-contained horizontal bar SVG flamegraph from cumulative CPU time."""
        stats = pstats.Stats(self._cp).stats
        rows = sorted(
            ((v[3], f"{Path(k[0]).name}:{k[1]}:{k[2]}") for k, v in stats.items() if v[3] > 0.0),
            reverse=True,
        )[:top_n]
        width = 720
        bar_h = 20
        height = max(60, 40 + len(rows) * (bar_h + 4))
        total = max((r[0] for r in rows), default=1e-6)
        bars: list[str] = []
        for idx, (cum_s, label) in enumerate(rows):
            y = 32 + idx * (bar_h + 4)
            w = max(4.0, (cum_s / total) * (width - 24))
            escaped = html.escape(f"{label} ({cum_s:.4f}s)", quote=True)
            bars.append(
                f'<rect x="12" y="{y}" width="{w:.1f}" height="{bar_h}" fill="#f97316" rx="2"/>'
                f'<text x="18" y="{y + 14}" fill="#f8fafc" font-size="11">{escaped}</text>'
            )
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            'style="background:#0f172a;font-family:monospace;border-radius:6px">'
            '<text x="12" y="20" fill="#e2e8f0" font-size="12">CPU Cumulative Time Flamegraph (cProfile)</text>'
            + "".join(bars)
            + "</svg>"
        )


class DeepProfilerManager:
    """Optional live subprocess profiler (``py-spy`` / ``memray``) with honest status JSON."""

    def __init__(
        self,
        artifact_dir: Path,
        *,
        tool: Literal["py-spy", "memray", "ros2_tracing"] = "py-spy",
        pids: list[int] | None = None,
        popen_factory: object | None = None,
        which_fn: object | None = None,
    ) -> None:
        self.artifact_dir = Path(artifact_dir)
        self.tool = tool
        self._explicit_pids = pids
        self._popen_factory = popen_factory
        self._which_fn = which_fn
        self._procs: list[tuple[int, Path, object]] = []
        self._status: dict[str, object] = {}

    def discover_target_pids(self) -> list[int]:
        """Return explicit PIDs or discover live ROS 2 Python node PIDs from ``/proc``."""
        if self._explicit_pids is not None:
            return [int(p) for p in self._explicit_pids]
        return [
            int(info["pid"])
            for info in sample_live_ros_processes().values()
            if int(info["pid"]) != os.getpid()
        ]

    def _write_status(self, payload: dict[str, object]) -> dict[str, object]:
        import json

        profiles_dir = self.artifact_dir / "profiles"
        profiles_dir.mkdir(parents=True, exist_ok=True)
        (profiles_dir / "deep_profile_status.json").write_text(
            json.dumps(payload, indent=2) + "\n",
            encoding="utf-8",
        )
        self._status = payload
        return payload

    def start(self) -> Path | None:
        """Start deep profiling if binary and target PIDs are available; else record skipped."""
        import shutil
        import subprocess

        which = self._which_fn if callable(self._which_fn) else shutil.which
        binary = self.tool if self.tool != "ros2_tracing" else "ros2"
        if which(binary) is None:
            self._status = {
                "tool": self.tool,
                "status": "skipped",
                "reason": f"{self.tool} binary not found on PATH.",
                "outputs": [],
            }
            return None

        pids = self.discover_target_pids()
        if not pids:
            self._status = {
                "tool": self.tool,
                "status": "skipped",
                "reason": "No target ROS 2 process PIDs discovered.",
                "outputs": [],
            }
            return None

        profiles_dir = self.artifact_dir / "profiles"
        profiles_dir.mkdir(parents=True, exist_ok=True)
        ext = "svg" if self.tool == "py-spy" else ("bin" if self.tool == "memray" else "trace")
        popen = self._popen_factory if callable(self._popen_factory) else subprocess.Popen
        first_output: Path | None = None
        for pid in pids:
            out_path = profiles_dir / f"{self.tool.replace('-', '_')}_{pid}.{ext}"
            cmd = build_deep_profile_command(self.tool, pid, out_path)
            if self.tool == "py-spy":
                cmd.extend(["--format", "flamegraph", "--nonblocking"])
            try:
                proc = popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError as exc:
                self._status = {
                    "tool": self.tool,
                    "status": "skipped",
                    "reason": f"Failed to spawn {self.tool}: {exc}",
                    "outputs": [],
                }
                return None
            self._procs.append((pid, out_path, proc))
            if first_output is None:
                first_output = out_path
        return first_output

    def stop(self, timeout_s: float = 5.0) -> dict[str, object]:
        """Stop active profiler subprocesses cleanly and persist ``deep_profile_status.json``."""
        import signal

        if not self._procs:
            payload = self._status or {
                "tool": self.tool,
                "status": "skipped",
                "reason": "Deep profiler was not started.",
                "outputs": [],
            }
            return self._write_status(payload)

        outputs: list[str] = []
        for _pid, out_path, proc in self._procs:
            try:
                if os.name == "nt" or not hasattr(proc, "send_signal"):
                    proc.terminate()  # type: ignore[attr-defined]
                else:
                    proc.send_signal(signal.SIGINT)  # type: ignore[attr-defined]
                proc.wait(timeout=timeout_s)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()  # type: ignore[attr-defined]
                except Exception:  # noqa: BLE001, S110
                    pass
            if out_path.is_file():
                outputs.append(str(out_path))
        self._procs.clear()
        return self._write_status(
            {
                "tool": self.tool,
                "status": "ok" if outputs else "skipped",
                "reason": None if outputs else "Profiler exited without writing output.",
                "outputs": outputs,
            }
        )


__all__ = [
    "BudgetBreach",
    "DeepProfilerManager",
    "SessionProfiler",
    "TelemetrySample",
    "build_deep_profile_command",
    "evaluate_budgets",
    "render_rss_cpu_timeline_svg",
    "sample_live_ros_processes",
    "sample_process_metrics",
]
