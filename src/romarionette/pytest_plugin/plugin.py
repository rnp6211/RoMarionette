"""Thin pytest plugin for RoMarionette."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from romarionette.core.harness import FakeSimBackend, MarionetteBagHelper, MarionetteSimHelper
from romarionette.core.runner import WAVE_ORDER
from romarionette.core.schema import DEFAULT_PRIORITY, MarionetteConfig, load_workspace_config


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


def pytest_configure(config: Any) -> None:
    """Register RoMarionette custom pytest markers without manifest assumptions."""
    config.addinivalue_line(
        "markers",
        "marionette_covers(subsystem, contract, tier=None, priority=None, wave=None, stage=None): "
        "declare contract coverage and ordering priority (inherits from marionette.yaml)",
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
def marionette_sim(request: pytest.FixtureRequest) -> Any:
    """Provide ``MarionetteSimHelper`` backed by ``FakeSimBackend`` or live ``Ros2SimBackend``."""
    import os

    backend_name = (
        (
            request.config.getoption("--marionette-backend", default=None)
            or os.environ.get("MARIONETTE_SIM_BACKEND")
            or "fake"
        )
        .strip()
        .lower()
    )
    if backend_name == "ros2":
        from romarionette.core.ros_backend import Ros2SimBackend

        manifest = _load_optional_manifest(request.config)
        if manifest is None:
            raise pytest.UsageError(
                "--marionette-backend=ros2 requires a valid marionette.yaml manifest."
            )
        domain_id = request.config.getoption("--marionette-domain-id", default=None)
        backend = Ros2SimBackend(manifest, domain_id=domain_id)
        try:
            yield MarionetteSimHelper(backend)
        finally:
            backend.close()
        return
    yield MarionetteSimHelper(FakeSimBackend())


@pytest.fixture
def marionette_bag() -> MarionetteBagHelper:
    """Provide a fresh ``MarionetteBagHelper`` for zero-Gazebo Tier 1 tests."""
    return MarionetteBagHelper()


@pytest.fixture
def marionette_assert() -> MarionetteAssertions:
    """Provide lightweight spatial and contract assertion helpers for tests."""
    return MarionetteAssertions()
