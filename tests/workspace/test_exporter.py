"""Unit tests for hardware target exporter utilities."""

import hashlib
import json
import tarfile
from pathlib import Path
from typing import cast

import pytest
from ruamel.yaml import YAML

from romarionette.core.workspace.exporter import (
    build_deploy_plan,
    build_export_manifest,
    filter_robot_packages,
    generate_udev_rules,
    verify_model_sha256,
    write_export_bundle,
)
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    RobotConfig,
    RobotDeviceConfig,
    SubsystemConfig,
    TargetConfig,
)


def _sample_config(*, gpu: str = "nvidia") -> MarionetteConfig:
    return MarionetteConfig(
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
                    ),
                    RobotDeviceConfig(path="/dev/video0", symlink=None),
                ],
                gpu=gpu,
                agent_port=8081,
            ),
        },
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


def test_write_export_bundle_systemd_and_tarball(tmp_path: Path) -> None:
    config = _sample_config(gpu="nvidia")

    artifacts = write_export_bundle("rover_1", config, tmp_path, fmt="bundle")

    bundle_dir = tmp_path / "rover_1"
    assert set(artifacts.keys()) == {"manifest", "udev_rules", "service", "archive"}
    assert artifacts["manifest"] == bundle_dir / "marionette-manifest.json"
    assert artifacts["udev_rules"] == bundle_dir / "99-marionette-rover_1.rules"
    assert artifacts["service"] == bundle_dir / "romarionette-rover_1.service"
    assert artifacts["archive"] == bundle_dir / "rover_1.tar.gz"
    for path in artifacts.values():
        assert path.is_file()

    manifest = json.loads(artifacts["manifest"].read_text(encoding="utf-8"))
    assert manifest == build_export_manifest("rover_1", config)

    rules_text = artifacts["udev_rules"].read_text(encoding="utf-8").strip()
    assert rules_text == generate_udev_rules(config.robots["rover_1"])

    service_text = artifacts["service"].read_text(encoding="utf-8")
    assert "[Unit]" in service_text
    assert "[Service]" in service_text
    assert "[Install]" in service_text
    assert "source /opt/ros/humble/setup.bash" in service_text
    assert "source /opt/marionette/current/install/setup.bash" in service_text
    assert "WantedBy=multi-user.target" in service_text

    with tarfile.open(artifacts["archive"], "r:gz") as archive:
        member_names = sorted(archive.getnames())
        assert member_names == [
            "99-marionette-rover_1.rules",
            "marionette-manifest.json",
            "romarionette-rover_1.service",
        ]
        extracted_service = archive.extractfile("romarionette-rover_1.service")
        assert extracted_service is not None
        assert extracted_service.read().decode("utf-8") == service_text


def test_write_export_bundle_docker_with_and_without_nvidia_gpu(tmp_path: Path) -> None:
    gpu_config = _sample_config(gpu="nvidia")
    gpu_out = tmp_path / "with_gpu"

    artifacts = write_export_bundle("rover_1", gpu_config, gpu_out, fmt="docker")

    bundle_dir = gpu_out / "rover_1"
    assert set(artifacts.keys()) == {"manifest", "udev_rules", "dockerfile", "compose"}
    assert artifacts["dockerfile"] == bundle_dir / "Dockerfile.hw"
    assert artifacts["compose"] == bundle_dir / "docker-compose.hw.yml"
    for path in artifacts.values():
        assert path.is_file()

    dockerfile_text = artifacts["dockerfile"].read_text(encoding="utf-8")
    assert "FROM ${ROS_BASE} AS builder" in dockerfile_text
    assert "FROM ${ROS_BASE} AS runtime" in dockerfile_text
    assert "COPY --from=builder" in dockerfile_text
    assert "ros:humble-ros-base" in dockerfile_text
    assert "ros-humble-ros-base" in dockerfile_text
    assert "rover_hw rover_nav" in dockerfile_text

    yaml = YAML(typ="safe")
    compose_data = cast(
        dict[str, object], yaml.load(artifacts["compose"].read_text(encoding="utf-8"))
    )
    services = cast(dict[str, dict[str, object]], compose_data["services"])
    rover_svc = services["rover_1"]
    assert rover_svc["devices"] == [
        "/dev/ttyUSB0:/dev/marionette_mcu",
        "/dev/video0:/dev/video0",
    ]
    assert rover_svc["runtime"] == "nvidia"
    deploy = cast(dict[str, object], rover_svc["deploy"])
    resources = cast(dict[str, object], deploy["resources"])
    reservations = cast(dict[str, object], resources["reservations"])
    gpu_devices = cast(list[dict[str, object]], reservations["devices"])
    assert gpu_devices[0]["driver"] == "nvidia"
    assert gpu_devices[0]["capabilities"] == ["gpu"]

    cpu_config = _sample_config(gpu="none")
    cpu_out = tmp_path / "no_gpu"
    cpu_artifacts = write_export_bundle("rover_1", cpu_config, cpu_out, fmt="docker")
    cpu_compose = cast(
        dict[str, object], yaml.load(cpu_artifacts["compose"].read_text(encoding="utf-8"))
    )
    cpu_services = cast(dict[str, dict[str, object]], cpu_compose["services"])
    assert "runtime" not in cpu_services["rover_1"]
    assert "deploy" not in cpu_services["rover_1"]


def test_write_export_bundle_validation_errors(tmp_path: Path) -> None:
    config = _sample_config()

    with pytest.raises(KeyError):
        write_export_bundle("missing_robot", config, tmp_path)

    with pytest.raises(ValueError, match="Unsupported export format"):
        write_export_bundle("rover_1", config, tmp_path, fmt="helm")  # type: ignore[arg-type]


def test_build_deploy_plan_deterministic_atomic_ssh_and_validation() -> None:
    config = _sample_config()

    plan_a = build_deploy_plan("rover_1", "rover@192.168.1.50", config)
    plan_b = build_deploy_plan("rover_1", "rover@192.168.1.50", config)
    assert plan_a == plan_b
    assert len(plan_a) >= 4

    joined = "\n".join(plan_a)
    assert "ssh rover@192.168.1.50" in joined
    assert "rover_1.tar.gz" in joined
    assert "ln -sfn" in joined
    assert "mv -Tf" in joined
    assert "/opt/marionette/current" in joined
    assert plan_a[-1].endswith("romarionette doctor --profile hw'") or (
        "romarionette doctor --profile hw" in plan_a[-1]
    )

    with pytest.raises(KeyError):
        build_deploy_plan("unknown_robot", "rover@192.168.1.50", config)

    with pytest.raises(ValueError, match="host"):
        build_deploy_plan("rover_1", "   ", config)
