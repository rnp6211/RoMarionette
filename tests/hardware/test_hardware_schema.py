"""Unit tests for n-robot hardware, DDS, HIL, and USB udev schema models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from romarionette.core.workspace.schema import (
    RobotConfig,
    RobotDdsConfig,
    RobotDeviceConfig,
    RobotHilConfig,
)


def test_robot_config_defaults_and_opt_in_hil_sha_check() -> None:
    robot = RobotConfig(board="jetson-orin-nano")
    assert robot.remote_root == "~/marionette"
    assert robot.dds.mode == "none"
    assert robot.dds.rmw == "cyclonedds"
    assert robot.hil is None
    assert RobotHilConfig().verify_config_sha256 is False


def test_robot_config_accepts_full_hardware_dds_hil_and_usb_ids() -> None:
    robot = RobotConfig(
        board="jetson-orin-nano",
        host="rover@192.168.10.11",
        remote_root="/opt/marionette",
        workspace_bucket="robot_1",
        hw_launch_cmd="ros2 launch beacon_vision beacon_hw.launch.py use_sim_time:=false",
        models=["beacon_detector"],
        devices=[
            RobotDeviceConfig(
                path="/dev/ttyUSB0",
                symlink="/dev/marionette_mcu",
                latency_ms=1,
                vendor_id="0403",
                product_id="6001",
                serial="FT12345",
                baudrate=115200,
            )
        ],
        dds=RobotDdsConfig(
            mode="unicast_peers",
            rmw="cyclonedds",
            domain_id=42,
            interface="wlan0",
            peers=["192.168.10.11", "192.168.10.12"],
        ),
        hil=RobotHilConfig(
            transport="udp",
            host="127.0.0.1",
            port=9001,
            max_latency_ms=25.0,
            verify_config_sha256=True,
        ),
    )
    assert robot.remote_root == "/opt/marionette"
    assert robot.workspace_bucket == "robot_1"
    assert robot.dds.domain_id == 42
    assert robot.hil is not None and robot.hil.verify_config_sha256 is True
    assert robot.devices[0].vendor_id == "0403"
    assert robot.devices[0].product_id == "6001"
    assert robot.devices[0].serial == "FT12345"
    assert robot.devices[0].baudrate == 115200


def test_robot_dds_domain_id_bounds_and_strict_extra_forbid() -> None:
    with pytest.raises(ValidationError):
        RobotDdsConfig(domain_id=233)
    with pytest.raises(ValidationError):
        RobotDdsConfig(domain_id=-1)
    with pytest.raises(ValidationError):
        RobotDdsConfig(mode="unicast_peers", peers=[])
    with pytest.raises(ValidationError):
        RobotConfig(board="rpi5", remote_root="   ")
    with pytest.raises(ValidationError):
        RobotConfig(board="rpi5", unknown_field=True)  # type: ignore[call-arg]
