"""Unit tests for ImageChaosMutator and DetectionChaosMutator."""

from __future__ import annotations

import time
from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.sim.chaos import (
    ChaosEngine,
    DetectionChaosConfig,
    DetectionChaosMutator,
    ImageChaosConfig,
    ImageChaosMutator,
    SimWindow,
)
from romarionette.core.testing.perception_eval import BoundingBox


def _solid_frame(width: int, height: int, channels: int, value: int = 100) -> bytes:
    return bytes([value]) * (width * height * channels)


def test_image_cutout_and_bars_modify_expected_region() -> None:
    """Cutouts and bars overwrite rectangular/bar regions deterministically."""
    w, h, ch = 40, 30, 3
    src = _solid_frame(w, h, ch, 120)

    # Gray cutout should produce exact 128-valued pixels in the occluded region.
    engine_cut = ChaosEngine(seed=10)
    cut_mut = ImageChaosMutator(
        ImageChaosConfig(
            occluder_count=1,
            occluder_area_frac=0.25,
            occluder_fill="gray",
        ),
        engine=engine_cut,
        force_pure_python=True,
    )
    out_cut = cut_mut.mutate(w, h, "rgb8", src, sim_time_s=1.0)
    assert len(out_cut) == len(src)
    assert out_cut != src
    assert 128 in out_cut
    assert 120 in out_cut
    assert engine_cut.stats.counts["perception_image_mutated"] == 1
    assert engine_cut.stats.backend_info["image_chaos"] == "pure_python"

    # Noise cutout should be deterministic for identical seeds.
    noise_cfg = ImageChaosConfig(
        occluder_count=2,
        occluder_area_frac=0.1,
        occluder_fill="noise",
        seed=55,
    )
    out_noise_a = ImageChaosMutator(noise_cfg, force_pure_python=True).mutate(w, h, "rgb8", src)
    out_noise_b = ImageChaosMutator(noise_cfg, force_pure_python=True).mutate(w, h, "rgb8", src)
    assert out_noise_a == out_noise_b
    assert out_noise_a != src

    # Vertical and horizontal bars with black fill should place zeroed pixels along full spans.
    bar_mut = ImageChaosMutator(
        ImageChaosConfig(
            bar_count=2,
            bar_width_frac=0.1,
            bar_orientation="both",
            occluder_fill="black",
        ),
        force_pure_python=True,
    )
    out_bars = bar_mut.mutate(w, h, "rgb8", src)
    assert out_bars != src
    zero_count = out_bars.count(0)
    # 1 vertical bar (width >= 4, height 30) + 1 horizontal bar (height >= 3, width 40)
    assert zero_count >= (4 * h + 3 * w - 4 * 3) * ch


def test_image_brightness_lut_and_freeze() -> None:
    """Brightness/contrast LUT scales intensities and freeze_windows repeats last frame."""
    w, h, ch = 16, 16, 3
    frame_a = _solid_frame(w, h, ch, 50)
    frame_b = _solid_frame(w, h, ch, 200)

    engine = ChaosEngine(seed=7, epoch_s=10.0)
    cfg = ImageChaosConfig(
        brightness_scale=2.0,
        contrast_scale=1.0,
        freeze_windows=(SimWindow(2.0, 4.0, relative=True),),
    )
    mut = ImageChaosMutator(cfg, engine=engine, force_pure_python=True)
    assert mut.backend_name == "pure_python"

    # Relative window [2, 4] at epoch 10 -> active on [12, 14].
    out_before = mut.mutate(w, h, "rgb8", frame_a, sim_time_s=11.0)
    assert out_before == _solid_frame(w, h, ch, 100)

    # Inside freeze window: returns previous emitted frame (100), ignoring frame_b (200).
    out_frozen = mut.mutate(w, h, "rgb8", frame_b, sim_time_s=12.5)
    assert out_frozen == out_before
    assert engine.stats.counts["perception_image_frozen"] == 1

    # After freeze window: processes frame_b -> 200 * 2.0 clamped to 255.
    out_after = mut.mutate(w, h, "rgb8", frame_b, sim_time_s=15.0)
    assert out_after == _solid_frame(w, h, ch, 255)

    # Active windows: outside active window, frame passes through unchanged.
    act_mut = ImageChaosMutator(
        ImageChaosConfig(
            brightness_scale=0.5,
            active_windows=(SimWindow(5.0, 6.0, relative=False),),
        ),
        force_pure_python=True,
    )
    assert act_mut.mutate(w, h, "rgb8", frame_a, sim_time_s=1.0) == frame_a
    assert act_mut.mutate(w, h, "rgb8", frame_a, sim_time_s=5.5) == _solid_frame(w, h, ch, 25)


def test_image_mutator_all_encodings_and_speed() -> None:
    """All 5 encodings work and 640x480 rgb8 pure-Python mutation completes in < 0.05s."""
    encoding_channels = {
        "rgb8": 3,
        "bgr8": 3,
        "mono8": 1,
        "rgba8": 4,
        "bgra8": 4,
    }
    small_cfg = ImageChaosConfig(
        occluder_count=1,
        occluder_area_frac=0.1,
        bar_count=1,
        bar_width_frac=0.05,
        brightness_scale=0.8,
        contrast_scale=1.1,
        salt_pepper_rate=0.02,
        gaussian_noise_std=5.0,
        blur_radius=1,
    )
    for enc, ch in encoding_channels.items():
        mut = ImageChaosMutator(small_cfg, force_pure_python=True)
        src = _solid_frame(32, 24, ch, 128)
        out = mut.mutate(32, 24, enc, bytearray(src), sim_time_s=0.5)
        assert isinstance(out, bytes)
        assert len(out) == 32 * 24 * ch
        assert out != src

    # Speed benchmark: 640x480 rgb8 with cutout + bar + brightness + 1% salt-and-pepper < 0.05s
    perf_cfg = ImageChaosConfig(
        occluder_count=1,
        occluder_area_frac=0.15,
        bar_count=1,
        bar_width_frac=0.05,
        brightness_scale=0.75,
        salt_pepper_rate=0.01,
    )
    perf_mut = ImageChaosMutator(perf_cfg, force_pure_python=True)
    hd_frame = _solid_frame(640, 480, 3, 128)

    t0 = time.perf_counter()
    hd_out = perf_mut.mutate(640, 480, "rgb8", hd_frame, sim_time_s=1.0)
    elapsed = time.perf_counter() - t0

    assert len(hd_out) == 640 * 480 * 3
    assert hd_out != hd_frame
    assert elapsed < 0.05, f"640x480 pure-Python mutation took {elapsed:.4f}s (limit 0.05s)"


def test_image_validation_errors() -> None:
    """Invalid ImageChaosConfig values, unsupported encodings, and bad lengths raise ValueError."""
    with pytest.raises(FrozenInstanceError):
        ImageChaosConfig().seed = 99  # type: ignore[misc]

    for bad_kwargs in [
        {"occluder_count": -1},
        {"occluder_area_frac": -0.1},
        {"occluder_area_frac": 1.1},
        {"occluder_fill": "red"},
        {"bar_count": -1},
        {"bar_width_frac": -0.05},
        {"bar_width_frac": 1.5},
        {"bar_orientation": "diagonal"},
        {"brightness_scale": -0.1},
        {"brightness_scale": float("nan")},
        {"contrast_scale": -1.0},
        {"contrast_scale": float("inf")},
        {"salt_pepper_rate": -0.01},
        {"salt_pepper_rate": 1.01},
        {"gaussian_noise_std": -0.5},
        {"gaussian_noise_std": float("nan")},
        {"blur_radius": -1},
    ]:
        with pytest.raises(ValueError):
            ImageChaosConfig(**bad_kwargs)  # type: ignore[arg-type]

    mut = ImageChaosMutator(ImageChaosConfig(), force_pure_python=True)
    with pytest.raises(ValueError):
        mut.mutate(10, 10, "yuv422", b"\x00" * 200)
    with pytest.raises(ValueError):
        mut.mutate(10, 10, "rgb8", b"\x00" * 100)
    with pytest.raises(ValueError):
        mut.mutate(0, 10, "mono8", b"")


def test_detection_occlusion_split_fn_fp_and_id_reset() -> None:
    """DetectionChaosMutator supports split, jitter, FN, FP, class flip, and monotonic ID reset."""
    box = BoundingBox(x1=100.0, y1=100.0, x2=200.0, y2=200.0, cls="cube", score=0.95, track_id=5)

    # 1. Occlusion split produces 2 non-overlapping boxes with exact gap_frac * width separation.
    split_mut = DetectionChaosMutator(
        DetectionChaosConfig(occlusion_split_rate=1.0, occlusion_gap_frac=0.2)
    )
    split_out = split_mut.mutate([box], sim_time_s=1.0)
    assert len(split_out) == 2
    left, right = split_out
    assert left.x1 == pytest.approx(100.0)
    assert right.x2 == pytest.approx(200.0)
    assert left.x2 < right.x1
    assert (right.x1 - left.x2) == pytest.approx(20.0)
    assert left.y1 == right.y1 == 100.0
    assert left.y2 == right.y2 == 200.0

    # 2. False negative drops all boxes when rate=1.0.
    fn_engine = ChaosEngine(seed=1)
    fn_mut = DetectionChaosMutator(
        DetectionChaosConfig(false_negative_rate=1.0),
        engine=fn_engine,
    )
    assert fn_mut.mutate([box], sim_time_s=1.0) == []
    assert fn_engine.stats.counts["perception_det_fn"] == 1

    # 3. False positive injects spurious box inside image_size.
    fp_mut = DetectionChaosMutator(
        DetectionChaosConfig(
            false_positive_rate=1.0,
            fp_classes=("beacon", "cone"),
            image_size=(320, 240),
        )
    )
    fp_out = fp_mut.mutate([], sim_time_s=1.0)
    assert len(fp_out) == 1
    fp_box = fp_out[0]
    assert fp_box.cls in ("beacon", "cone")
    assert 0.0 <= fp_box.x1 < fp_box.x2 <= 320.0
    assert 0.0 <= fp_box.y1 < fp_box.y2 <= 240.0

    # 4. Bbox jitter stays clamped inside image bounds and keeps x2 > x1, y2 > y1.
    edge_box = BoundingBox(x1=0.0, y1=0.0, x2=5.0, y2=5.0, cls="cube", track_id=1)
    jitter_mut = DetectionChaosMutator(
        DetectionChaosConfig(bbox_jitter_px=25.0, image_size=(100, 100))
    )
    for idx in range(20):
        jittered = jitter_mut.mutate([edge_box], sim_time_s=idx * 0.1)
        assert len(jittered) == 1
        jb = jittered[0]
        assert 0.0 <= jb.x1 < jb.x2 <= 100.0
        assert 0.0 <= jb.y1 < jb.y2 <= 100.0

    # 5. Class flip picks another class from fp_classes; id_reset assigns monotonic new IDs.
    flip_id_mut = DetectionChaosMutator(
        DetectionChaosConfig(
            class_flip_rate=1.0,
            fp_classes=("cube", "beacon"),
            id_reset_rate=1.0,
        )
    )
    res_1 = flip_id_mut.mutate([box], sim_time_s=1.0)[0]
    res_2 = flip_id_mut.mutate([box], sim_time_s=2.0)[0]
    assert res_1.cls == "beacon"
    assert res_1.track_id is not None and res_1.track_id > 5
    assert res_2.track_id is not None and res_2.track_id > res_1.track_id


def test_detection_dropout_window_and_determinism() -> None:
    """Dropout windows clear detections and repeated runs with same seed are deterministic."""
    boxes = [
        BoundingBox(x1=50.0, y1=60.0, x2=120.0, y2=150.0, cls="cube", score=0.9, track_id=1),
        BoundingBox(x1=200.0, y1=80.0, x2=260.0, y2=180.0, cls="cone", score=0.8, track_id=2),
    ]
    cfg = DetectionChaosConfig(
        bbox_jitter_px=4.0,
        occlusion_split_rate=0.3,
        false_negative_rate=0.1,
        false_positive_rate=0.4,
        fp_classes=("cube", "cone", "beacon"),
        class_flip_rate=0.2,
        id_reset_rate=0.3,
        dropout_windows=(SimWindow(2.0, 3.0, relative=True),),
        seed=77,
    )

    eng_a = ChaosEngine(seed=77, epoch_s=5.0)
    eng_b = ChaosEngine(seed=77, epoch_s=5.0)
    mut_a = DetectionChaosMutator(cfg, engine=eng_a)
    mut_b = DetectionChaosMutator(cfg, engine=eng_b)

    times = [5.5, 7.0, 7.5, 8.0, 9.0]
    out_a = [mut_a.mutate(boxes, sim_time_s=t) for t in times]
    out_b = [mut_b.mutate(boxes, sim_time_s=t) for t in times]

    assert out_a == out_b
    # Relative window [2, 3] at epoch 5 -> [7.0, 8.0] dropped
    assert out_a[1] == []
    assert out_a[2] == []
    assert out_a[3] == []
    assert eng_a.stats.counts["perception_det_dropped"] == 3
    assert eng_a.events == eng_b.events

    with pytest.raises(ValueError):
        DetectionChaosConfig(bbox_jitter_px=-1.0)
    with pytest.raises(ValueError):
        DetectionChaosConfig(occlusion_gap_frac=1.0)
    with pytest.raises(ValueError):
        DetectionChaosConfig(image_size=(0, 480))
