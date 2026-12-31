"""Anti-false-positive unit tests for project/target dependency refs syncing."""

from __future__ import annotations

from pathlib import Path

from romarionette.core.workspace.refs import INDEX_FILENAME, sync_refs
from romarionette.core.workspace.schema import MarionetteConfig, RefSourceConfig


def test_schema_accepts_refs_sources() -> None:
    cfg = MarionetteConfig.model_validate(
        {
            "version": 1,
            "project": "refs_demo",
            "target": {
                "profile": "humble-fortress",
                "ubuntu": "22.04",
                "ros_distro": "humble",
                "gazebo": "fortress",
            },
            "refs": {
                "sources": [
                    {
                        "name": "rclpy",
                        "repo_url": "https://github.com/ros2/rclpy.git",
                        "ref": "humble",
                        "sparse_paths": ["rclpy"],
                    }
                ]
            },
        }
    )
    assert len(cfg.refs.sources) == 1
    assert cfg.refs.sources[0].name == "rclpy"


def test_sync_refs_fetches_declared_ref_sources_and_indexes_sections(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def fake_git(cmd: list[str], *, check: bool = True) -> None:
        calls.append(list(cmd))
        # Simulate cloned header file inside the target dir (last arg of git clone)
        if cmd[:2] == ["git", "clone"]:
            dest = Path(cmd[-1])
            dest.mkdir(parents=True, exist_ok=True)
            (dest / "rclpy_api.py").write_text("# stub\n", encoding="utf-8")

    sources = [
        RefSourceConfig(
            name="rclpy",
            repo_url="https://github.com/ros2/rclpy.git",
            ref="humble",
            sparse_paths=["rclpy"],
        )
    ]
    refs_dir = sync_refs(
        tmp_path,
        "humble-fortress",
        ref_sources=sources,
        git_runner=fake_git,
        auto_ros_install=False,
    )

    assert (refs_dir / "deps" / "rclpy" / "rclpy_api.py").is_file()
    assert (refs_dir / "romarionette" / "core" / "workspace" / "refs.py").is_file()
    assert any("sparse-checkout" in c for c in calls)

    index_text = (refs_dir / INDEX_FILENAME).read_text(encoding="utf-8")
    assert "## ROS 2 / Gazebo Refs" in index_text
    assert "## Project Dependency Refs (`deps/`)" in index_text
    assert "## RoMarionette CLI & API Refs (`romarionette/`)" in index_text
    assert "deps/rclpy/rclpy_api.py" in index_text


def test_sync_refs_explicitly_reports_not_synced_when_no_ros_or_sources(tmp_path: Path) -> None:
    refs_dir = sync_refs(
        tmp_path,
        "humble-fortress",
        ref_sources=(),
        auto_ros_install=False,
    )
    index_text = (refs_dir / INDEX_FILENAME).read_text(encoding="utf-8")
    assert "NOT SYNCED" in index_text


def test_resolve_workspace_refs_context_inherits_client_contract_source(tmp_path: Path) -> None:
    from romarionette.core.workspace.refs import resolve_workspace_refs_context

    robot = tmp_path / "robot"
    client = tmp_path / "client"
    robot.mkdir()
    client.mkdir()
    (robot / "marionette.yaml").write_text(
        """version: 1
project: demo_robot
target:
  profile: jazzy-harmonic
  ubuntu: "24.04"
  ros_distro: jazzy
  gazebo: harmonic
refs:
  sources:
    - name: common_interfaces
      repo_url: "https://github.com/ros2/common_interfaces.git"
      ref: jazzy
      sparse_paths: ["geometry_msgs/msg"]
""",
        encoding="utf-8",
    )
    (client / "marionette-client.yaml").write_text(
        """version: 1
role: client
language: typescript
contract_source: "../robot/marionette.yaml"
refs:
  sources:
    - name: client_proto
      repo_url: "https://example.com/proto.git"
      ref: main
""",
        encoding="utf-8",
    )

    profile, sources = resolve_workspace_refs_context(client)
    assert profile == "jazzy-harmonic"
    assert [s.name for s in sources] == ["common_interfaces", "client_proto"]


def test_sync_refs_records_offline_failure_honestly_in_index(tmp_path: Path) -> None:
    import subprocess

    def failing_git(cmd: list[str], *, check: bool = True) -> None:
        raise subprocess.CalledProcessError(128, cmd, stderr="network unreachable")

    sources = [
        RefSourceConfig(
            name="common_interfaces",
            repo_url="https://github.com/ros2/common_interfaces.git",
            ref="humble",
        )
    ]
    refs_dir = sync_refs(
        tmp_path,
        "humble-fortress",
        ref_sources=sources,
        git_runner=failing_git,
        auto_ros_install=False,
        strict_sources=False,
    )
    index_text = (refs_dir / INDEX_FILENAME).read_text(encoding="utf-8")
    assert "common_interfaces" in index_text
    assert "FAILED" in index_text


def test_ready_workspace_refreshes_outdated_gitignore_and_agents_md(tmp_path: Path) -> None:
    from romarionette.core.workspace.workspace import (
        AGENTS_END,
        AGENTS_START,
        GITIGNORE_END,
        GITIGNORE_START,
        ready_workspace,
    )

    ws = tmp_path / "robot"
    ws.mkdir()
    (ws / "marionette.yaml").write_text(
        """version: 1
project: dirty_robot
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
""",
        encoding="utf-8",
    )
    (ws / ".gitignore").write_text(
        f"__pycache__/\n\n{GITIGNORE_START}\n.marionette/old_entry/\n{GITIGNORE_END}\n",
        encoding="utf-8",
    )
    (ws / "AGENTS.md").write_text(
        f"# Custom Header\n\n{AGENTS_START}\nold outdated skills table\n{AGENTS_END}\n",
        encoding="utf-8",
    )

    ready_workspace(ws, ci=True)
    gi_text = (ws / ".gitignore").read_text(encoding="utf-8")
    agents_text = (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert ".marionette/old_entry/" not in gi_text
    assert ".marionette/refs/" in gi_text
    assert ".marionette/client_dist/" in gi_text
    assert "# Custom Header" in agents_text
    assert "old outdated skills table" not in agents_text
    assert "marionette-refs-lookup" in agents_text


def test_sync_refs_from_git_uses_no_cone_only_for_file_paths(tmp_path: Path) -> None:
    from romarionette.core.workspace.refs import sync_refs_from_git

    calls: list[list[str]] = []

    def fake_git(cmd: list[str], *, check: bool = True) -> None:
        calls.append(list(cmd))

    sync_refs_from_git(
        tmp_path / "dirs",
        repo_url="https://example.com/repo.git",
        ref="humble",
        sparse_paths=["ros_gz_bridge", ".github"],
        runner=fake_git,
    )
    dir_sparse_cmd = calls[-1]
    assert dir_sparse_cmd[-4:] == ["sparse-checkout", "set", "ros_gz_bridge", ".github"]
    assert "--no-cone" not in dir_sparse_cmd

    sync_refs_from_git(
        tmp_path / "files",
        repo_url="https://example.com/repo.git",
        ref="humble",
        sparse_paths=["ros_gz_bridge/README.md", "ros_gz_sim/launch"],
        runner=fake_git,
    )
    file_sparse_cmd = calls[-1]
    assert file_sparse_cmd[-5:] == [
        "sparse-checkout",
        "set",
        "--no-cone",
        "ros_gz_bridge/README.md",
        "ros_gz_sim/launch",
    ]
