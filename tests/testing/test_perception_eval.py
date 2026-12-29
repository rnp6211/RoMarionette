"""Unit tests for pure-Python perception and tracking evaluation."""

from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.testing.perception_eval import (
    BoundingBox,
    ClassMetrics,
    compute_iou,
    evaluate_detections,
)


def test_dataclasses_are_frozen() -> None:
    box = BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car")
    metrics = ClassMetrics(tp=1, fp=0, fn=0, precision=1.0, recall=1.0, id_switches=0)

    with pytest.raises(FrozenInstanceError):
        box.x1 = 1.0  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        metrics.tp = 2  # type: ignore[misc]


def test_compute_iou_cases() -> None:
    a = BoundingBox(0.0, 0.0, 2.0, 2.0, cls="car")
    assert compute_iou(a, a) == pytest.approx(1.0)

    disjoint = BoundingBox(5.0, 5.0, 7.0, 7.0, cls="car")
    assert compute_iou(a, disjoint) == pytest.approx(0.0)

    touching = BoundingBox(2.0, 0.0, 4.0, 2.0, cls="car")
    assert compute_iou(a, touching) == pytest.approx(0.0)

    partial = BoundingBox(1.0, 1.0, 3.0, 3.0, cls="car")
    assert compute_iou(a, partial) == pytest.approx(1.0 / 7.0)

    outer = BoundingBox(0.0, 0.0, 4.0, 4.0, cls="car")
    inner = BoundingBox(1.0, 1.0, 3.0, 3.0, cls="car")
    assert compute_iou(outer, inner) == pytest.approx(4.0 / 16.0)

    degenerate = BoundingBox(2.0, 2.0, 1.0, 3.0, cls="car")
    assert compute_iou(a, degenerate) == pytest.approx(0.0)


def test_evaluate_detections_empty() -> None:
    assert evaluate_detections([]) == {}
    assert evaluate_detections([([], []), ([], [])]) == {}


def test_evaluate_detections_perfect_detections() -> None:
    frames = [
        (
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", track_id=1),
                BoundingBox(20.0, 20.0, 30.0, 40.0, cls="pedestrian", track_id=2),
            ],
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.95, track_id=101),
                BoundingBox(20.0, 20.0, 30.0, 40.0, cls="pedestrian", score=0.9, track_id=202),
            ],
        ),
        (
            [
                BoundingBox(2.0, 2.0, 12.0, 12.0, cls="car", track_id=1),
            ],
            [
                BoundingBox(2.0, 2.0, 12.0, 12.0, cls="car", score=0.92, track_id=101),
            ],
        ),
    ]

    metrics = evaluate_detections(frames)

    assert metrics == {
        "car": ClassMetrics(tp=2, fp=0, fn=0, precision=1.0, recall=1.0, id_switches=0),
        "pedestrian": ClassMetrics(tp=1, fp=0, fn=0, precision=1.0, recall=1.0, id_switches=0),
    }


def test_evaluate_detections_fp_fn_and_threshold() -> None:
    frames = [
        (
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car"),
                BoundingBox(50.0, 50.0, 60.0, 60.0, cls="car"),
                BoundingBox(0.0, 0.0, 5.0, 5.0, cls="cyclist"),
            ],
            [
                # Exact threshold 0.5 IoU: intersection 5x10=50, union 100+50-50=100 -> 0.5
                BoundingBox(0.0, 0.0, 5.0, 10.0, cls="car", score=0.9),
                # Low IoU with second GT -> FP + FN
                BoundingBox(58.0, 58.0, 68.0, 68.0, cls="car", score=0.8),
                # Unmatched class prediction -> FP only
                BoundingBox(100.0, 100.0, 120.0, 120.0, cls="truck", score=0.7),
            ],
        ),
    ]

    metrics = evaluate_detections(frames, iou_threshold=0.5)

    assert metrics["car"] == ClassMetrics(
        tp=1,
        fp=1,
        fn=1,
        precision=0.5,
        recall=0.5,
        id_switches=0,
    )
    assert metrics["cyclist"] == ClassMetrics(
        tp=0,
        fp=0,
        fn=1,
        precision=0.0,
        recall=0.0,
        id_switches=0,
    )
    assert metrics["truck"] == ClassMetrics(
        tp=0,
        fp=1,
        fn=0,
        precision=0.0,
        recall=0.0,
        id_switches=0,
    )


def test_evaluate_detections_greedy_matches_highest_score_first() -> None:
    # Frame 0 establishes track_id=1 -> pred track_id=10.
    # Frame 1 has two predictions for the same GT:
    # - score 0.95 with IoU=0.64 (track_id=20)
    # - score 0.50 with IoU=1.00 (track_id=10)
    # Greedy highest-score-first must pick track_id=20, causing 1 ID switch and 1 FP.
    gt_box = BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", track_id=1)
    frames = [
        (
            [gt_box],
            [BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.9, track_id=10)],
        ),
        (
            [gt_box],
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.50, track_id=10),
                BoundingBox(0.0, 0.0, 8.0, 8.0, cls="car", score=0.95, track_id=20),
            ],
        ),
    ]

    metrics = evaluate_detections(frames, iou_threshold=0.5)

    assert metrics["car"] == ClassMetrics(
        tp=2,
        fp=1,
        fn=0,
        precision=pytest.approx(2.0 / 3.0),
        recall=1.0,
        id_switches=1,
    )


def test_evaluate_detections_tracker_id_switches() -> None:
    gt_car = BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", track_id=1)
    gt_ped = BoundingBox(30.0, 30.0, 40.0, 50.0, cls="pedestrian", track_id=1)

    frames = [
        # Frame 0: initial tracks
        (
            [gt_car, gt_ped],
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.9, track_id=10),
                BoundingBox(30.0, 30.0, 40.0, 50.0, cls="pedestrian", score=0.9, track_id=99),
            ],
        ),
        # Frame 1: car keeps track 10; pedestrian loses track_id (None) -> no switch
        (
            [gt_car, gt_ped],
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.9, track_id=10),
                BoundingBox(30.0, 30.0, 40.0, 50.0, cls="pedestrian", score=0.9, track_id=None),
            ],
        ),
        # Frame 2: car switches 10 -> 20 (+1)
        (
            [gt_car],
            [BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.9, track_id=20)],
        ),
        # Frame 3: car switches 20 -> 10 (+1); pedestrian keeps 99 (no switch)
        (
            [gt_car, gt_ped],
            [
                BoundingBox(0.0, 0.0, 10.0, 10.0, cls="car", score=0.9, track_id=10),
                BoundingBox(30.0, 30.0, 40.0, 50.0, cls="pedestrian", score=0.9, track_id=99),
            ],
        ),
    ]

    metrics = evaluate_detections(frames)

    assert metrics["car"].id_switches == 2
    assert metrics["pedestrian"].id_switches == 0


@pytest.mark.parametrize("bad_threshold", [-0.1, 1.1])
def test_evaluate_detections_rejects_invalid_iou_threshold(bad_threshold: float) -> None:
    with pytest.raises(ValueError):
        evaluate_detections([], iou_threshold=bad_threshold)
