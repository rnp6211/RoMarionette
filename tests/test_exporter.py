"""Unit tests for hardware target exporter utilities."""

import hashlib
import json
from pathlib import Path

import pytest

from romarionette.core.exporter import (
    build_export_manifest,
    filter_robot_packages,
    generate_udev_rules,
    verify_model_sha256,
)
from romarionette.core.schema import (
    MarionetteConfig,
    RobotConfig,
    RobotDeviceConfig,
    SubsystemConfig,
    TargetConfig,
)


def test_generate_udev_rules_with_symlinks_and_latency() -> None:
    robot = RobotConfig(
        board="jetson-orin",
        devices=[
            RobotDeviceConfig(path="/dev/ttyUSB0", symlink="marionette_mcu"),
            RobotDeviceConfig(path="/dev/ttyUSB1", symlink="/dev/marionette_lidar", latency_ms=1),
            RobotDeviceConfig(path="/dev/ttyACM0", symlink=None, latency_ms=2),
            RobotDeviceConfig(path="/dev/video0", symlink="front_cam"),
        ],
    )

    rules = generate_udev_rules(robot)

    assert rules.splitlines() == [
        'SUBSYSTEM=="tty", KERNEL=="ttyUSB0", SYMLINK+="marionette_mcu"',
        'SUBSYSTEM=="tty", KERNEL=="ttyUSB1", SYMLINK+="marionette_lidar", ATTR{latency_timer}="1"',
        'SUBSYSTEM=="video4linux", KERNEL=="video0", SYMLINK+="front_cam"',
    ]


def test_generate_udev_rules_empty_when_no_symlinks() -> None:
    robot = RobotConfig(
        board="rpi5",
        devices=[RobotDeviceConfig(path="/dev/ttyUSB0", symlink=None)],
    )

    assert generate_udev_rules(robot) == ""
    assert generate_udev_rules(RobotConfig(board="rpi5")) == ""


def test_verify_model_sha256_match_and_mismatch(tmp_path: Path) -> None:
    model_path = tmp_path / "detector.onnx"
    payload = b"marionette-onnx-weights-payload"
    model_path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    assert verify_model_sha256(model_path, digest.lower()) is True
    assert verify_model_sha256(model_path, digest.upper()) is True
    assert verify_model_sha256(model_path, f"  {digest.upper()}  ") is True
    assert verify_model_sha256(model_path, "0" * 64) is False

    with pytest.raises(FileNotFoundError):
        verify_model_sha256(tmp_path / "missing.onnx", digest)


def test_filter_robot_packages_strips_sim_gazebo_and_tests() -> None:
    robot = RobotConfig(
        board="jetson-orin",
        packages=[
            "rover_nav",
            "rover_sim",
            "rover_gazebo",
            "test_rover_nav",
            "rover_control",
            "rover_nav",
        ],
        exclude=["*_sim", "*_gazebo", "test_*"],
    )

    filtered = filter_robot_packages(robot, ["extra_unused_pkg"])

    assert filtered == ["rover_control", "rover_nav"]


def test_filter_robot_packages_falls_back_to_all_packages_when_empty() -> None:
    robot = RobotConfig(
        board="jetson-orin",
        packages=[],
        exclude=["*_sim", "*_gazebo", "test_*"],
    )
    all_packages = [
        "rover_perception",
        "rover_sim",
        "world_gazebo",
        "test_perception",
        "rover_bringup",
        "rover_perception",
    ]

    filtered = filter_robot_packages(robot, all_packages)

    assert filtered == ["rover_bringup", "rover_perception"]


def test_build_export_manifest_and_missing_robot_error() -> None:
    config = MarionetteConfig(
        version=1,
        project="rover-alpha",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        subsystems={
            "navigation": SubsystemConfig(packages=["rover_nav", "rover_sim"]),
        },
        robots={
            "rover_1": RobotConfig(
                board="jetson-orin",
                arch="arm64",
                ros_base="ros-humble-ros-base",
                packages=["rover_nav", "rover_sim", "rover_gazebo", "test_nav", "rover_hw"],
                exclude=["*_sim", "*_gazebo", "test_*"],
                devices=[
                    RobotDeviceConfig(
                        path="/dev/ttyUSB0",
                        symlink="marionette_mcu",
                        latency_ms=1,
                    )
                ],
                gpu="nvidia",
                agent_port=8081,
            ),
        },
    )

    manifest = build_export_manifest("rover_1", config)

    assert set(manifest.keys()) == {
        "robot_id",
        "board",
        "arch",
        "ros_base",
        "packages",
        "udev_rules",
        "gpu",
        "agent_port",
    }
    assert manifest == {
        "robot_id": "rover_1",
        "board": "jetson-orin",
        "arch": "arm64",
        "ros_base": "ros-humble-ros-base",
        "packages": ["rover_hw", "rover_nav"],
        "udev_rules": (
            'SUBSYSTEM=="tty", KERNEL=="ttyUSB0", SYMLINK+="marionette_mcu", '
            'ATTR{latency_timer}="1"'
        ),
        "gpu": "nvidia",
        "agent_port": 8081,
    }
    # Ensure strict JSON serializability.
    assert json.loads(json.dumps(manifest)) == manifest

    with pytest.raises(KeyError):
        build_export_manifest("unknown_robot", config)
