"""Tests for target profiles and `.marionette/refs/` synchronization."""

import stat
from pathlib import Path

import pytest

from romarionette.core.workspace.refs import (
    TARGET_PROFILES,
    TargetProfileSpec,
    build_index_markdown,
    get_target_profile,
    sync_refs,
)


@pytest.mark.parametrize(
    ("profile_name", "ubuntu", "ros_distro", "gazebo", "eol"),
    [
        ("humble-fortress", "22.04", "humble", "fortress", "May 2027"),
        ("jazzy-harmonic", "24.04", "jazzy", "harmonic", "May 2029"),
        ("lyrical-jetty", "26.04", "lyrical", "jetty", "May 2031"),
    ],
)
def test_canonical_target_profiles(
    profile_name: str,
    ubuntu: str,
    ros_distro: str,
    gazebo: str,
    eol: str,
) -> None:
    assert set(TARGET_PROFILES) == {"humble-fortress", "jazzy-harmonic", "lyrical-jetty"}
    spec = get_target_profile(profile_name)
    assert isinstance(spec, TargetProfileSpec)
    assert spec == TARGET_PROFILES[profile_name]
    assert spec.profile == profile_name
    assert spec.ubuntu == ubuntu
    assert spec.ros_distro == ros_distro
    assert spec.gazebo == gazebo
    assert spec.eol == eol


@pytest.mark.parametrize("bad_profile", ["", "galactic-ignition", "humble", "unknown"])
def test_unknown_target_profile_raises_value_error(tmp_path: Path, bad_profile: str) -> None:
    with pytest.raises(ValueError, match="Unknown target profile"):
        get_target_profile(bad_profile)

    with pytest.raises(ValueError, match="Unknown target profile"):
        sync_refs(tmp_path, bad_profile)

    with pytest.raises(ValueError, match="Unknown target profile"):
        sync_refs(tmp_path, bad_profile, dry_run=True)


def test_build_index_markdown_is_deterministic_and_excludes_index(tmp_path: Path) -> None:
    refs_dir = tmp_path / ".marionette" / "refs"
    (refs_dir / "z_dir").mkdir(parents=True)
    (refs_dir / "a_dir").mkdir(parents=True)
    (refs_dir / "INDEX.md").write_text("stale index", encoding="utf-8")
    (refs_dir / "z_dir" / "zeta.md").write_text("z", encoding="utf-8")
    (refs_dir / "a_dir" / "alpha.md").write_text("a", encoding="utf-8")
    (refs_dir / "root.txt").write_text("r", encoding="utf-8")

    spec = get_target_profile("jazzy-harmonic")
    md_first = build_index_markdown(refs_dir, spec)
    md_second = build_index_markdown(refs_dir, spec)

    assert md_first == md_second
    assert "jazzy-harmonic" in md_first
    assert "24.04" in md_first
    assert "jazzy" in md_first
    assert "harmonic" in md_first
    assert "May 2029" in md_first
    assert "INDEX.md" not in md_first

    alpha_pos = md_first.index("a_dir/alpha.md")
    root_pos = md_first.index("root.txt")
    zeta_pos = md_first.index("z_dir/zeta.md")
    assert alpha_pos < root_pos < zeta_pos


def test_sync_refs_with_source_dir_and_read_only_permissions(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source_dir = tmp_path / "source_refs"
    (source_dir / "ros2").mkdir(parents=True)
    (source_dir / "gazebo").mkdir(parents=True)
    (source_dir / "ros2" / "qos.md").write_text("QoS guide", encoding="utf-8")
    (source_dir / "gazebo" / "world.sdf").write_text("<sdf/>", encoding="utf-8")

    refs_dir = sync_refs(workspace, "humble-fortress", source_dir=source_dir)

    assert refs_dir == workspace / ".marionette" / "refs"
    assert refs_dir.is_dir()

    copied_qos = refs_dir / "ros2" / "qos.md"
    copied_world = refs_dir / "gazebo" / "world.sdf"
    index_file = refs_dir / "INDEX.md"

    assert copied_qos.read_text(encoding="utf-8") == "QoS guide"
    assert copied_world.read_text(encoding="utf-8") == "<sdf/>"
    assert index_file.is_file()

    index_content = index_file.read_text(encoding="utf-8")
    assert "humble-fortress" in index_content
    assert "22.04" in index_content
    assert "humble" in index_content
    assert "fortress" in index_content
    assert "May 2027" in index_content
    assert "gazebo/world.sdf" in index_content
    assert "ros2/qos.md" in index_content
    assert "INDEX.md" not in index_content

    for file_path in (copied_qos, copied_world, index_file):
        mode = file_path.stat().st_mode
        assert not (mode & stat.S_IWRITE)


def test_sync_refs_idempotent_resync_over_read_only_files(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    source_v1 = tmp_path / "src_v1"
    (source_v1 / "sub").mkdir(parents=True)
    (source_v1 / "sub" / "old.md").write_text("old only", encoding="utf-8")
    (source_v1 / "shared.md").write_text("version 1", encoding="utf-8")

    refs_dir = sync_refs(workspace, "humble-fortress", source_dir=source_v1)
    assert (refs_dir / "sub" / "old.md").exists()

    # Re-sync with a different source_dir over existing read-only files.
    source_v2 = tmp_path / "src_v2"
    source_v2.mkdir()
    (source_v2 / "shared.md").write_text("version 2", encoding="utf-8")
    (source_v2 / "new.md").write_text("brand new", encoding="utf-8")

    refs_dir_v2 = sync_refs(workspace, "lyrical-jetty", source_dir=source_v2)
    assert refs_dir_v2 == refs_dir
    assert not (refs_dir / "sub" / "old.md").exists()
    assert not (refs_dir / "sub").exists()
    assert (refs_dir / "shared.md").read_text(encoding="utf-8") == "version 2"
    assert (refs_dir / "new.md").read_text(encoding="utf-8") == "brand new"

    index_v2 = (refs_dir / "INDEX.md").read_text(encoding="utf-8")
    assert "lyrical-jetty" in index_v2
    assert "May 2031" in index_v2
    assert "new.md" in index_v2
    assert "shared.md" in index_v2
    assert "old.md" not in index_v2

    # Re-sync with source_dir=None also overwrites read-only INDEX.md cleanly.
    refs_dir_v3 = sync_refs(workspace, "jazzy-harmonic")
    assert refs_dir_v3 == refs_dir
    index_v3 = (refs_dir / "INDEX.md").read_text(encoding="utf-8")
    assert "jazzy-harmonic" in index_v3
    assert "May 2029" in index_v3
    assert "new.md" in index_v3
    assert "shared.md" in index_v3
    assert not ((refs_dir / "INDEX.md").stat().st_mode & stat.S_IWRITE)


def test_sync_refs_dry_run_does_not_modify_disk(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source_dir = tmp_path / "source_refs"
    source_dir.mkdir()
    (source_dir / "guide.md").write_text("content", encoding="utf-8")

    target = sync_refs(workspace, "humble-fortress", source_dir=source_dir, dry_run=True)
    assert target == workspace / ".marionette" / "refs"
    assert not (workspace / ".marionette").exists()

    # Existing synced state must also remain untouched during dry_run=True.
    sync_refs(workspace, "humble-fortress", source_dir=source_dir)
    before_index = (target / "INDEX.md").read_text(encoding="utf-8")

    target_dry = sync_refs(workspace, "jazzy-harmonic", dry_run=True)
    assert target_dry == target
    assert (target / "INDEX.md").read_text(encoding="utf-8") == before_index


def test_sync_refs_includes_cli_reference_docker_and_three_examples(tmp_path: Path) -> None:
    from romarionette.core.workspace.refs import (
        resolve_workspace_refs_context,
        sync_marionette_self_refs,
    )

    refs_dir = tmp_path / ".marionette" / "refs"
    dest = sync_marionette_self_refs(refs_dir)

    cli_ref = dest / "CLI_REFERENCE.md"
    assert cli_ref.is_file()
    cli_text = cli_ref.read_text(encoding="utf-8")
    for cmd in ("test", "compare", "export", "deploy", "pipeline", "refs", "skills", "guard-hook"):
        assert f"romarionette {cmd}" in cli_text

    assert (dest / "cli" / "main.py").is_file()
    assert (dest / "docker" / "Dockerfile").is_file()
    assert (dest / "docker" / "Dockerfile.ros").is_file()
    assert (dest / "docker" / "docker-compose.yml").is_file()

    for example_name in (
        "warehouse_fleet_sample",
        "warehouse_python_client_sample",
        "warehouse_client_sample",
    ):
        ex_dir = dest / "examples" / example_name
        assert ex_dir.is_dir(), f"Missing example {example_name} in refs"
        assert not (ex_dir / ".marionette").exists()
        assert not (ex_dir / ".agents").exists()
        assert not (ex_dir / ".claude").exists()
        assert not list(ex_dir.rglob("__pycache__"))

    spec = get_target_profile("humble-fortress")
    index_md = build_index_markdown(refs_dir, spec)
    assert "## RoMarionette CLI & API Refs (`romarionette/`)" in index_md
    assert "## RoMarionette Docker & Example Blueprints" in index_md
    assert "CLI_REFERENCE.md" in index_md
    assert "warehouse_fleet_sample" in index_md
    assert "warehouse_python_client_sample" in index_md
    assert "warehouse_client_sample" in index_md

    fleet_root = Path("examples/warehouse_fleet_sample")
    _profile, fleet_sources = resolve_workspace_refs_context(fleet_root)
    source_names = [s.name for s in fleet_sources]
    for expected_source in (
        "ros2_common_interfaces",
        "ros2_rcl_interfaces",
        "ros2_rclpy",
        "ros2_launch",
        "ros2_launch_ros",
        "ros_gz",
    ):
        assert expected_source in source_names
    common = next(s for s in fleet_sources if s.name == "ros2_common_interfaces")
    assert "sensor_msgs/msg" in common.sparse_paths
    ros_gz = next(s for s in fleet_sources if s.name == "ros_gz")
    assert "ros_gz_bridge" in ros_gz.sparse_paths
    assert "ros_gz_interfaces/srv" in ros_gz.sparse_paths
    assert not any(p.endswith(".md") for p in ros_gz.sparse_paths)
