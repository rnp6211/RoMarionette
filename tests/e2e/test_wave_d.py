"""Tests for Wave D additions: refs extraction, bag play cmd, 3D->2D SVG snapshots, sparkline."""

from pathlib import Path

from romarionette.core.artifacts.recorder import build_bag_play_command
from romarionette.core.testing.perception_eval import (
    BoundingBox,
    CameraIntrinsics,
    project_3d_box_to_2d,
    render_annotated_snapshot_svg,
)
from romarionette.core.workspace.refs import (
    sync_refs_from_git,
    sync_refs_from_ros_install,
)
from romarionette.tui.tabs.profiler import render_sparkline


def test_sync_refs_from_git_invokes_sparse_clone(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], *, check: bool = False) -> None:
        assert check is True
        calls.append(cmd)

    sync_refs_from_git(
        tmp_path / "refs",
        repo_url="https://example.com/repo.git",
        ref="humble",
        sparse_paths=["include", "msg"],
        runner=fake_run,
    )
    assert len(calls) == 2
    assert "--sparse" in calls[0]
    assert "sparse-checkout" in calls[1]


def test_sync_refs_from_ros_install_copies_include_and_msg(tmp_path: Path) -> None:
    ros_root = tmp_path / "opt_ros_humble"
    (ros_root / "include" / "rclcpp").mkdir(parents=True)
    (ros_root / "include" / "rclcpp" / "rclcpp.hpp").write_text("// hdr", encoding="utf-8")
    (ros_root / "share" / "std_msgs" / "msg").mkdir(parents=True)
    (ros_root / "share" / "std_msgs" / "msg" / "String.msg").write_text(
        "string data", encoding="utf-8"
    )

    refs_dir = tmp_path / "refs"
    sync_refs_from_ros_install(refs_dir, ros_distro="humble", local_ros_root=ros_root)
    assert (refs_dir / "include" / "rclcpp" / "rclcpp.hpp").is_file()
    assert (refs_dir / "share" / "std_msgs" / "msg" / "String.msg").is_file()


def test_build_bag_play_command() -> None:
    cmd = build_bag_play_command(Path("clip.mcap"), rate=0.5, clock=True)
    assert cmd == ["ros2", "bag", "play", "clip.mcap", "--rate", "0.5", "--clock"]


def test_project_3d_box_and_render_svg() -> None:
    intr = CameraIntrinsics(fx=500.0, fy=500.0, cx=320.0, cy=240.0, width=640, height=480)
    box = project_3d_box_to_2d((0.0, 0.0, 2.0), (0.4, 0.4, 0.4), intr, cls="crate")
    assert box is not None
    assert box.x1 < box.x2
    assert project_3d_box_to_2d((0.0, 0.0, -1.0), (0.4, 0.4, 0.4), intr) is None

    svg = render_annotated_snapshot_svg(
        640,
        480,
        [box],
        [BoundingBox(10.0, 10.0, 50.0, 50.0, cls="crate")],
        sim_time=3.25,
        title="miss",
    )
    assert svg.startswith("<svg")
    assert "#22c55e" in svg
    assert "#ef4444" in svg
    assert "sim_time=3.250s" in svg


def test_render_sparkline() -> None:
    assert render_sparkline([]) == ""
    assert len(render_sparkline([1.0, 2.0, 3.0, 4.0])) == 4
