"""Unit tests for real linux/arm64 Docker buildx parity verification and reports."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from romarionette.core.hardware.arm64_parity import verify_arch_parity
from romarionette.core.hardware.packager import write_hardware_export
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    ModelArtifactConfig,
    RobotConfig,
    RobotDdsConfig,
    TargetConfig,
)


def _write_pkg(pkg_dir: Path, name: str) -> None:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.xml").write_text(
        f'<?xml version="1.0"?>\n<package format="3"><name>{name}</name></package>\n',
        encoding="utf-8",
    )


def _make_docker_export(tmp_path: Path) -> tuple[MarionetteConfig, Path]:
    import hashlib

    _write_pkg(tmp_path / "src" / "robot_1" / "beacon_vision", "beacon_vision")
    _write_pkg(tmp_path / "src" / "robot_2" / "dock_control", "dock_control")
    model_path = tmp_path / "models" / "beacon_detector.onnx"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    payload = b"onnx-arm64-test-bytes"
    model_path.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()

    cfg = MarionetteConfig(
        version=1,
        project="arm64_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        models={
            "beacon_detector": ModelArtifactConfig(path="models/beacon_detector.onnx", sha256=sha)
        },
        robots={
            "rover_alpha": RobotConfig(
                board="jetson-orin-nano",
                arch="arm64",
                workspace_bucket="robot_1",
                packages=["beacon_vision"],
                models=["beacon_detector"],
                dds=RobotDdsConfig(
                    mode="unicast_peers",
                    rmw="cyclonedds",
                    domain_id=42,
                    peers=["192.168.10.11"],
                ),
            ),
            "rover_beta": RobotConfig(
                board="raspberry-pi-5",
                arch="arm64",
                workspace_bucket="robot_2",
                packages=["dock_control"],
            ),
        },
    )
    sync_generated(cfg, tmp_path)
    export_dir = tmp_path / "exports"
    write_hardware_export(cfg, export_dir, workspace_root=tmp_path, fmt="docker", verify_gates=True)
    return cfg, export_dir


def test_verify_arch_parity_passes_for_jetson_and_rpi_arm64(tmp_path: Path) -> None:
    cfg, export_dir = _make_docker_export(tmp_path)

    def fake_runner(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        joined = " ".join(cmd)
        if "buildx" in cmd:
            assert "linux/arm64" in joined
            return subprocess.CompletedProcess(cmd, 0, stdout="built\n", stderr="")
        if "image" in cmd and "inspect" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="arm64 524288000\n", stderr="")
        if "docker" in cmd and "run" in cmd:
            is_alpha = "rover_alpha" in joined
            smoke = {
                "uname_m": "aarch64",
                "installed_packages": ["beacon_vision"] if is_alpha else ["dock_control"],
                "models_verified": True,
                "config_header_present": True,
                "udev_present": True,
                "dds_present": is_alpha,
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(smoke) + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    report = verify_arch_parity(cfg, export_dir, cmd_runner=fake_runner)
    assert report.passed is True
    assert report.robots["rover_alpha"].uname_m == "aarch64"
    assert report.robots["rover_alpha"].image_size_mb == 500.0
    assert report.robots["rover_beta"].uname_m == "aarch64"
    assert (export_dir / "arch_parity_report.json").is_file()
    assert (export_dir / "arch_parity_report.html").is_file()
    saved = json.loads((export_dir / "arch_parity_report.json").read_text(encoding="utf-8"))
    assert "QEMU" in saved["disclosure"]


def test_verify_arch_parity_fails_on_wrong_arch_or_package_leak(tmp_path: Path) -> None:
    cfg, export_dir = _make_docker_export(tmp_path)

    def fake_runner(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        joined = " ".join(cmd)
        if "buildx" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="built\n", stderr="")
        if "image" in cmd and "inspect" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="amd64 100000000\n", stderr="")
        if "docker" in cmd and "run" in cmd:
            smoke = {
                "uname_m": "x86_64" if "rover_alpha" in joined else "aarch64",
                "installed_packages": (
                    ["beacon_vision"]
                    if "rover_alpha" in joined
                    else ["dock_control", "beacon_vision"]
                ),
                "models_verified": False,
                "config_header_present": True,
                "udev_present": True,
                "dds_present": False,
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(smoke) + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    report = verify_arch_parity(cfg, export_dir, cmd_runner=fake_runner)
    assert report.passed is False
    assert report.robots["rover_alpha"].passed is False
    assert "aarch64" in (report.robots["rover_alpha"].error or "")
    assert report.robots["rover_beta"].passed is False
    assert report.robots["rover_beta"].leaked_packages == ["beacon_vision"]
