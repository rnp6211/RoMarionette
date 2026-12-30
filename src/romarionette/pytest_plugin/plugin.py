"""Thin pytest plugin for RoMarionette."""

from __future__ import annotations

import math
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from romarionette.core.artifacts.evidence import (
    EvidenceRecorder,
    load_sdf_map_geometry,
    render_bundle_media,
)
from romarionette.core.artifacts.profiler import (
    DeepProfilerManager,
    SessionProfiler,
    evaluate_budgets,
    render_rss_cpu_timeline_svg,
)
from romarionette.core.artifacts.recorder import RecordedEvent, RollingRingBuffer
from romarionette.core.artifacts.reporter import (
    RunSummary,
    format_root_cause_card,
    write_artifact_bundle,
)
from romarionette.core.sim.harness import FakeSimBackend, MarionetteBagHelper, MarionetteSimHelper
from romarionette.core.testing.expectations import ExpectationFacade, ExpectationLedger
from romarionette.core.testing.orchestrator import CaseReport, render_junit_xml
from romarionette.core.testing.runner import WAVE_ORDER
from romarionette.core.workspace.schema import (
    DEFAULT_PRIORITY,
    MarionetteConfig,
    load_workspace_config,
)

_HELPERS_KEY = "_marionette_helpers"
_CASES_KEY = "_marionette_cases"
_EXPECT_LEDGERS_KEY = "_marionette_expect_ledgers"
_EXPECT_RECORDERS_KEY = "_marionette_expect_recorders"
_PROFILER_KEY = "_marionette_profiler"
_DEEP_PROFILER_KEY = "_marionette_deep_profiler"


def _progress_enabled(config: Any) -> bool:
    mode = str(config.getoption("--marionette-progress", default="auto") or "auto").strip().lower()
    if mode == "on":
        return True
    if mode == "off":
        return False
    backend = (
        str(
            config.getoption("--marionette-backend", default=None)
            or os.environ.get("MARIONETTE_SIM_BACKEND")
            or ""
        )
        .strip()
        .lower()
    )
    return backend == "ros2" or os.environ.get("MARIONETTE_LIVE_PROGRESS") == "1"


def make_pytest_progress_fn(config: Any) -> Callable[[str], None] | None:
    """Return an unbuffered writer bypassing pytest capture when live progress is enabled."""
    if not _progress_enabled(config):
        return None

    def _write(line: str) -> None:
        stream = getattr(sys, "__stderr__", None) or sys.stderr
        stream.write(f"{line}\n")
        stream.flush()

    return _write


def register_sim_helper(node: Any, helper: MarionetteSimHelper) -> None:
    """Attach a test's ``MarionetteSimHelper`` to the session collector for artifact export."""
    store = getattr(node.config, _HELPERS_KEY, None)
    if store is None:
        store = {}
        setattr(node.config, _HELPERS_KEY, store)
    store[node.nodeid] = helper


def _extract_xyz(pose: Any) -> tuple[float, float, float]:
    """Extract ``(x, y, z)`` coordinates from a Pose-like object, mapping, or sequence."""
    if hasattr(pose, "x") and hasattr(pose, "y"):
        return (float(pose.x), float(pose.y), float(getattr(pose, "z", 0.0)))
    if isinstance(pose, Mapping) and "x" in pose and "y" in pose:
        return (float(pose["x"]), float(pose["y"]), float(pose.get("z", 0.0)))
    if isinstance(pose, Sequence) and not isinstance(pose, (str, bytes)) and len(pose) in (2, 3):
        z = float(pose[2]) if len(pose) == 3 else 0.0
        return (float(pose[0]), float(pose[1]), z)
    raise TypeError(f"Unsupported pose representation: {pose!r}")


def _extract_yaw(pose: Any) -> float:
    """Extract ``yaw`` in radians from a Pose-like object or mapping (default ``0.0``)."""
    if hasattr(pose, "yaw"):
        return float(pose.yaw)
    if isinstance(pose, Mapping) and "yaw" in pose:
        return float(pose["yaw"])
    return 0.0


def _yaw_error(actual_yaw: float, target_yaw: float) -> float:
    """Return shortest absolute angular distance in radians."""
    diff = actual_yaw - target_yaw
    return abs(math.atan2(math.sin(diff), math.cos(diff)))


class MarionetteAssertions:
    """Lightweight assertion helpers exposed via the ``marionette_assert`` fixture."""

    def pose_within(self, actual: Any, target: Any, tol_m: float = 0.03) -> bool:
        """Return whether ``actual`` is within ``tol_m`` meters of ``target``."""
        if tol_m < 0:
            raise ValueError(f"tol_m must be >= 0, got {tol_m!r}.")
        return math.dist(_extract_xyz(actual), _extract_xyz(target)) <= tol_m

    def assert_finite_vec(self, vec: Sequence[float], label: str = "vector") -> None:
        """Assert every element of ``vec`` is finite (not NaN or Inf)."""
        for idx, value in enumerate(vec):
            if not math.isfinite(float(value)):
                raise AssertionError(f"{label}[{idx}] is not finite: {value!r}")

    def assert_in_range(self, value: float, low: float, high: float, label: str = "value") -> float:
        """Assert ``low <= value <= high`` and return ``value``."""
        val = float(value)
        if not math.isfinite(val) or val < low or val > high:
            raise AssertionError(f"{label} {val!r} out of range [{low}, {high}]")
        return val

    def assert_unit_vector(
        self, vec: Sequence[float], tol: float = 1e-3, label: str = "normal"
    ) -> float:
        """Assert ``vec`` has Euclidean norm within ``tol`` of ``1.0``."""
        self.assert_finite_vec(vec, label=label)
        norm = math.sqrt(sum(float(v) * float(v) for v in vec))
        if abs(norm - 1.0) > tol:
            raise AssertionError(f"{label} norm {norm:.6f} deviates from 1.0 by > {tol}")
        return norm

    def assert_pose_error_within(
        self,
        estimated: Any,
        truth: Any,
        *,
        max_pos_m: float = 0.03,
        max_yaw_rad: float = 0.0175,
    ) -> tuple[float, float]:
        """Assert XY position and yaw error between ``estimated`` and ``truth``."""
        pos_err = math.dist(_extract_xyz(estimated), _extract_xyz(truth))
        yaw_err = _yaw_error(_extract_yaw(estimated), _extract_yaw(truth))
        if pos_err > max_pos_m:
            raise AssertionError(f"Position error {pos_err:.4f} m exceeds max {max_pos_m:.4f} m")
        if yaw_err > max_yaw_rad:
            raise AssertionError(f"Yaw error {yaw_err:.4f} rad exceeds max {max_yaw_rad:.4f} rad")
        return pos_err, yaw_err

    def assert_trajectory_rmse(
        self,
        estimated_poses: Sequence[Any],
        truth_poses: Sequence[Any],
        *,
        max_pos_rmse_m: float = 0.05,
        max_yaw_rmse_rad: float | None = None,
    ) -> tuple[float, float | None]:
        """Assert offline SLAM/odometry ATE RMSE between aligned pose sequences."""
        if not estimated_poses or len(estimated_poses) != len(truth_poses):
            raise ValueError("estimated_poses and truth_poses must be non-empty and equal length.")
        n = len(estimated_poses)
        pos_sq = sum(
            math.dist(_extract_xyz(est), _extract_xyz(gt)) ** 2
            for est, gt in zip(estimated_poses, truth_poses, strict=True)
        )
        pos_rmse = math.sqrt(pos_sq / n)
        if pos_rmse > max_pos_rmse_m:
            raise AssertionError(
                f"Trajectory position RMSE {pos_rmse:.4f} m exceeds max {max_pos_rmse_m:.4f} m"
            )
        yaw_rmse: float | None = None
        if max_yaw_rmse_rad is not None:
            yaw_sq = sum(
                _yaw_error(_extract_yaw(est), _extract_yaw(gt)) ** 2
                for est, gt in zip(estimated_poses, truth_poses, strict=True)
            )
            yaw_rmse = math.sqrt(yaw_sq / n)
            if yaw_rmse > max_yaw_rmse_rad:
                raise AssertionError(
                    f"Trajectory yaw RMSE {yaw_rmse:.4f} rad exceeds max {max_yaw_rmse_rad:.4f} rad"
                )
        return pos_rmse, yaw_rmse


def _parse_tier_option(raw: str | None) -> int | str | None:
    if raw is None:
        return None
    normalized = raw.strip()
    if normalized in {"1", "2", "3"}:
        return int(normalized)
    if normalized in {"unit", "hil"}:
        return normalized
    raise pytest.UsageError(f"Invalid --marionette-tier {raw!r}: expected unit, 1, 2, 3, or hil.")


def _load_optional_manifest(config: Any) -> MarionetteConfig | None:
    raw_path = config.getoption("--marionette-manifest", default=None)
    manifest_path = Path(raw_path) if raw_path else Path(config.rootpath) / "marionette.yaml"
    if not manifest_path.is_file():
        return None
    try:
        return load_workspace_config(manifest_path)
    except (OSError, ValueError):
        return None


def _resolve_marker_meta(
    marker: pytest.Mark,
    manifest: MarionetteConfig | None,
) -> tuple[int | str | None, int, str, str | None]:
    subsystem = marker.kwargs.get("subsystem")
    contract_id = marker.kwargs.get("contract")
    tier = marker.kwargs.get("tier")
    priority = marker.kwargs.get("priority")
    wave = marker.kwargs.get("wave")
    stage = marker.kwargs.get("stage")

    if manifest is not None and subsystem in manifest.subsystems:
        for spec in manifest.subsystems[subsystem].contracts:
            if spec.id == contract_id:
                if tier is None:
                    tier = spec.required_tier
                if priority is None:
                    priority = spec.priority
                if wave is None:
                    wave = spec.wave
                if stage is None:
                    stage = spec.stage
                break

    resolved_priority = DEFAULT_PRIORITY if priority is None else int(priority)
    resolved_wave = wave if wave in WAVE_ORDER else "mutating-fast"
    return tier, resolved_priority, resolved_wave, stage


def pytest_addoption(parser: Any) -> None:
    """Register RoMarionette CLI options for wave/tier selection."""
    group = parser.getgroup("marionette")
    group.addoption(
        "--marionette-manifest",
        action="store",
        default=None,
        help="Path to marionette.yaml for SSoT contract inheritance.",
    )
    group.addoption(
        "--marionette-tier",
        action="store",
        default=None,
        help="Filter @covers tests strictly by tier (unit, 1, 2, 3, hil).",
    )
    group.addoption(
        "--marionette-render-media",
        action="store_true",
        default=False,
        help="Opt-in to render evidence_sheet.png and evidence.mp4 when [media]/ffmpeg exist.",
    )
    group.addoption(
        "--marionette-require-expectations",
        action="store",
        default=None,
        choices=["off", "warn", "error"],
        help="Override testing.require_expectations gate (off|warn|error).",
    )
    group.addoption(
        "--marionette-stage",
        action="store",
        default=None,
        help="Filter @covers tests by stage name.",
    )
    group.addoption(
        "--marionette-domain-id",
        action="store",
        type=int,
        default=None,
        help="ROS_DOMAIN_ID assigned to this pytest session.",
    )
    group.addoption(
        "--marionette-backend",
        action="store",
        choices=("fake", "ros2"),
        default=None,
        help="Simulation backend for marionette_sim (fake or ros2; env MARIONETTE_SIM_BACKEND).",
    )
    group.addoption(
        "--marionette-progress",
        action="store",
        choices=("auto", "on", "off"),
        default="auto",
        help="Stream live sim-time progress lines to stderr during Tier 2/3 tests.",
    )
    group.addoption(
        "--marionette-artifact-dir",
        action="store",
        default=None,
        help="Directory to write Marionette forensic artifact bundle at session end.",
    )
    group.addoption(
        "--marionette-profile",
        action="store",
        choices=("standard", "deep"),
        default=None,
        help="Profiler mode: standard (default stdlib) or deep (live py-spy attach).",
    )
    group.addoption(
        "--marionette-chaos",
        action="store",
        default=None,
        help="Activate a named chaos profile from marionette.yaml for each marionette_sim test.",
    )
    group.addoption(
        "--marionette-chaos-seed",
        action="store",
        type=int,
        default=None,
        help="Override the base seed for --marionette-chaos.",
    )


def pytest_configure(config: Any) -> None:
    """Register RoMarionette custom pytest markers without manifest assumptions."""
    config.addinivalue_line(
        "markers",
        "marionette_covers(subsystem, contract, tier=None, priority=None, wave=None, stage=None): "
        "declare contract coverage and ordering priority (inherits from marionette.yaml)",
    )
    config.addinivalue_line(
        "markers",
        "marionette_chaos(profile=None): marks tests that exercise fault injection via the Chaos Engine",
    )


def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """Filter @covers items by tier/stage and sort by (wave, priority, nodeid)."""
    target_tier = _parse_tier_option(config.getoption("--marionette-tier", default=None))
    target_stage = config.getoption("--marionette-stage", default=None)
    manifest = _load_optional_manifest(config)

    marked: list[tuple[tuple[int, int, str], Any]] = []
    unmarked: list[Any] = []
    deselected: list[Any] = []

    for item in items:
        marker = item.get_closest_marker("marionette_covers")
        if marker is None:
            if target_tier is not None or target_stage is not None:
                deselected.append(item)
            else:
                unmarked.append(item)
            continue

        tier, priority, wave, stage = _resolve_marker_meta(marker, manifest)
        if target_tier is not None and not (
            type(tier) is type(target_tier) and tier == target_tier
        ):
            deselected.append(item)
            continue
        if target_stage is not None and stage != target_stage:
            deselected.append(item)
            continue

        marked.append(((WAVE_ORDER.index(wave), priority, item.nodeid), item))

    if deselected:
        config.hook.pytest_deselected(items=deselected)

    marked.sort(key=lambda entry: entry[0])
    items[:] = [item for _key, item in marked] + unmarked


@pytest.fixture
def marionette_config(request: pytest.FixtureRequest) -> MarionetteConfig | None:
    """Return the loaded ``MarionetteConfig`` manifest if present."""
    return _load_optional_manifest(request.config)


@pytest.fixture
def marionette_topics(marionette_config: MarionetteConfig | None) -> dict[str, str]:
    """Return the SSoT ``topics`` map from ``marionette.yaml`` (empty dict if absent)."""
    return dict(marionette_config.topics) if marionette_config is not None else {}


def pytest_runtest_setup(item: Any) -> None:
    fn = make_pytest_progress_fn(item.config)
    if fn is not None:
        fn(f"[marionette] > {item.nodeid}")


def pytest_runtest_makereport(item: Any, call: Any) -> None:
    if call.when != "call":
        return
    cases = getattr(item.config, _CASES_KEY, None)
    if cases is None:
        cases = []
        setattr(item.config, _CASES_KEY, cases)

    status = "passed" if call.excinfo is None else "failed"
    message = str(call.excinfo.value) if call.excinfo is not None else ""
    helpers = getattr(item.config, _HELPERS_KEY, {})
    helper = helpers.get(item.nodeid)
    metrics = dict(helper.metrics) if helper is not None else {}
    sim_t = float(helper.sim_time()) if helper is not None else 0.0
    cases.append(
        CaseReport(
            full_name=item.nodeid,
            suite=item.parent.name if item.parent else "pytest",
            status=status,
            sim_time_s=sim_t,
            wall_time_s=float(call.duration),
            message=message,
            metrics=metrics,
        )
    )
    fn = make_pytest_progress_fn(item.config)
    if fn is not None:
        icon = "PASS" if status == "passed" else "FAIL"
        fn(f"[marionette] [{icon}] {item.nodeid} (wall={call.duration:.2f}s, sim={sim_t:.2f}s)")


def pytest_sessionstart(session: Any) -> None:
    raw_dir = session.config.getoption("--marionette-artifact-dir", default=None)
    if raw_dir:
        prof = SessionProfiler()
        prof.start()
        setattr(session.config, _PROFILER_KEY, prof)
        if session.config.getoption("--marionette-profile", default=None) == "deep":
            deep_mgr = DeepProfilerManager(Path(raw_dir))
            deep_mgr.start()
            setattr(session.config, _DEEP_PROFILER_KEY, deep_mgr)


def _resolve_git_commit() -> str:
    env_commit = os.environ.get("GIT_COMMIT")
    if env_commit:
        return env_commit
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except OSError:
        pass
    return "unknown"


_IGNORED_WORLD_DIRS = frozenset({"build", "install", "log", ".marionette", ".venv", ".git"})


def _find_manifest_world_shapes(
    manifest: MarionetteConfig | None, manifest_path: Path | None
) -> list[Any]:
    if manifest is None or manifest_path is None:
        return []
    root = manifest_path.parent
    world_name = manifest.simulation.world_name
    search_roots = (root / "src", root) if (root / "src").is_dir() else (root,)
    for base in search_roots:
        for candidate in sorted(base.rglob(f"{world_name}.sdf")):
            try:
                rel_parts = candidate.relative_to(root).parts
            except ValueError:
                rel_parts = candidate.parts
            if any(part in _IGNORED_WORLD_DIRS for part in rel_parts):
                continue
            try:
                shapes = load_sdf_map_geometry(candidate)
            except OSError:
                continue
            if shapes:
                return shapes
    return []


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    raw_dir = session.config.getoption("--marionette-artifact-dir", default=None)
    if not raw_dir:
        return
    artifact_dir = Path(raw_dir)
    helpers: dict[str, MarionetteSimHelper] = getattr(session.config, _HELPERS_KEY, {})
    expect_ledgers: dict[str, ExpectationLedger] = getattr(session.config, _EXPECT_LEDGERS_KEY, {})
    expect_recorders: dict[str, EvidenceRecorder] = getattr(
        session.config, _EXPECT_RECORDERS_KEY, {}
    )
    cases: list[CaseReport] = getattr(session.config, _CASES_KEY, [])
    manifest = _load_optional_manifest(session.config)
    raw_manifest_path = session.config.getoption("--marionette-manifest", default=None)
    manifest_path = (
        Path(raw_manifest_path)
        if raw_manifest_path
        else Path(session.config.rootpath) / "marionette.yaml"
    )
    prof: SessionProfiler | None = getattr(session.config, _PROFILER_KEY, None)
    cpu_text: str | None = None
    cpu_svg: str | None = None
    heap_info: dict[str, object] | None = None
    if prof is not None:
        prof.stop()
        cpu_text = prof.cpu_profile_text()
        cpu_svg = prof.render_cpu_flamegraph_svg()
        heap_info = prof.heap_summary()

    all_timeline: list[dict[str, object]] = []
    all_telemetry: list[Any] = []
    metrics_by_test: dict[str, object] = {}
    forensics_by_test: dict[str, object] = {}
    log_chunks: list[str] = []
    merged_expectations: list[dict[str, Any]] = []
    merged_invariants: list[dict[str, Any]] = []
    merged_steps: list[dict[str, Any]] = []
    all_frames: list[Any] = []
    map_shapes: list[Any] = []
    first_failed_exp: Any | None = None
    seen_ledgers: set[int] = set()
    chaos_summaries: list[dict[str, Any]] = []

    for nodeid, helper in helpers.items():
        for entry in helper.timeline:
            all_timeline.append({"test": nodeid, **entry})
        all_telemetry.extend(helper.telemetry_samples)
        metrics_by_test[nodeid] = dict(helper.metrics)
        forensics_by_test[nodeid] = helper.latest_forensics()
        log_text = helper.sim_log_text()
        if log_text:
            log_chunks.append(log_text)
        cs = helper.chaos_summary()
        if cs is not None:
            chaos_summaries.append(cs)
        ledger = helper.expectation_ledger
        seen_ledgers.add(id(ledger))
        data = ledger.to_dict()
        merged_expectations.extend(data["expectations"])
        merged_invariants.extend(data["invariants"])
        merged_steps.extend(ledger.steps_to_list())
        if first_failed_exp is None:
            fails = ledger.failed_results()
            if fails:
                first_failed_exp = fails[0]
        if helper.evidence_recorder.frames:
            all_frames.extend(helper.evidence_recorder.frames)
        if not map_shapes and helper.evidence_recorder.map_shapes:
            map_shapes = list(helper.evidence_recorder.map_shapes)

    for ledger in expect_ledgers.values():
        if id(ledger) in seen_ledgers:
            continue
        data = ledger.to_dict()
        merged_expectations.extend(data["expectations"])
        merged_invariants.extend(data["invariants"])
        merged_steps.extend(ledger.steps_to_list())
        if first_failed_exp is None:
            fails = ledger.failed_results()
            if fails:
                first_failed_exp = fails[0]

    for recorder in expect_recorders.values():
        if recorder.frames:
            all_frames.extend(recorder.frames)

    if not map_shapes and all_frames:
        map_shapes = _find_manifest_world_shapes(manifest, manifest_path)

    expectations_payload: dict[str, Any] = {
        "summary": {
            "total": len(merged_expectations),
            "passed": sum(1 for e in merged_expectations if e.get("passed")),
            "failed": sum(1 for e in merged_expectations if not e.get("passed")),
            "invariants_total": len(merged_invariants),
            "invariants_failed": sum(1 for e in merged_invariants if not e.get("passed")),
            "steps_total": len(merged_steps),
            "steps_failed": sum(1 for s in merged_steps if not s.get("passed")),
        },
        "has_expectations": len(merged_expectations) > 0,
        "expectations": merged_expectations,
        "invariants": merged_invariants,
    }

    req_policy = session.config.getoption("--marionette-require-expectations", default=None) or (
        manifest.testing.require_expectations if manifest is not None else "warn"
    )
    hollow_fail = (
        req_policy == "error" and bool(helpers) and not expectations_payload["has_expectations"]
    )

    breaches = (
        evaluate_budgets(all_telemetry, manifest.performance_budgets)
        if manifest is not None and all_telemetry
        else []
    )
    passed = exitstatus == 0 and not breaches and not hollow_fail
    failed_msgs = [c.message for c in cases if c.status != "passed" and c.message]
    if hollow_fail:
        failed_msgs.append("ZERO_EXPECTATIONS: test run recorded zero explicit expectations")
    model_sha = None
    if manifest is not None and manifest.models:
        model_sha = next(iter(manifest.models.values())).sha256
    summary = RunSummary(
        suite=manifest.project if manifest is not None else "pytest",
        passed=passed,
        git_commit=_resolve_git_commit(),
        model_sha256=model_sha,
        sim_time_s=max((c.sim_time_s for c in cases), default=0.0),
        failure_reason="; ".join(failed_msgs) if failed_msgs else None,
        last_transitions=[str(e.get("message", "")) for e in all_timeline[-5:]],
    )
    chaos_info: dict[str, Any] | None = None
    if chaos_summaries:
        merged_counts: dict[str, int] = {}
        merged_backend: dict[str, str] = {}
        merged_events: list[dict[str, Any]] = []
        total_events = 0
        for cs in chaos_summaries:
            total_events += int(cs.get("events_fired", 0))
            for k, v in (cs.get("counts") or {}).items():
                merged_counts[k] = merged_counts.get(k, 0) + int(v)
            merged_backend.update(cs.get("backend_info") or {})
            merged_events.extend(cs.get("events") or [])
        chaos_info = {
            "profile": chaos_summaries[0].get("profile"),
            "seed": chaos_summaries[0].get("seed"),
            "events_fired": total_events,
            "zero_chaos_warning": total_events == 0,
            "counts": merged_counts,
            "backend_info": merged_backend,
            "events": merged_events,
        }

    write_artifact_bundle(
        artifact_dir,
        summary,
        all_timeline,
        metrics=metrics_by_test,
        forensics=forensics_by_test,
        telemetry=all_telemetry,
        budget_breaches=breaches,
        sim_logs="\n".join(log_chunks),
        cases=[asdict(c) for c in cases],
        heap_summary=heap_info,
        cpu_profile_text=cpu_text,
        cpu_flamegraph_svg=cpu_svg,
        rss_cpu_timeline_svg=render_rss_cpu_timeline_svg(all_telemetry),
        expectations=expectations_payload,
        steps=merged_steps,
        evidence_frames=all_frames or None,
        map_shapes=map_shapes or None,
        evidence_max_tiles=manifest.testing.evidence_max_tiles if manifest is not None else 16,
        bringup_grace_sim_s=manifest.testing.invariants.bringup_grace_sim_s
        if manifest is not None
        else 3.0,
        chaos_info=chaos_info,
    )
    (artifact_dir / "junit.xml").write_text(
        render_junit_xml(summary.suite, cases), encoding="utf-8"
    )
    stream = getattr(sys, "__stderr__", None) or sys.stderr
    if session.config.getoption("--marionette-render-media", default=False) and all_frames:
        media_status = render_bundle_media(artifact_dir, formats=("png", "mp4"))
        stream.write(
            f"[marionette] Visual media ({media_status.get('status')}): {media_status.get('reason')}\n"
        )
    if not passed:
        ring = RollingRingBuffer(window_s=5.0)
        for ev in all_timeline:
            ring.push(
                RecordedEvent(
                    sim_time=float(ev.get("sim_time_s", 0.0) or 0.0),
                    topic=str(ev.get("topic", "/marionette/event")),
                    payload=dict(ev),
                )
            )
        clip_path = artifact_dir / "failure_clip.jsonl"
        ring.flush_jsonl(clip_path)
        card = format_root_cause_card(
            summary,
            replay_path=str(clip_path),
            failed_expectation=first_failed_exp,
            chaos_info=chaos_info,
        )
        (artifact_dir / "root_cause_card.txt").write_text(card + "\n", encoding="utf-8")
        stream.write(card + "\n")
    if hollow_fail and exitstatus == 0:
        session.exitstatus = 1
    deep_mgr: DeepProfilerManager | None = getattr(session.config, _DEEP_PROFILER_KEY, None)
    if deep_mgr is not None:
        deep_status = deep_mgr.stop()
        stream.write(
            f"[marionette] Deep profile ({deep_status.get('tool')}): {deep_status.get('status')}\n"
        )
    stream.write(f"[marionette] Artifacts written to: {artifact_dir}\n")
    stream.flush()


@pytest.fixture
def marionette_profiler(request: pytest.FixtureRequest) -> SessionProfiler:
    """Provide the active session ``SessionProfiler`` (or a fresh instance if unset)."""
    profiler = getattr(request.config, _PROFILER_KEY, None)
    if isinstance(profiler, SessionProfiler):
        return profiler
    return SessionProfiler()


@pytest.fixture
def marionette_sim(request: pytest.FixtureRequest) -> Any:
    """Provide ``MarionetteSimHelper`` backed by ``FakeSimBackend`` or live ``Ros2SimBackend``."""
    backend_name = (
        (
            request.config.getoption("--marionette-backend", default=None)
            or os.environ.get("MARIONETTE_SIM_BACKEND")
            or "fake"
        )
        .strip()
        .lower()
    )
    progress_fn = make_pytest_progress_fn(request.config)
    manifest = _load_optional_manifest(request.config)
    raw_manifest_path = request.config.getoption("--marionette-manifest", default=None)
    manifest_path = (
        Path(raw_manifest_path)
        if raw_manifest_path
        else Path(request.config.rootpath) / "marionette.yaml"
    )
    inv_cfg = manifest.testing.invariants if manifest is not None else None
    map_shapes = _find_manifest_world_shapes(manifest, manifest_path)
    chaos_profile = request.config.getoption("--marionette-chaos", default=None)
    chaos_seed = request.config.getoption("--marionette-chaos-seed", default=None)
    if backend_name == "ros2":
        from romarionette.core.sim.ros_backend import Ros2SimBackend

        if manifest is None:
            raise pytest.UsageError(
                "--marionette-backend=ros2 requires a valid marionette.yaml manifest."
            )
        domain_id = request.config.getoption("--marionette-domain-id", default=None)
        backend = Ros2SimBackend(manifest, domain_id=domain_id)
        helper = MarionetteSimHelper(
            backend,
            progress_fn=progress_fn,
            invariants_config=inv_cfg,
            map_shapes=map_shapes,
            config=manifest,
        )
        register_sim_helper(request.node, helper)
        try:
            if chaos_profile:
                with helper.chaos(chaos_profile, seed_override=chaos_seed):
                    yield helper
            else:
                yield helper
        finally:
            backend.close()
        return
    helper = MarionetteSimHelper(
        FakeSimBackend(),
        progress_fn=progress_fn,
        invariants_config=inv_cfg,
        map_shapes=map_shapes,
        config=manifest,
    )
    register_sim_helper(request.node, helper)
    if chaos_profile:
        with helper.chaos(chaos_profile, seed_override=chaos_seed):
            yield helper
    else:
        yield helper


@pytest.fixture
def marionette_chaos(request: pytest.FixtureRequest) -> Any:
    """Return the active CLI-configured ``ChaosSession`` for this test, or ``None``."""
    helpers: dict[str, MarionetteSimHelper] = getattr(request.config, _HELPERS_KEY, {})
    helper = helpers.get(request.node.nodeid)
    if helper is None:
        if "marionette_sim" in request.fixturenames:
            helper = request.getfixturevalue("marionette_sim")
        else:
            return None
    return helper.active_chaos


@pytest.fixture
def marionette_expect(request: pytest.FixtureRequest) -> ExpectationFacade:
    """Provide ``ExpectationFacade`` bound to ``marionette_sim`` or standalone for unit tests."""
    helpers: dict[str, MarionetteSimHelper] = getattr(request.config, _HELPERS_KEY, {})
    helper = helpers.get(request.node.nodeid)
    if helper is not None:
        return helper.expect
    store = getattr(request.config, _EXPECT_LEDGERS_KEY, None)
    if store is None:
        store = {}
        setattr(request.config, _EXPECT_LEDGERS_KEY, store)
    rec_store = getattr(request.config, _EXPECT_RECORDERS_KEY, None)
    if rec_store is None:
        rec_store = {}
        setattr(request.config, _EXPECT_RECORDERS_KEY, rec_store)
    ledger = ExpectationLedger()
    recorder = EvidenceRecorder()
    store[request.node.nodeid] = ledger
    rec_store[request.node.nodeid] = recorder
    return ExpectationFacade(helper=None, ledger=ledger, evidence_recorder=recorder)


@pytest.fixture
def marionette_bag() -> MarionetteBagHelper:
    """Provide a fresh ``MarionetteBagHelper`` for zero-Gazebo Tier 1 tests."""
    return MarionetteBagHelper()


@pytest.fixture
def marionette_assert() -> MarionetteAssertions:
    """Provide lightweight spatial and contract assertion helpers for tests."""
    return MarionetteAssertions()


class MarionetteHilFixture:
    """Manifest-wired HIL session helper exposed via the ``marionette_hil`` fixture."""

    def __init__(self, manifest: MarionetteConfig | None, artifact_dir: Path | None) -> None:
        self.manifest = manifest
        self.artifact_dir = artifact_dir
        self.reports: list[dict[str, Any]] = []

    def config_for(self, robot_id: str) -> Any:
        from romarionette.core.sim.hil import HilSessionConfig

        if self.manifest is None:
            raise pytest.UsageError("marionette_hil requires a valid marionette.yaml manifest.")
        return HilSessionConfig.from_robot(robot_id, self.manifest)

    def run_session(
        self,
        robot_id: str,
        transport: Any,
        events: Sequence[RecordedEvent],
        *,
        max_response_latency_ms: float | None = None,
        is_loopback: bool = True,
        verify_config_sha256: bool | None = None,
        network_chaos: Any = None,
    ) -> tuple[Any, Any]:
        from romarionette.core.sim.hil import HilReplaySession, write_hil_artifact_bundle
        from romarionette.core.workspace.codegen import compute_config_sha256

        cfg_sha: str | None = None
        latency = max_response_latency_ms
        do_handshake = verify_config_sha256
        if self.manifest is not None and robot_id in self.manifest.robots:
            cfg_sha = compute_config_sha256(self.manifest)
            hcfg = self.config_for(robot_id)
            if latency is None:
                latency = hcfg.max_latency_ms
            if do_handshake is None:
                do_handshake = hcfg.verify_config_sha256
        session = HilReplaySession(
            transport,
            events,
            max_response_latency_ms=latency if latency is not None else 50.0,
            network_chaos=network_chaos,
        )
        handshake = None
        if do_handshake and cfg_sha is not None:
            handshake = session.verify_config_sha256(cfg_sha)
        report = session.run()
        self.reports.append(
            {
                "robot_id": robot_id,
                "is_loopback": is_loopback,
                "report": asdict(report),
                "handshake": asdict(handshake) if handshake is not None else None,
            }
        )
        if self.artifact_dir is not None:
            write_hil_artifact_bundle(
                self.artifact_dir / "hil" / robot_id,
                robot_id,
                report,
                is_loopback=is_loopback,
                handshake=handshake,
                config_sha256=cfg_sha,
            )
        return report, handshake


@pytest.fixture
def marionette_hil(request: pytest.FixtureRequest) -> MarionetteHilFixture:
    """Provide manifest-wired HIL replay helper persisting forensic artifacts."""
    manifest = _load_optional_manifest(request.config)
    raw_dir = request.config.getoption("--marionette-artifact-dir", default=None)
    artifact_dir = Path(str(raw_dir)).resolve() if raw_dir else None
    return MarionetteHilFixture(manifest, artifact_dir)
