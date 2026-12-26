"""Tier 1 sample vision tests (bag/mock, zero Gazebo)."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.core.chaos import ChaosConfig, ChaosProxy
from romarionette.core.harness import MarionetteBagHelper
from romarionette.core.perception_eval import BoundingBox, evaluate_detections
from romarionette.core.recorder import load_recorded_events
from romarionette.pytest_plugin.markers import covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))

from beacon_tracker import BeaconTracker
from box_merger import merge_occluded_boxes


@covers("vision", "beacon_occlusion_merge", tier=1)
def test_beacon_occlusion_merge(marionette_assert) -> None:
    merged = merge_occluded_boxes([(10, 10, 40, 80), (50, 10, 80, 80)], max_gap=15.0)
    assert merged == [(10, 10, 80, 80)]

    metrics = evaluate_detections(
        [
            (
                [BoundingBox(10, 10, 80, 80, cls="beacon", track_id=1)],
                [BoundingBox(10, 10, 80, 80, cls="beacon", score=0.95, track_id=1)],
            )
        ]
    )
    assert metrics["beacon"].tp == 1
    assert metrics["beacon"].id_switches == 0

    bag = MarionetteBagHelper(
        load_recorded_events(_SAMPLE_ROOT / "recordings" / "beacon_clip.jsonl")
    )
    assert len(bag.markers()) == 1
    assert bag.sim_duration_s() > 0.0
    marionette_assert.assert_finite_vec((1.2, 0.4, 0.5))
    marionette_assert.assert_in_range(0.95, 0.0, 1.0, label="confidence")


@covers("vision", "beacon_tracker_stability", tier=1)
def test_beacon_tracker_stability() -> None:
    tracker = BeaconTracker()
    chaos = ChaosProxy(ChaosConfig(latency_ms=25.0, jitter_ms=5.0, drop_rate=0.0, seed=42))
    delayed_t = chaos.apply(1.0)
    assert delayed_t is not None and delayed_t > 1.0
    assert tracker.update((1.0, 0.5, 0.2)) == (1.0, 0.5, 0.2)
    assert tracker.update(None) == (1.0, 0.5, 0.2)
