"""Unit tests for warehouse_fleet_sample pure-Python robotics algorithms."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.pytest_plugin.markers import marionette_covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_2" / "dock_control"))

from beacon_tracker import BeaconTracker
from box_merger import merge_occluded_boxes
from mission_controller import DockMissionController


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
