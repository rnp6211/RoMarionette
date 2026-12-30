"""Assertion and HIL replay fixture helpers for the Marionette pytest plugin."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from romarionette.core.artifacts.recorder import RecordedEvent
from romarionette.core.workspace.schema import MarionetteConfig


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


__all__ = [
    "MarionetteAssertions",
    "MarionetteHilFixture",
    "_extract_xyz",
    "_extract_yaw",
    "_yaw_error",
]
