"""Unit tests for SDF map parsing, evidence_sheet.svg, and optional media/video rendering."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from romarionette.core.artifacts.evidence import (
    EvidenceFrame,
    FailureCallout,
    HudSnapshot,
    MapShape,
    build_ffmpeg_concat_manifest,
    compute_frame_durations,
    load_sdf_map_geometry,
    render_bundle_media,
    render_evidence_sheet_svg,
    sample_evidence_frames,
    stitch_comparison_video,
)
from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper


def _sample_frame(
    idx: int,
    sim_t: float,
    step_idx: int = 1,
    step_total: int = 2,
    *,
    keyframe: bool = False,
    callout: FailureCallout | None = None,
    x: float = 0.0,
) -> EvidenceFrame:
    return EvidenceFrame(
        frame_idx=idx,
        sim_time_s=sim_t,
        hud=HudSnapshot(
            sim_time_s=sim_t,
            step_idx=step_idx,
            step_total=step_total,
            step_title=f"step {step_idx}",
            rtf=0.95,
            topic_hz={"/odom": 20.0},
            expectations_passed=idx,
            expectations_failed=1 if callout else 0,
            ros_errors=0,
        ),
        poses={"rover_beta": Pose(x, 0.0, 0.15, 0.0)},
        pose_history={"rover_beta": [{"x": 0.0, "y": 0.0}, {"x": x, "y": 0.0}]},
        keyframe=keyframe,
        caption=f"caption {idx}",
        callout=callout,
    )


def test_load_sdf_map_geometry_parses_static_and_robot_footprints() -> None:
    sdf_path = Path(
        "examples/warehouse_fleet_sample/src/sim/warehouse_sim/worlds/warehouse_arena.sdf"
    )
    shapes = load_sdf_map_geometry(sdf_path)
    names = {s.name for s in shapes}
    assert "floor" in names
    assert "beacon_stand" in names
    assert "rover_alpha" in names
    assert "rover_beta" in names

    floor = next(s for s in shapes if s.name == "floor")
    assert floor.is_floor is True
    assert floor.width == 10.0

    rover = next(s for s in shapes if s.name == "rover_alpha")
    assert rover.is_static is False
    assert rover.width == 0.4
    assert rover.depth == 0.3

    assert load_sdf_map_geometry(Path("nonexistent/missing.sdf")) == []


def test_sample_evidence_frames_preserves_first_last_transitions_and_failures() -> None:
    frames = [
        _sample_frame(i, float(i) * 0.1, step_idx=1 if i < 20 else 2, x=i * 0.02) for i in range(40)
    ]
    frames[12] = _sample_frame(
        12,
        1.2,
        step_idx=1,
        callout=FailureCallout(label="drift", expected="<=0.01m", actual="0.08m"),
    )
    sampled = sample_evidence_frames(frames, max_tiles=16)
    assert len(sampled) == 16
    indices = {f.frame_idx for f in sampled}
    assert 0 in indices
    assert 39 in indices
    assert 12 in indices
    assert 20 in indices


def test_render_evidence_sheet_svg_is_valid_xml_with_failure_callout() -> None:
    callout = FailureCallout(
        label="pose <bad> & off",
        expected="(1.00, 0.00) ±0.03m",
        actual="(0.91, 0.02)",
        delta="0.092m",
        entity="rover_beta",
        target_pose={"x": 1.0, "y": 0.0, "yaw": 0.0},
        actual_pose={"x": 0.91, "y": 0.02, "yaw": 0.0},
        tol_m=0.03,
    )
    frames = [
        _sample_frame(0, 0.5, 1, 2, keyframe=True, x=0.0),
        _sample_frame(1, 2.0, 2, 2, keyframe=True, callout=callout, x=0.91),
    ]
    shapes = [
        MapShape(
            name="floor", kind="box", x=0.0, y=0.0, yaw=0.0, width=6.0, depth=6.0, is_floor=True
        ),
        MapShape(
            name="pillar", kind="cylinder", x=2.0, y=0.0, yaw=0.0, radius=0.15, is_static=True
        ),
        MapShape(
            name="rover_beta",
            kind="box",
            x=0.0,
            y=0.0,
            yaw=0.0,
            width=0.4,
            depth=0.3,
            is_static=False,
        ),
    ]
    svg = render_evidence_sheet_svg(frames, suite="tier2", git_commit="abc1234", map_shapes=shapes)
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "#ef4444" in svg
    assert "FAIL" in svg
    assert "EXPECTED" in svg
    assert "ACTUAL" in svg
    assert "&lt;bad&gt;" in svg
    assert "Step 2/2" in svg


def test_ffmpeg_durations_and_concat_manifest_with_3beat_failure() -> None:
    callout = FailureCallout(
        label="pose miss",
        expected="(1.0, 0.0)",
        actual="(0.8, 0.0)",
        target_pose={"x": 1.0, "y": 0.0, "yaw": 0.0},
        actual_pose={"x": 0.8, "y": 0.0, "yaw": 0.0},
        tol_m=0.03,
    )
    frames = [
        EvidenceFrame(
            frame_idx=0,
            sim_time_s=0.0,
            hud=HudSnapshot(0.0, 1, 2, "step 1"),
            keyframe=True,
            step_event="step_start",
        ),
        EvidenceFrame(
            frame_idx=1,
            sim_time_s=0.1,
            hud=HudSnapshot(0.1, 1, 2, "step 1"),
            keyframe=False,
            step_event="motion",
        ),
        EvidenceFrame(
            frame_idx=2,
            sim_time_s=0.2,
            hud=HudSnapshot(0.2, 1, 2, "step 1"),
            keyframe=True,
            step_event="step_end",
        ),
        EvidenceFrame(
            frame_idx=3,
            sim_time_s=0.4,
            hud=HudSnapshot(0.4, 2, 2, "step 2"),
            keyframe=True,
            callout=callout,
            step_event="fail",
        ),
    ]
    durs = compute_frame_durations(frames, final_hold_s=2.0)
    assert durs[0] >= 0.5  # step_start hold
    assert 0.05 <= durs[1] <= 0.25  # smooth motion frame
    assert durs[2] >= 1.5  # step_end hold
    assert durs[3] >= 3.0  # failure hold

    manifest = build_ffmpeg_concat_manifest(
        [r"sub\frame_00001.png", r"sub\frame_00002.png"],
        [1.5, 4.0],
    )
    assert "sub/frame_00001.png" in manifest
    assert "duration 1.500" in manifest
    assert manifest.strip().endswith("file 'sub/frame_00002.png'")


def test_render_bundle_media_skips_honestly_when_tools_missing(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw_frames"
    raw_dir.mkdir()
    frame = _sample_frame(0, 1.0, 1, 1, keyframe=True, x=0.5)
    (raw_dir / "frames_meta.json").write_text(
        json.dumps({"frames": [frame.to_dict()], "map_shapes": []}),
        encoding="utf-8",
    )

    with (
        patch("romarionette.core.artifacts.evidence.video._has_pillow", return_value=False),
        patch("romarionette.core.artifacts.evidence.video.shutil.which", return_value=None),
    ):
        status = render_bundle_media(tmp_path, formats=("png", "mp4"))

    assert status["status"] == "skipped"
    assert "pillow" in status["reason"].lower() or "ffmpeg" in status["reason"].lower()
    status_file = tmp_path / "media_status.json"
    assert status_file.is_file()
    persisted = json.loads(status_file.read_text(encoding="utf-8"))
    assert persisted["status"] == "skipped"


def test_stitch_comparison_video_skips_when_ffmpeg_missing(tmp_path: Path) -> None:
    cand = tmp_path / "cand.mp4"
    base = tmp_path / "base.mp4"
    cand.write_bytes(b"fake")
    base.write_bytes(b"fake")
    out = tmp_path / "comparison.mp4"

    with patch("romarionette.core.artifacts.evidence.video.shutil.which", return_value=None):
        status = stitch_comparison_video(
            cand,
            base,
            slate_title="BASELINE",
            out_mp4=out,
        )
    assert status["status"] == "skipped"
    assert "ffmpeg" in status["reason"].lower()


def test_helper_records_evidence_frames_on_step_and_failure() -> None:
    backend = FakeSimBackend(sim_t=4.0, dt=0.1, poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)})
    helper = MarionetteSimHelper(backend)
    helper.set_total_steps(1)

    with helper.step("drive"):
        helper.wait_sim(0.2)
        backend.poses["rover"] = Pose(1.0, 0.0, 0.0, 0.0)
        helper.expect.pose("rover", Pose(1.0, 0.0, 0.0, 0.0), xy_tol=0.05)

    assert len(helper.evidence_recorder.frames) >= 1
    assert helper.evidence_recorder.frames[-1].keyframe is True


def test_perception_boxes_evidence_svg_and_run_sequence() -> None:
    from romarionette.core.artifacts.evidence import EvidenceRecorder
    from romarionette.core.testing.expectations import ExpectationFacade, ExpectationLedger
    from romarionette.core.testing.perception_eval import BoundingBox

    rec = EvidenceRecorder()
    facade = ExpectationFacade(helper=None, ledger=ExpectationLedger(), evidence_recorder=rec)
    frames = [
        (
            [BoundingBox(10, 10, 80, 80, cls="beacon", track_id=1)],
            [BoundingBox(12, 12, 82, 82, cls="beacon", score=0.95, track_id=1)],
        )
    ]
    metrics = facade.perception_detections(
        frames, min_precision=0.9, min_recall=0.9, max_id_switches=0, image_size=(160, 120)
    )
    assert metrics["beacon"].precision == 1.0
    assert len(rec.frames) == 1
    assert rec.frames[0].perception_boxes is not None

    svg = render_evidence_sheet_svg(rec.frames, suite="tier1", git_commit="abc1234")
    ET.fromstring(svg)
    assert "GT:beacon#1" in svg
    assert "beacon 0.95" in svg

    backend = FakeSimBackend(sim_t=1.0, dt=0.1, poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)})
    helper = MarionetteSimHelper(backend)
    seq = (
        helper.sequence()
        .stage("s1")
        .step("a", lambda: helper.wait_sim(0.1))
        .stage("s2")
        .step("b", lambda: helper.wait_sim(0.2))
    )
    timings = helper.run_sequence(seq)
    assert timings["s1"] == 0.1 or abs(timings["s1"] - 0.1) < 1e-6
    assert len(helper.expectation_ledger.steps) == 2
    assert len(helper.evidence_recorder.frames) >= 4
    events = {f.step_event for f in helper.evidence_recorder.frames}
    assert "step_start" in events
    assert "step_end" in events


def test_continuous_motion_sampling_and_rich_perception_svg() -> None:
    from romarionette.core.artifacts.evidence import EvidenceRecorder
    from romarionette.core.artifacts.evidence.models import _compute_world_bounds
    from romarionette.core.testing.expectations import ExpectationFacade, ExpectationLedger
    from romarionette.core.testing.perception_eval import BoundingBox

    # Continuous 10 Hz motion capture during wait_sim
    backend = FakeSimBackend(sim_t=1.0, dt=0.05, poses={"rover": Pose(0.0, 0.0, 0.0, 0.0)})
    helper = MarionetteSimHelper(backend, evidence_sample_dt_s=0.1)
    with helper.step("drive"):
        helper.wait_sim(0.5)
    motion_frames = [f for f in helper.evidence_recorder.frames if f.step_event == "motion"]
    assert len(motion_frames) >= 4

    # Smart auto-zoom focuses around active robots, not full 10x10 floor
    floor = MapShape(
        name="floor", kind="box", width=10.0, depth=10.0, is_floor=True, is_static=True
    )
    bounds = _compute_world_bounds(helper.evidence_recorder.frames, [floor])
    assert (bounds[1] - bounds[0]) < 6.0

    # Rich perception SVG includes IoU, TP, raw fragment legend, and inspector
    rec = EvidenceRecorder()
    facade = ExpectationFacade(helper=None, ledger=ExpectationLedger(), evidence_recorder=rec)
    facade.perception_detections(
        [
            (
                [BoundingBox(10, 10, 80, 80, cls="beacon", track_id=1)],
                [BoundingBox(10, 10, 80, 80, cls="beacon", score=0.95, track_id=1)],
            )
        ],
        raw_boxes_per_frame=[[(10, 10, 40, 80), (50, 10, 80, 80)]],
        image_size=(160, 120),
    )
    svg = render_evidence_sheet_svg(rec.frames, suite="tier1", git_commit="abc")
    ET.fromstring(svg)
    assert "IoU=1.00" in svg
    assert "TP" in svg
    assert "INSPECTOR" in svg
    assert "Raw frag" in svg


def test_step_ribbon_overlay_preserves_center_arena_when_pillow_present() -> None:
    import pytest

    PIL = pytest.importorskip("PIL")
    from PIL import Image

    from romarionette.core.artifacts.evidence import _draw_step_ribbon_overlay

    _ = PIL
    base = Image.new("RGBA", (960, 600), (11, 17, 32, 255))
    # Paint a bright marker at the center of the arena
    base.putpixel((480, 300), (56, 189, 248, 255))
    out = _draw_step_ribbon_overlay(
        base,
        step_idx=2,
        step_total=3,
        step_title="verify odom",
        prev_status="PASS",
        y_offset=8,
        alpha=0.95,
    )
    assert out.getpixel((480, 300)) == (56, 189, 248, 255)


def test_evidence_frame_omits_empty_pose_history_and_helper_skips_duplication() -> None:
    from romarionette.core.sim.bridge import Pose
    from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper

    backend = FakeSimBackend()
    backend.poses["rover"] = Pose(0.0, 0.0, 0.0, 0.0)
    backend.pose_history = lambda: {"rover": [{"sim_time": 0.0, "x": 0.0, "y": 0.0}]}  # type: ignore[method-assign]
    helper = MarionetteSimHelper(backend)
    with helper.step("drive"):
        for step in range(1, 5):
            backend.poses["rover"] = Pose(step * 0.1, 0.0, 0.0, 0.0)
            helper.wait_sim(0.1)

    assert len(helper.evidence_recorder.frames) >= 3
    for frame in helper.evidence_recorder.frames:
        assert frame.pose_history == {}
        assert "pose_history" not in frame.to_dict()

    # Forensics still captures backend pose_history once at teardown
    forensics = helper.capture_forensics(["rover"])
    assert "pose_history" in forensics


def test_build_frame_trails_derives_segments_and_splits_on_teleport() -> None:
    from romarionette.core.artifacts.evidence import build_frame_trails
    from romarionette.core.sim.bridge import Pose

    frames = [
        EvidenceFrame(
            frame_idx=0,
            sim_time_s=0.0,
            hud=HudSnapshot(sim_time_s=0.0),
            poses={"r": Pose(0.0, 0.0, 0.0, 0.0)},
        ),
        EvidenceFrame(
            frame_idx=1,
            sim_time_s=0.1,
            hud=HudSnapshot(sim_time_s=0.1),
            poses={"r": Pose(0.1, 0.0, 0.0, 0.0)},
        ),
        EvidenceFrame(
            frame_idx=2,
            sim_time_s=0.2,
            hud=HudSnapshot(sim_time_s=0.2),
            poses={"r": Pose(0.2, 0.0, 0.0, 0.0)},
        ),
        # Teleport jump > 0.5m starts a new segment
        EvidenceFrame(
            frame_idx=3,
            sim_time_s=0.3,
            hud=HudSnapshot(sim_time_s=0.3),
            poses={"r": Pose(2.0, 0.0, 0.0, 0.0)},
        ),
        EvidenceFrame(
            frame_idx=4,
            sim_time_s=0.4,
            hud=HudSnapshot(sim_time_s=0.4),
            poses={"r": Pose(2.1, 0.0, 0.0, 0.0)},
        ),
    ]
    trails = build_frame_trails(frames, max_points=60, teleport_jump_m=0.5)
    assert len(trails) == 5
    # Frame 2 has 1 continuous segment of 3 points
    assert trails[2]["r"] == [[(0.0, 0.0), (0.1, 0.0), (0.2, 0.0)]]
    # Frame 4 has 2 segments split across the teleport jump
    assert trails[4]["r"] == [[(0.0, 0.0), (0.1, 0.0), (0.2, 0.0)], [(2.0, 0.0), (2.1, 0.0)]]

    # SVG draws trajectory polyline from sequential poses even with empty pose_history
    svg = render_evidence_sheet_svg(frames, suite="trail", git_commit="abc")
    ET.fromstring(svg)
    assert "<polyline" in svg


def test_build_frame_trails_clears_history_across_tests_and_avoids_frame_idx_collision() -> None:
    from romarionette.core.artifacts.evidence import build_frame_trails
    from romarionette.core.sim.bridge import Pose

    frames = [
        # Test 1: frame_idx 0..2
        EvidenceFrame(frame_idx=0, sim_time_s=0.0, hud=HudSnapshot(sim_time_s=0.0), poses={}),
        EvidenceFrame(
            frame_idx=1,
            sim_time_s=0.1,
            hud=HudSnapshot(sim_time_s=0.1),
            poses={"r": Pose(0.0, 0.0, 0.0, 0.0)},
        ),
        EvidenceFrame(
            frame_idx=2,
            sim_time_s=0.2,
            hud=HudSnapshot(sim_time_s=0.2),
            poses={"r": Pose(0.2, 0.0, 0.0, 0.0)},
        ),
        # Test 2 resets frame_idx back to 0..1
        EvidenceFrame(frame_idx=0, sim_time_s=1.0, hud=HudSnapshot(sim_time_s=1.0), poses={}),
        EvidenceFrame(
            frame_idx=1,
            sim_time_s=1.1,
            hud=HudSnapshot(sim_time_s=1.1),
            poses={"r": Pose(1.0, 0.0, 0.0, 0.0)},
        ),
        EvidenceFrame(
            frame_idx=2,
            sim_time_s=1.2,
            hud=HudSnapshot(sim_time_s=1.2),
            poses={"r": Pose(1.2, 0.0, 0.0, 0.0)},
        ),
    ]
    trails = build_frame_trails(frames)
    # Test 1 frame 0 and Test 2 frame 0 must both have empty trails
    assert trails[0] == {}
    assert trails[3] == {}
    # Test 2 frame 2 must contain only Test 2's own poses
    assert trails[5]["r"] == [[(1.0, 0.0), (1.2, 0.0)]]

    # First tile (t=0.00s) in SVG must not contain a leaked <polyline>
    svg = render_evidence_sheet_svg(frames, suite="multi", git_commit="abc")
    root = ET.fromstring(svg)
    tiles = [el for el in root if el.tag.endswith("g")]
    assert len(tiles) >= 1
    first_tile_xml = ET.tostring(tiles[0], encoding="unicode")
    assert "<polyline" not in first_tile_xml
