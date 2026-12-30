"""Tier 1 sample vision tests (bag/mock, zero Gazebo)."""

from __future__ import annotations

import sys
from pathlib import Path

from romarionette.core.artifacts.recorder import load_recorded_events
from romarionette.core.sim.chaos import NetworkFaultConfig, NetworkFaultEngine
from romarionette.core.sim.harness import MarionetteBagHelper
from romarionette.core.testing.perception_eval import BoundingBox
from romarionette.pytest_plugin.markers import marionette_covers

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "shared" / "fleet_common"))
sys.path.insert(0, str(_SAMPLE_ROOT / "src" / "robot_1" / "beacon_vision"))

from beacon_vision.beacon_tracker import BeaconTracker
from fleet_common.box_merger import merge_occluded_boxes


@marionette_covers("vision", "beacon_occlusion_merge", tier=1)
def test_beacon_occlusion_merge(marionette_assert, marionette_expect) -> None:
    merged = merge_occluded_boxes([(10, 10, 40, 80), (50, 10, 80, 80)], max_gap=15.0)
    assert merged == [(10, 10, 80, 80)]

    frames = [
        (
            [BoundingBox(10, 10, 80, 80, cls="beacon", track_id=1)],
            [BoundingBox(10, 10, 80, 80, cls="beacon", score=0.95, track_id=1)],
        ),
        (
            [BoundingBox(14, 12, 84, 82, cls="beacon", track_id=1)],
            [BoundingBox(14, 12, 84, 82, cls="beacon", score=0.93, track_id=1)],
        ),
    ]
    metrics = marionette_expect.perception_detections(
        frames,
        min_precision=0.9,
        min_recall=0.9,
        max_id_switches=0,
        image_size=(160, 120),
        raw_boxes_per_frame=[
            [(10, 10, 40, 80), (50, 10, 80, 80)],
            [(14, 12, 44, 82), (54, 12, 84, 82)],
        ],
        label="beacon_occlusion_merge",
    )
    assert metrics["beacon"].precision >= 0.9
    assert metrics["beacon"].recall >= 0.9
    assert metrics["beacon"].id_switches == 0

    bag = MarionetteBagHelper(
        load_recorded_events(_SAMPLE_ROOT / "recordings" / "beacon_clip.jsonl")
    )
    assert len(bag.markers()) == 2
    assert len(bag.filter_topic("/odom")) >= 4
    assert bag.sim_duration_s() >= 1.0
    marionette_assert.assert_finite_vec((1.05, 0.22, 0.5))
    marionette_assert.assert_in_range(0.95, 0.0, 1.0, label="confidence")


@marionette_covers("vision", "beacon_tracker_stability", tier=1)
def test_beacon_tracker_stability() -> None:
    tracker = BeaconTracker(max_lost_frames=3, decay=0.85)
    chaos = NetworkFaultEngine(
        NetworkFaultConfig(latency_ms=25.0, jitter_ms=5.0, drop_rate=0.2, seed=42)
    )
    assert tracker.update((1.0, 0.0, 0.5), dt=0.1) == (1.0, 0.0, 0.5)
    assert tracker.update((1.1, 0.0, 0.5), dt=0.1) == (1.1, 0.0, 0.5)

    # Simulate occlusion coasting across dropped frames
    coasted = tracker.update(None, dt=0.1)
    assert coasted is not None and coasted[0] > 1.1
    assert 0.0 < tracker.confidence < 1.0

    # Verify network fault engine introduces deterministic latency/drops
    outcomes = [chaos.apply(float(i) * 0.1, f"frame-{i}") for i in range(30)]
    assert any(deliveries for deliveries in outcomes)
    assert any(not deliveries for deliveries in outcomes)
