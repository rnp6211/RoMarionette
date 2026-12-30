"""Tests for pytest wave/priority collection ordering and SSoT contract inheritance."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from romarionette.pytest_plugin.plugin import MarionetteAssertions


def test_pytest_orders_by_wave_and_priority_with_ssot_inheritance(tmp_path: Path) -> None:
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        """
version: 1
project: ssot_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
subsystems:
  vision:
    contracts:
      - id: stream_fresh
        required_tier: 1
        priority: P1
        wave: readonly-parallel
      - id: occlusion_recovery
        required_tier: 1
        priority: P0
        wave: mutating-fast
      - id: long_drift
        required_tier: 2
        priority: P3
        wave: mutating-slow
""",
        encoding="utf-8",
    )
    test_file = tmp_path / "test_demo.py"
    test_file.write_text(
        """
from romarionette.pytest_plugin.markers import marionette_covers

ORDER = []

@marionette_covers("vision", "long_drift")
def test_c_slow():
    ORDER.append("slow")

@marionette_covers("vision", "occlusion_recovery")
def test_b_fast():
    ORDER.append("fast")

@marionette_covers("vision", "stream_fresh")
def test_a_readonly():
    ORDER.append("readonly")
""",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(test_file), "--collect-only", "-q"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [line for line in proc.stdout.splitlines() if "test_demo.py::" in line]
    assert [line.split("::")[-1] for line in lines] == [
        "test_a_readonly",
        "test_b_fast",
        "test_c_slow",
    ]

    tier1 = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "--marionette-tier",
            "1",
            "--collect-only",
            "-q",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert tier1.returncode == 0, tier1.stdout + tier1.stderr
    assert "test_a_readonly" in tier1.stdout
    assert "test_b_fast" in tier1.stdout
    assert "test_c_slow" not in tier1.stdout


def test_marionette_assertions_extended_helpers() -> None:
    asserts = MarionetteAssertions()
    asserts.assert_finite_vec((1.0, 2.0, 3.0))
    assert asserts.assert_in_range(0.5, 0.0, 1.0, label="confidence") == 0.5
    assert abs(asserts.assert_unit_vector((0.0, 0.0, 1.0)) - 1.0) < 1e-6
    pos_err, yaw_err = asserts.assert_pose_error_within(
        {"x": 1.01, "y": 2.0, "yaw": 0.0},
        {"x": 1.0, "y": 2.0, "yaw": 0.005},
    )
    assert pos_err <= 0.03
    assert yaw_err <= 0.0175
    pos_rmse, yaw_rmse = asserts.assert_trajectory_rmse(
        [{"x": 0.0, "y": 0.0, "yaw": 0.0}, {"x": 1.02, "y": 0.0, "yaw": 0.0}],
        [{"x": 0.0, "y": 0.0, "yaw": 0.0}, {"x": 1.0, "y": 0.0, "yaw": 0.01}],
        max_pos_rmse_m=0.05,
        max_yaw_rmse_rad=0.02,
    )
    assert pos_rmse < 0.05
    assert yaw_rmse is not None and yaw_rmse < 0.02


def test_marionette_chaos_decorator_bare_and_with_profile() -> None:
    from romarionette.pytest_plugin.markers import marionette_chaos, marionette_covers

    @marionette_chaos
    def fn_bare() -> None:
        pass

    @marionette_chaos("floor_slip")
    def fn_profile() -> None:
        pass

    @marionette_covers("control", "hold_no_drift", tier=2)
    def fn_covers() -> None:
        pass

    assert any(m.name == "marionette_chaos" for m in fn_bare.pytestmark)
    prof_marks = [m for m in fn_profile.pytestmark if m.name == "marionette_chaos"]
    assert len(prof_marks) == 1
    assert prof_marks[0].kwargs.get("profile") == "floor_slip"
    assert any(m.name == "marionette_covers" for m in fn_covers.pytestmark)
