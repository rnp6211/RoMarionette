"""Unit tests for pre-export gates, reboot-stable udev rules, and real deployable packager."""

from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path
from typing import cast

import pytest
from ruamel.yaml import YAML

from romarionette.core.hardware.gates import ExportGateError, run_export_gates
from romarionette.core.hardware.packager import (
    build_export_manifest,
    generate_udev_rules,
    verify_model_sha256,
    write_export_bundle,
    write_hardware_export,
)
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    ModelArtifactConfig,
    RobotConfig,
    RobotDdsConfig,
    RobotDeviceConfig,
    TargetConfig,
)


def _write_pkg(pkg_dir: Path, name: str, deps: list[str] | None = None) -> None:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    dep_lines = "\n".join(f"  <exec_depend>{dep}</exec_depend>" for dep in (deps or []))
    (pkg_dir / "package.xml").write_text(
        f"""<?xml version="1.0"?>
<package format="3">
  <name>{name}</name>
  <version>0.1.0</version>
  <description>Package {name}</description>
  <maintainer email="dev@example.com">dev</maintainer>
  <license>Apache-2.0</license>
{dep_lines}
</package>
""",
        encoding="utf-8",
    )
    (pkg_dir / f"{name}.py").write_text("VALUE = 1\n", encoding="utf-8")


def _make_workspace(tmp_path: Path, *, corrupt_model: bool = False) -> MarionetteConfig:
    _write_pkg(tmp_path / "src" / "shared" / "fleet_common", "fleet_common")
    _write_pkg(tmp_path / "src" / "sim" / "warehouse_sim", "warehouse_sim")
    _write_pkg(tmp_path / "src" / "robot_1" / "beacon_vision", "beacon_vision", ["fleet_common"])
    _write_pkg(tmp_path / "src" / "robot_2" / "dock_control", "dock_control", ["fleet_common"])

    model_path = tmp_path / "models" / "beacon_detector.onnx"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    payload = b"real-onnx-placeholder-bytes"
    model_path.write_bytes(payload)
    expected_sha = "0" * 64 if corrupt_model else hashlib.sha256(payload).hexdigest()

    cal_path = tmp_path / "calibrations" / "rover_alpha.yaml"
    cal_path.parent.mkdir(parents=True, exist_ok=True)
    cal_path.write_text("camera_matrix: [1, 0, 0, 0, 1, 0, 0, 0, 1]\n", encoding="utf-8")

    config = MarionetteConfig(
        version=1,
        project="hw_export_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        topics={"odom": "/odom", "cmd_vel": "/cmd_vel"},
        models={
            "beacon_detector": ModelArtifactConfig(
                path="models/beacon_detector.onnx",
                sha256=expected_sha,
            )
        },
        robots={
            "rover_alpha": RobotConfig(
                board="jetson-orin-nano",
                arch="arm64",
                ros_base="ros-humble-ros-base",
                workspace_bucket="robot_1",
                packages=["beacon_vision"],
                models=["beacon_detector"],
                calibration="calibrations/rover_alpha.yaml",
                hw_launch_cmd="ros2 launch beacon_vision beacon_hw.launch.py use_sim_time:=false",
                gpu="nvidia",
                agent_port=8081,
                devices=[
                    RobotDeviceConfig(
                        path="/dev/ttyUSB0",
                        symlink="/dev/marionette_mcu",
                        latency_ms=1,
                        vendor_id="0403",
                        product_id="6001",
                        serial="ALPHA001",
                    )
                ],
                dds=RobotDdsConfig(
                    mode="unicast_peers",
                    rmw="cyclonedds",
                    domain_id=42,
                    interface="wlan0",
                    peers=["192.168.10.11", "192.168.10.12"],
                ),
            ),
            "rover_beta": RobotConfig(
                board="raspberry-pi-5",
                arch="arm64",
                ros_base="ros-humble-ros-base",
                workspace_bucket="robot_2",
                packages=["dock_control"],
                hw_launch_cmd="ros2 launch dock_control dock_hw.launch.py use_sim_time:=false",
                gpu="none",
                agent_port=8082,
                devices=[
                    RobotDeviceConfig(
                        path="/dev/ttyACM0",
                        symlink="/dev/marionette_mcu",
                        latency_ms=1,
                    )
                ],
                dds=RobotDdsConfig(
                    mode="unicast_peers",
                    rmw="cyclonedds",
                    domain_id=42,
                    peers=["192.168.10.11", "192.168.10.12"],
                ),
            ),
        },
    )
    sync_generated(config, tmp_path)
    return config


def test_generate_udev_rules_prefers_usb_vendor_product_serial_over_kernel() -> None:
    robot = RobotConfig(
        board="jetson-orin-nano",
        devices=[
            RobotDeviceConfig(
                path="/dev/ttyUSB0",
                symlink="/dev/marionette_mcu",
                latency_ms=1,
                vendor_id="0403",
                product_id="6001",
                serial="ALPHA001",
            ),
            RobotDeviceConfig(
                path="/dev/ttyACM0",
                symlink="marionette_lidar",
                latency_ms=2,
            ),
        ],
    )
    rules = generate_udev_rules(robot).splitlines()
    assert 'ATTRS{idVendor}=="0403"' in rules[0]
    assert 'ATTRS{idProduct}=="6001"' in rules[0]
    assert 'ATTRS{serial}=="ALPHA001"' in rules[0]
    assert "KERNEL==" not in rules[0]
    assert 'ATTR{latency_timer}="1"' in rules[0]
    assert 'KERNEL=="ttyACM0"' in rules[1]


def test_verify_model_sha256_match_and_mismatch(tmp_path: Path) -> None:
    f = tmp_path / "m.onnx"
    f.write_bytes(b"weights")
    sha = hashlib.sha256(b"weights").hexdigest()
    assert verify_model_sha256(f, sha.upper()) is True
    assert verify_model_sha256(f, "0" * 64) is False


def test_export_gates_block_corrupt_model_and_stale_ssot(tmp_path: Path) -> None:
    bad_cfg = _make_workspace(tmp_path, corrupt_model=True)
    with pytest.raises(ExportGateError, match="models_verified"):
        write_export_bundle(
            "rover_alpha",
            bad_cfg,
            tmp_path / "out",
            workspace_root=tmp_path,
            fmt="bundle",
        )

    good_cfg = _make_workspace(tmp_path / "stale", corrupt_model=False)
    (tmp_path / "stale" / ".marionette" / "generated" / "marionette_topics.py").write_text(
        'CONFIG_SHA256 = "stale"\n', encoding="utf-8"
    )
    report = run_export_gates("rover_alpha", good_cfg, tmp_path / "stale")
    assert report.passed is False
    failed = {c.name for c in report.checks if not c.ok}
    assert "ssot_fresh" in failed


def test_write_export_bundle_packs_real_isolated_src_models_ssot_dds_and_launcher(
    tmp_path: Path,
) -> None:
    cfg = _make_workspace(tmp_path)
    out = tmp_path / "exports"
    artifacts = write_export_bundle(
        "rover_alpha",
        cfg,
        out,
        workspace_root=tmp_path,
        fmt="bundle",
        verify_gates=True,
    )
    assert artifacts["archive"].is_file()
    assert artifacts["gates"].is_file()
    manifest = json.loads(artifacts["manifest"].read_text(encoding="utf-8"))
    assert manifest == build_export_manifest("rover_alpha", cfg, tmp_path)
    assert manifest["packages"] == ["beacon_vision", "fleet_common"]
    assert manifest["isolation"]["shared_packages"] == ["fleet_common"]

    with tarfile.open(artifacts["archive"], "r:gz") as tar:
        names = set(tar.getnames())
        assert "src/beacon_vision/package.xml" in names
        assert "src/fleet_common/package.xml" in names
        assert "generated/marionette_config.h" in names
        assert "models/beacon_detector.onnx" in names
        assert "calibrations/rover_alpha.yaml" in names
        assert "dds/cyclonedds.xml" in names
        assert "start-robot.sh" in names
        assert "romarionette-rover_alpha.service" in names
        assert "99-marionette-rover_alpha.rules" in names
        assert "marionette-manifest.json" in names
        assert not any("dock_control" in n for n in names)
        assert not any("warehouse_sim" in n for n in names)

        start_sh = tar.extractfile("start-robot.sh")
        assert start_sh is not None
        script_text = start_sh.read().decode("utf-8")
        assert "use_sim_time:=false" in script_text
        assert "romarionette agent --profile hw --port 8081" in script_text
        assert "CYCLONEDDS_URI" in script_text

        svc = tar.extractfile("romarionette-rover_alpha.service")
        assert svc is not None
        assert "%h/marionette/current" in svc.read().decode("utf-8")


def test_write_hardware_export_docker_generates_n_robot_compose_and_manifest(
    tmp_path: Path,
) -> None:
    cfg = _make_workspace(tmp_path)
    out = tmp_path / "exports_docker"
    result = write_hardware_export(
        cfg,
        out,
        workspace_root=tmp_path,
        fmt="docker",
        verify_gates=True,
    )
    assert result["manifest_path"].is_file()
    export_manifest = json.loads(result["manifest_path"].read_text(encoding="utf-8"))
    assert sorted(export_manifest["robots"].keys()) == ["rover_alpha", "rover_beta"]

    compose_path = out / "docker-compose.hw.yml"
    assert compose_path.is_file()
    yaml = YAML(typ="safe")
    compose_data = cast(dict[str, object], yaml.load(compose_path.read_text(encoding="utf-8")))
    services = cast(dict[str, dict[str, object]], compose_data["services"])
    assert sorted(services.keys()) == ["rover_alpha", "rover_beta"]
    assert services["rover_alpha"]["network_mode"] == "host"
    assert services["rover_alpha"]["runtime"] == "nvidia"
    assert "runtime" not in services["rover_beta"]

    alpha_df = (out / "rover_alpha" / "Dockerfile.hw").read_text(encoding="utf-8")
    assert "beacon_vision fleet_common" in alpha_df
    assert "COPY start-robot.sh" in alpha_df
