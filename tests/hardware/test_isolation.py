"""Unit tests for strict n-robot package isolation and bucket layout audit rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from romarionette.core.hardware.isolation import (
    IsolationViolationError,
    parse_package_xml_deps,
    resolve_robot_packages,
)
from romarionette.core.workspace.audit import audit_workspace
from romarionette.core.workspace.schema import MarionetteConfig, RobotConfig, TargetConfig


def _write_pkg(pkg_dir: Path, name: str, deps: list[str] | None = None) -> Path:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    dep_lines = "\n".join(f"  <exec_depend>{dep}</exec_depend>" for dep in (deps or []))
    pkg_xml = pkg_dir / "package.xml"
    pkg_xml.write_text(
        f"""<?xml version="1.0"?>
<package format="3">
  <name>{name}</name>
  <version>0.1.0</version>
  <description>Test package {name}</description>
  <maintainer email="dev@example.com">dev</maintainer>
  <license>Apache-2.0</license>
{dep_lines}
</package>
""",
        encoding="utf-8",
    )
    return pkg_xml


def _make_config(robots: dict[str, RobotConfig]) -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="n_robot_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots=robots,
    )


def test_parse_package_xml_deps_extracts_runtime_and_exported_deps(tmp_path: Path) -> None:
    xml_path = tmp_path / "package.xml"
    xml_path.write_text(
        """<package format="3">
  <name>demo</name>
  <depend>rclpy</depend>
  <exec_depend>common_lib</exec_depend>
  <build_export_depend>msgs_pkg</build_export_depend>
  <run_depend>legacy_pkg</run_depend>
  <test_depend>pytest</test_depend>
</package>
""",
        encoding="utf-8",
    )
    assert parse_package_xml_deps(xml_path) == {"rclpy", "common_lib", "msgs_pkg", "legacy_pkg"}


@pytest.mark.parametrize("robot_count", [1, 2, 3, 5])
def test_isolation_n_robots_1_2_3_and_5_buckets(tmp_path: Path, robot_count: int) -> None:
    _write_pkg(tmp_path / "src" / "shared" / "common_lib", "common_lib")
    _write_pkg(tmp_path / "src" / "sim" / "arena_sim", "arena_sim")
    robots: dict[str, RobotConfig] = {}
    for idx in range(1, robot_count + 1):
        bucket = f"robot_{idx}"
        pkg_name = f"bot_{idx}_core"
        _write_pkg(tmp_path / "src" / bucket / pkg_name, pkg_name, deps=["common_lib"])
        robots[f"bot_{idx}"] = RobotConfig(
            board="jetson-orin-nano",
            workspace_bucket=bucket,
            packages=[pkg_name],
        )

    config = _make_config(robots)
    for idx in range(1, robot_count + 1):
        rid = f"bot_{idx}"
        resolved = resolve_robot_packages(rid, config, tmp_path)
        assert resolved.packages == sorted([f"bot_{idx}_core", "common_lib"])
        assert resolved.shared_packages == ["common_lib"]
        assert "arena_sim" not in resolved.packages
        for other in range(1, robot_count + 1):
            if other != idx:
                assert f"bot_{other}_core" not in resolved.packages


def test_isolation_raises_on_cross_robot_transitive_dep(tmp_path: Path) -> None:
    _write_pkg(tmp_path / "src" / "shared" / "common_lib", "common_lib")
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a", deps=["pkg_b"])
    _write_pkg(tmp_path / "src" / "robot_2" / "pkg_b", "pkg_b")

    config = _make_config(
        {
            "r1": RobotConfig(board="jetson", workspace_bucket="robot_1", packages=["pkg_a"]),
            "r2": RobotConfig(board="rpi5", workspace_bucket="robot_2", packages=["pkg_b"]),
        }
    )

    with pytest.raises(IsolationViolationError, match=r"pkg_a.*pkg_b"):
        resolve_robot_packages("r1", config, tmp_path)


def test_isolation_raises_on_sim_transitive_dep(tmp_path: Path) -> None:
    _write_pkg(tmp_path / "src" / "sim" / "arena_sim", "arena_sim")
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a", deps=["arena_sim"])

    config = _make_config(
        {
            "r1": RobotConfig(board="jetson", workspace_bucket="robot_1", packages=["pkg_a"]),
        }
    )

    with pytest.raises(IsolationViolationError, match="arena_sim"):
        resolve_robot_packages("r1", config, tmp_path)


def test_isolation_rejects_unbucketed_src_package(tmp_path: Path) -> None:
    _write_pkg(tmp_path / "src" / "orphan_pkg", "orphan_pkg")
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a")

    config = _make_config(
        {
            "r1": RobotConfig(board="jetson", workspace_bucket="robot_1", packages=["pkg_a"]),
        }
    )

    with pytest.raises(IsolationViolationError, match="orphan_pkg"):
        resolve_robot_packages("r1", config, tmp_path)


def test_audit_flags_unbucketed_packages_and_cross_robot_leak(tmp_path: Path) -> None:
    _write_pkg(tmp_path / "src" / "orphan_pkg", "orphan_pkg")
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a", deps=["pkg_b"])
    _write_pkg(tmp_path / "src" / "robot_2" / "pkg_b", "pkg_b")

    config = _make_config(
        {
            "r1": RobotConfig(board="jetson", workspace_bucket="robot_1", packages=["pkg_a"]),
            "r2": RobotConfig(board="rpi5", workspace_bucket="robot_2", packages=["pkg_b"]),
        }
    )

    violations = audit_workspace(tmp_path, config)
    rules = {v.rule for v in violations}
    assert "hw_bucket_layout" in rules
    assert "hw_robot_isolation" in rules
