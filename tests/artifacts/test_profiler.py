"""Unit tests for RoMarionette telemetry samples and performance budget evaluation."""

import sys
from dataclasses import FrozenInstanceError
from pathlib import Path
from types import SimpleNamespace

import pytest

from romarionette.core.artifacts.profiler import (
    BudgetBreach,
    TelemetrySample,
    build_deep_profile_command,
    evaluate_budgets,
    sample_process_metrics,
)
from romarionette.core.workspace.schema import NodeBudgetConfig, PerformanceBudgetsConfig


def test_telemetry_sample_defaults_and_frozen_dataclasses() -> None:
    sample_a = TelemetrySample(sim_time=1.0, wall_time=10.0, stage="IDLE")
    sample_b = TelemetrySample(sim_time=2.0, wall_time=11.0, stage="IDLE")
    sample_a.node_rss_mb["ekf"] = 64.0
    assert sample_b.node_rss_mb == {}
    assert sample_a.rtf is None

    with pytest.raises(FrozenInstanceError):
        sample_a.sim_time = 9.0  # type: ignore[misc]

    breach = BudgetBreach(
        metric="min_rtf",
        node=None,
        actual=0.5,
        limit=0.8,
        message="RTF dropped below budget.",
    )
    with pytest.raises(FrozenInstanceError):
        breach.actual = 1.0  # type: ignore[misc]


def test_evaluate_budgets_clean_returns_zero_breaches() -> None:
    budgets = PerformanceBudgetsConfig(
        min_rtf=0.8,
        max_rss_growth_mb_per_min=5.0,
        max_idle_cpu_pct=15.0,
        nodes={
            "ekf_node": NodeBudgetConfig(max_rss_mb=256.0, p95_latency_ms=12.5, min_hz=50.0),
            "planner": NodeBudgetConfig(max_rss_mb=512.0, p95_latency_ms=50.0, min_hz=10.0),
        },
    )

    samples = [
        TelemetrySample(
            sim_time=0.0,
            wall_time=100.0,
            stage="IDLE",
            rtf=1.0,
            node_rss_mb={"ekf_node": 120.0, "planner": 200.0},
            node_cpu_pct={"ekf_node": 4.0, "planner": 6.0},
            node_latency_ms={"ekf_node": 5.0, "planner": 20.0},
            node_hz={"ekf_node": 55.0, "planner": 12.0},
        ),
        TelemetrySample(
            sim_time=60.0,
            wall_time=160.0,
            stage="NAVIGATION",
            rtf=0.92,
            node_rss_mb={"ekf_node": 122.0, "planner": 203.0},
            node_cpu_pct={"ekf_node": 45.0, "planner": 60.0},
            node_latency_ms={"ekf_node": 8.5, "planner": 32.0},
            node_hz={"ekf_node": 51.0, "planner": 10.5},
        ),
    ]

    assert evaluate_budgets([], budgets) == []
    assert evaluate_budgets(samples, budgets) == []


def test_evaluate_budgets_detects_rtf_drop_breach() -> None:
    budgets = PerformanceBudgetsConfig(min_rtf=0.85)
    samples = [
        TelemetrySample(sim_time=1.0, wall_time=1.0, stage="RUN", rtf=None),
        TelemetrySample(sim_time=2.0, wall_time=2.0, stage="RUN", rtf=0.95),
        TelemetrySample(sim_time=3.0, wall_time=4.0, stage="RUN", rtf=0.62),
        TelemetrySample(sim_time=4.0, wall_time=5.0, stage="RUN", rtf=0.88),
    ]

    breaches = evaluate_budgets(samples, budgets)
    assert len(breaches) == 1
    breach = breaches[0]
    assert breach.metric == "min_rtf"
    assert breach.node is None
    assert breach.actual == pytest.approx(0.62)
    assert breach.limit == pytest.approx(0.85)
    assert breach.message


def test_evaluate_budgets_detects_rss_growth_leak_slope_breach() -> None:
    budgets = PerformanceBudgetsConfig(max_rss_growth_mb_per_min=5.0)
    samples = [
        TelemetrySample(
            sim_time=10.0,
            wall_time=10.0,
            stage="RUN",
            node_rss_mb={"perception": 100.0, "stable_node": 50.0, "single_sample": 30.0},
        ),
        TelemetrySample(
            sim_time=70.0,
            wall_time=70.0,
            stage="RUN",
            node_rss_mb={"perception": 108.0, "stable_node": 50.5},
        ),
        TelemetrySample(
            sim_time=130.0,
            wall_time=130.0,
            stage="RUN",
            node_rss_mb={"perception": 115.0, "stable_node": 51.0},
        ),
    ]

    breaches = evaluate_budgets(samples, budgets)
    assert len(breaches) == 1
    breach = breaches[0]
    assert breach.metric == "max_rss_growth_mb_per_min"
    assert breach.node == "perception"
    assert breach.actual == pytest.approx(7.5)
    assert breach.limit == pytest.approx(5.0)
    assert "perception" in breach.message


def test_evaluate_budgets_detects_idle_cpu_breach() -> None:
    budgets = PerformanceBudgetsConfig(max_idle_cpu_pct=15.0)
    samples = [
        TelemetrySample(
            sim_time=1.0,
            wall_time=1.0,
            stage="ACTIVE",
            node_cpu_pct={"perception": 85.0, "planner": 40.0},
        ),
        TelemetrySample(
            sim_time=2.0,
            wall_time=2.0,
            stage="idle",
            node_cpu_pct={"perception": 12.0, "planner": 10.0},
        ),
        TelemetrySample(
            sim_time=3.0,
            wall_time=3.0,
            stage="IDLE",
            node_cpu_pct={"perception": 7.0, "planner": 4.0},
        ),
    ]

    breaches = evaluate_budgets(samples, budgets)
    assert len(breaches) == 1
    breach = breaches[0]
    assert breach.metric == "max_idle_cpu_pct"
    assert breach.node is None
    assert breach.actual == pytest.approx(22.0)
    assert breach.limit == pytest.approx(15.0)
    assert breach.message


def test_evaluate_budgets_detects_per_node_rss_latency_and_hz_breaches() -> None:
    budgets = PerformanceBudgetsConfig(
        nodes={
            "ekf_node": NodeBudgetConfig(max_rss_mb=128.0),
            "healthy_node": NodeBudgetConfig(p95_latency_ms=10.0),
            "imu_driver": NodeBudgetConfig(min_hz=100.0),
            "planner_node": NodeBudgetConfig(p95_latency_ms=12.5),
        }
    )

    samples: list[TelemetrySample] = []
    for idx in range(20):
        # healthy_node has 19 samples at 5.0 ms and 1 outlier at 25.0 ms -> p95 is 5.0 ms
        healthy_lat = 25.0 if idx == 19 else 5.0
        # planner_node has 18 samples at 5.0 ms and 2 high samples at 25.0 ms -> p95 is 25.0 ms
        planner_lat = 25.0 if idx >= 18 else 5.0
        samples.append(
            TelemetrySample(
                sim_time=float(idx),
                wall_time=float(idx),
                stage="RUN",
                node_rss_mb={"ekf_node": 140.0 if idx == 5 else 100.0},
                node_latency_ms={"healthy_node": healthy_lat, "planner_node": planner_lat},
                node_hz={"imu_driver": 82.5 if idx == 10 else 105.0},
            )
        )

    breaches = evaluate_budgets(samples, budgets)
    assert [(b.metric, b.node, b.actual, b.limit) for b in breaches] == [
        ("max_rss_mb", "ekf_node", 140.0, 128.0),
        ("min_hz", "imu_driver", 82.5, 100.0),
        ("p95_latency_ms", "planner_node", 25.0, 12.5),
    ]
    assert all(b.message for b in breaches)


def test_build_deep_profile_command_for_supported_tools(tmp_path: Path) -> None:
    out_svg = tmp_path / "profile.svg"
    out_bin = tmp_path / "memray.bin"
    out_trace = tmp_path / "ros2_trace"

    assert build_deep_profile_command("py-spy", 4242, out_svg) == [
        "py-spy",
        "record",
        "--pid",
        "4242",
        "--output",
        str(out_svg),
    ]
    assert build_deep_profile_command("memray", 4242, out_bin) == [
        "memray",
        "attach",
        "--output",
        str(out_bin),
        "4242",
    ]
    assert build_deep_profile_command("ros2_tracing", 4242, out_trace) == [
        "ros2",
        "trace",
        "--path",
        str(out_trace),
    ]


@pytest.mark.parametrize("bad_pid", [0, -1, -999, True, False])
def test_build_deep_profile_command_rejects_invalid_pid(bad_pid: int, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="pid"):
        build_deep_profile_command("py-spy", bad_pid, tmp_path / "out.svg")


def test_build_deep_profile_command_rejects_unsupported_tool(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="tool"):
        build_deep_profile_command("perf", 1234, tmp_path / "out.data")  # type: ignore[arg-type]


def test_sample_process_metrics_raises_when_psutil_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "psutil", None)

    with pytest.raises(
        RuntimeError,
        match=r"^Install optional dependency: pip install 'romarionette\[profiler\]'$",
    ):
        sample_process_metrics(1234)


def test_sample_process_metrics_returns_rss_mb_and_cpu_pct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    class FakeProcess:
        def __init__(self, pid: int) -> None:
            seen["pid"] = pid

        def memory_info(self) -> SimpleNamespace:
            return SimpleNamespace(rss=64 * 1024 * 1024)

        def cpu_percent(self, interval: float | None = None) -> float:
            seen["interval"] = interval
            return 18.75

    fake_psutil = SimpleNamespace(Process=FakeProcess)
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)

    metrics = sample_process_metrics(4321)
    assert metrics == {"rss_mb": pytest.approx(64.0), "cpu_pct": pytest.approx(18.75)}
    assert seen == {"pid": 4321, "interval": None}


@pytest.mark.parametrize("bad_pid", [0, -10, True])
def test_sample_process_metrics_rejects_invalid_pid(bad_pid: int) -> None:
    with pytest.raises(ValueError, match="pid"):
        sample_process_metrics(bad_pid)
