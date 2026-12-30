"""Unit tests for optional DDS XML/env generation and peer reachability probes."""

from __future__ import annotations

import socket
from xml.etree import ElementTree as ET

from romarionette.core.hardware.dds import probe_dds_peers, render_dds_config
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    RobotConfig,
    RobotDdsConfig,
    TargetConfig,
)


def _config_with_dds(dds: RobotDdsConfig) -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="dds_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={"r1": RobotConfig(board="jetson", dds=dds)},
    )


def test_dds_mode_none_returns_empty_env_and_no_xml() -> None:
    rendered = render_dds_config("r1", _config_with_dds(RobotDdsConfig(mode="none")))
    assert rendered.filename is None
    assert rendered.xml_content is None
    assert rendered.env_vars == {}


def test_dds_mode_isolated_sets_localhost_only_and_domain_id() -> None:
    rendered = render_dds_config(
        "r1",
        _config_with_dds(RobotDdsConfig(mode="isolated", domain_id=17)),
    )
    assert rendered.filename is None
    assert rendered.xml_content is None
    assert rendered.env_vars["ROS_LOCALHOST_ONLY"] == "1"
    assert rendered.env_vars["ROS_DOMAIN_ID"] == "17"


def test_dds_mode_unicast_peers_cyclonedds_and_fastdds_valid_xml() -> None:
    cyclone = render_dds_config(
        "r1",
        _config_with_dds(
            RobotDdsConfig(
                mode="unicast_peers",
                rmw="cyclonedds",
                domain_id=42,
                interface="wlan0",
                peers=["192.168.10.11", "192.168.10.12"],
            )
        ),
        remote_dds_dir="/home/rover/marionette/current/dds",
    )
    assert cyclone.filename == "cyclonedds.xml"
    assert cyclone.xml_content is not None
    root = ET.fromstring(cyclone.xml_content)
    peer_addrs = [el.attrib["address"] for el in root.findall(".//{*}Peer")]
    assert peer_addrs == ["192.168.10.11", "192.168.10.12"]
    assert cyclone.env_vars["RMW_IMPLEMENTATION"] == "rmw_cyclonedds_cpp"
    assert cyclone.env_vars["ROS_DOMAIN_ID"] == "42"
    assert (
        "file:///home/rover/marionette/current/dds/cyclonedds.xml"
        in cyclone.env_vars["CYCLONEDDS_URI"]
    )

    fastdds = render_dds_config(
        "r1",
        _config_with_dds(
            RobotDdsConfig(
                mode="unicast_peers",
                rmw="fastdds",
                domain_id=42,
                peers=["192.168.10.11"],
            )
        ),
        remote_dds_dir="/home/rover/marionette/current/dds",
    )
    assert fastdds.filename == "fastdds_peers.xml"
    assert fastdds.xml_content is not None
    froot = ET.fromstring(fastdds.xml_content)
    addrs = [el.text for el in froot.findall(".//{*}address") if el.text]
    assert addrs == ["192.168.10.11"]
    assert fastdds.env_vars["RMW_IMPLEMENTATION"] == "rmw_fastrtps_cpp"
    assert (
        fastdds.env_vars["FASTRTPS_DEFAULT_PROFILES_FILE"]
        == "/home/rover/marionette/current/dds/fastdds_peers.xml"
    )


def test_probe_dds_peers_detects_reachable_loopback_and_unreachable_port() -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        res = probe_dds_peers(["127.0.0.1", "192.0.2.1"], port=port, timeout_s=0.1)
        assert res["127.0.0.1"] is True
        assert res["192.0.2.1"] is False
    finally:
        srv.close()
