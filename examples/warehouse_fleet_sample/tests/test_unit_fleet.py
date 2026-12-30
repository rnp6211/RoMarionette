"""Unit tests for warehouse_fleet_sample pure-Python robotics algorithms."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.pytest_plugin.markers import marionette_covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from beacon_vision.beacon_detector import (
    BeaconDetection,
    estimate_pinhole_range_x,
    smooth_range_ema,
)
from beacon_vision.beacon_tracker import BeaconTracker
from dock_control.approach_controller import compute_dock_recovery_vx
from dock_control.mission_controller import DockMissionController
from fleet_common.box_merger import merge_occluded_boxes


@marionette_covers("vision", "beacon_occlusion_merge", tier="unit")
def test_unit_merge_occluded_boxes() -> None:
    assert merge_occluded_boxes([(10, 10, 40, 80), (50, 10, 80, 80)], max_gap=15.0) == [
        (10, 10, 80, 80)
    ]


@marionette_covers("vision", "beacon_tracker_stability", tier="unit")
def test_unit_beacon_tracker_coasts_on_occlusion() -> None:
    tracker = BeaconTracker(max_lost_frames=3, decay=0.85)
    assert tracker.update((1.0, 0.0, 0.5), dt=0.1) == (1.0, 0.0, 0.5)
    assert tracker.update((1.1, 0.0, 0.5), dt=0.1) == (1.1, 0.0, 0.5)
    coasted = tracker.update(None, dt=0.1)
    assert coasted is not None and coasted[0] > 1.1
    assert 0.0 < tracker.confidence < 1.0


@marionette_covers("control", "hold_no_drift", tier="unit")
def test_unit_dock_controller_estop_zeros_output() -> None:
    ctrl = DockMissionController(target_xy=(1.0, 0.0))
    ctrl.estop()
    assert ctrl.stage == "SAFE_IDLE"
    assert ctrl.step(dt=0.1) == (0.0, 0.0)


@marionette_covers("control", "sensor_slip_recovery", tier="unit")
def test_unit_dock_recovery_cancels_odom_slip_with_beacon_and_rides_blackout() -> None:
    # Slipped odom under-reports x=0.75 when true x=1.00 (beacon_rel_x=1.00) -> must stop.
    assert compute_dock_recovery_vx(0.75, beacon_rel_x=1.00) == 0.0
    # Slipped odom at x=0.25 with true x=0.50 (beacon_rel_x=1.50) -> drives forward.
    assert compute_dock_recovery_vx(0.25, beacon_rel_x=1.50) > 0.0
    # Beacon blackout (beacon_rel_x=None) -> falls back cleanly to odom.
    assert compute_dock_recovery_vx(0.50, beacon_rel_x=None) > 0.0
    assert compute_dock_recovery_vx(1.00, beacon_rel_x=None) == 0.0


@marionette_covers("vision", "beacon_occlusion_merge", tier="unit")
def test_unit_pinhole_beacon_range_estimate() -> None:
    # At 160x120, hfov=1.047 rad => f_px ~= 138.6.
    # For beacon diameter 0.20m, cam_offset_x=0.20m, cam_dz=0.30m:
    # - 15px sphere => slant_d ~= 1.85m, horiz_x ~= 1.82m, base_link_x ~= 2.02m
    far = BeaconDetection(
        cx=80.0,
        cy=50.0,
        x1=73,
        y1=43,
        x2=87,
        y2=57,
        pixel_count=177,
        confidence=0.8,
        fragment_count=1,
    )
    far_x = estimate_pinhole_range_x(
        far, image_width=160, hfov_rad=1.047, beacon_diameter_m=0.20, cam_offset_x=0.20, cam_dz=0.30
    )
    assert abs(far_x - 2.02) <= 0.08

    # - 32px sphere => slant_d ~= 0.87m, horiz_x ~= 0.81m, base_link_x ~= 1.01m
    near = BeaconDetection(
        cx=80.0,
        cy=50.0,
        x1=64,
        y1=34,
        x2=95,
        y2=65,
        pixel_count=804,
        confidence=0.8,
        fragment_count=1,
    )
    near_x = estimate_pinhole_range_x(
        near,
        image_width=160,
        hfov_rad=1.047,
        beacon_diameter_m=0.20,
        cam_offset_x=0.20,
        cam_dz=0.30,
    )
    assert abs(near_x - 1.01) <= 0.08

    # Vertical bar occluder halving width keeps height intact -> same range estimate.
    occluded = BeaconDetection(
        cx=80.0,
        cy=50.0,
        x1=74,
        y1=34,
        x2=86,
        y2=65,
        pixel_count=300,
        confidence=0.7,
        fragment_count=2,
    )
    occ_x = estimate_pinhole_range_x(
        occluded,
        image_width=160,
        hfov_rad=1.047,
        beacon_diameter_m=0.20,
        cam_offset_x=0.20,
        cam_dz=0.30,
    )
    assert abs(occ_x - near_x) <= 0.02


@marionette_covers("control", "hold_no_drift", tier="unit")
def test_unit_ema_range_filter_and_dock_hysteresis() -> None:
    assert smooth_range_ema(None, 2.0) == 2.0
    damped = smooth_range_ema(1.00, 1.04, alpha=0.35)
    assert 1.01 <= damped <= 1.02
    assert smooth_range_ema(1.00, 2.00, alpha=0.35, jump_reset_m=0.5) == 2.00

    # Once docked, +/-4cm quantization chatter keeps vx == 0.0.
    assert (
        compute_dock_recovery_vx(
            0.96, beacon_rel_x=1.04, currently_docked=True, reengage_tol_m=0.06
        )
        == 0.0
    )
    # Real disturbance (>= 0.06m, e.g. skid/wrench) immediately re-engages drive.
    assert (
        compute_dock_recovery_vx(
            0.70, beacon_rel_x=1.30, currently_docked=True, reengage_tol_m=0.06
        )
        > 0.0
    )
    # 0.06m clean-camera pinhole bias at docked odom_x=0.975m does not trigger slip override.
    assert compute_dock_recovery_vx(0.975, beacon_rel_x=1.085) == 0.0
