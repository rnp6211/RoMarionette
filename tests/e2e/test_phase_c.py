"""Anti-false-positive tests for transitive package isolation, calibration, and pre-export gates."""

from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path

import pytest

from romarionette.core.hardware.gates import ExportGateError
from romarionette.core.hardware.isolation import resolve_robot_packages
from romarionette.core.hardware.packager import write_export_bundle
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.schema import MarionetteConfig, RobotConfig, TargetConfig


def _write_pkg(root: Path, rel: str, name: str, deps: list[str] = ()) -> None:
    pkg_dir = root / "src" / rel
    pkg_dir.mkdir(parents=True, exist_ok=True)
    dep_xml = "\n".join(f"  <exec_depend>{d}</exec_depend>" for d in deps)
    (pkg_dir / "package.xml").write_text(
        f'<?xml version="1.0"?>\n<package format="3">\n  <name>{name}</name>\n{dep_xml}\n</package>\n',
        encoding="utf-8",
    )


def test_resolve_robot_packages_pulls_shared_and_excludes_sim_and_other_robot(
    tmp_path: Path,
) -> None:
    _write_pkg(tmp_path, "robot_1/pkg_a", "pkg_a", ["common_math", "rclpy"])
    _write_pkg(tmp_path, "shared/common_math", "common_math", ["proto_msgs"])
    _write_pkg(tmp_path, "shared/proto_msgs", "proto_msgs", [])
    _write_pkg(tmp_path, "robot_2/pkg_b", "pkg_b", [])
    _write_pkg(tmp_path, "sim/gz_sim", "gz_sim", [])

    cfg = MarionetteConfig(
        version=1,
        project="iso_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={
            "r1": RobotConfig(
                board="jetson-orin-nano",
                workspace_bucket="robot_1",
                packages=["pkg_a"],
                exclude=["*_sim", "*_gazebo", "test_*"],
            ),
            "r2": RobotConfig(
                board="rpi5",
                workspace_bucket="robot_2",
                packages=["pkg_b"],
            ),
        },
    )
    resolved = resolve_robot_packages("r1", cfg, tmp_path)
    assert resolved.packages == ["common_math", "pkg_a", "proto_msgs"]
    assert resolved.shared_packages == ["common_math", "proto_msgs"]


def test_write_export_bundle_wires_transitive_deps_and_calibration(tmp_path: Path) -> None:
    _write_pkg(tmp_path, "robot_1/pkg_a", "pkg_a", ["common_math", "rclpy"])
    _write_pkg(tmp_path, "shared/common_math", "common_math", ["proto_msgs"])
    _write_pkg(tmp_path, "shared/proto_msgs", "proto_msgs", [])
    _write_pkg(tmp_path, "sim/gz_sim", "gz_sim", [])
    cal_dir = tmp_path / "calibrations"
    cal_dir.mkdir()
    cal_file = cal_dir / "r1.yaml"
    cal_bytes = b"camera_offset_m: 0.12\n"
    cal_file.write_bytes(cal_bytes)
    expected_sha = hashlib.sha256(cal_bytes).hexdigest()

    cfg = MarionetteConfig(
        version=1,
        project="cal_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={
            "r1": RobotConfig(
                board="jetson-orin-nano",
                workspace_bucket="robot_1",
                packages=["pkg_a"],
                exclude=["*_sim", "*_gazebo", "test_*"],
                calibration="calibrations/r1.yaml",
            )
        },
    )
    sync_generated(cfg, tmp_path)

    out_bundle = tmp_path / "out_bundle"
    artifacts = write_export_bundle("r1", cfg, out_bundle, fmt="bundle", workspace_root=tmp_path)
    manifest = json.loads(artifacts["manifest"].read_text(encoding="utf-8"))
    assert manifest["packages"] == ["common_math", "pkg_a", "proto_msgs"]
    assert manifest["calibration"] == "calibrations/r1.yaml"
    assert manifest["calibration_sha256"] == expected_sha
    assert artifacts["calibration"].is_file()
    with tarfile.open(artifacts["archive"], "r:gz") as archive:
        assert "calibrations/r1.yaml" in archive.getnames()

    out_docker = tmp_path / "out_docker"
    docker_arts = write_export_bundle("r1", cfg, out_docker, fmt="docker", workspace_root=tmp_path)
    dockerfile_text = docker_arts["dockerfile"].read_text(encoding="utf-8")
    assert "COPY calibrations/r1.yaml /opt/marionette/calibrations/r1.yaml" in dockerfile_text


def test_write_export_bundle_raises_when_declared_calibration_missing(tmp_path: Path) -> None:
    cfg = MarionetteConfig(
        version=1,
        project="cal_missing",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={
            "r1": RobotConfig(
                board="jetson-orin-nano",
                workspace_bucket="robot_1",
                packages=["pkg_a"],
                calibration="calibrations/missing.yaml",
            )
        },
    )
    sync_generated(cfg, tmp_path)
    with pytest.raises(ExportGateError, match="missing.yaml"):
        write_export_bundle("r1", cfg, tmp_path / "out", fmt="bundle", workspace_root=tmp_path)
