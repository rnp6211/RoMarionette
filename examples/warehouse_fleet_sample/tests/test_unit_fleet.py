"""Unit tests for warehouse_fleet_sample pure-Python robotics algorithms."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.pytest_plugin.markers import marionette_covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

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
    assert compute_dock_recovery_vx(0.75, beacon_rel_x=1.00, odom_is_slipped=True) == 0.0
    # Slipped odom at x=0.25 with true x=0.50 (beacon_rel_x=1.50) -> drives forward.
    assert compute_dock_recovery_vx(0.25, beacon_rel_x=1.50, odom_is_slipped=True) > 0.0
    # Beacon blackout (beacon_rel_x=None) -> falls back cleanly to odom.
    assert compute_dock_recovery_vx(0.50, beacon_rel_x=None, odom_is_slipped=False) > 0.0
    assert compute_dock_recovery_vx(1.00, beacon_rel_x=None, odom_is_slipped=False) == 0.0
