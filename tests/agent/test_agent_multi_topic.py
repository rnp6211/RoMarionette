"""Anti-false-positive unit tests for safe read-only multi-topic observation."""

from __future__ import annotations

import pytest

from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.agent.ros_gateway import (
    BLOCKED_RAW_MSG_TYPES,
    TopicObservationRegistry,
)


def test_registry_lists_allowlisted_topics_and_caps_hz() -> None:
    reg = TopicObservationRegistry(
        allowlist={
            "/vision/beacons": "std_msgs/msg/String",
            "/camera/image_raw": "sensor_msgs/msg/Image",
        }
    )
    topics = {item["topic"]: item for item in reg.list_topics()}
    assert topics["/vision/beacons"]["blocked"] is False
    assert topics["/camera/image_raw"]["blocked"] is True

    sub = reg.subscribe("op-1", "/vision/beacons", max_hz=100.0)
    assert sub["max_hz"] == 15.0
    assert reg.subscriber_count("/vision/beacons") == 1

    # Throttled recording: first accepted, second at +0.01s dropped, third at +0.10s accepted.
    assert reg.record_sample("/vision/beacons", 1.00, {"count": 1}) is True
    assert reg.record_sample("/vision/beacons", 1.01, {"count": 2}) is False
    assert reg.record_sample("/vision/beacons", 1.10, {"count": 3}) is True
    assert reg.get_latest("/vision/beacons") == {"sim_time_s": 1.10, "payload": {"count": 3}}


def test_registry_blocks_raw_image_and_pointcloud_and_unallowlisted() -> None:
    reg = TopicObservationRegistry(
        allowlist={
            "/camera/image_raw": "sensor_msgs/msg/Image",
            "/points": "sensor_msgs/msg/PointCloud2",
        }
    )
    assert "sensor_msgs/msg/Image" in BLOCKED_RAW_MSG_TYPES
    with pytest.raises(PermissionError):
        reg.subscribe("op-1", "/camera/image_raw")
    with pytest.raises(PermissionError):
        reg.subscribe("op-1", "/points")
    with pytest.raises(PermissionError):
        reg.subscribe("op-1", "/secret/internal")


def test_registry_disconnect_auto_unsubscribes() -> None:
    reg = TopicObservationRegistry(allowlist={"/odom": "nav_msgs/msg/Odometry"})
    reg.subscribe("op-1", "/odom")
    reg.subscribe("op-2", "/odom")
    assert reg.subscriber_count("/odom") == 2

    reg.unsubscribe_all("op-1")
    assert reg.subscriber_count("/odom") == 1
    reg.unsubscribe_all("op-2")
    assert reg.subscriber_count("/odom") == 0


def test_protocol_handler_supports_read_only_topics_and_rejects_publish_topic() -> None:
    handler = AgentProtocolHandler(
        allowed_topics={
            "/vision/beacons": "std_msgs/msg/String",
            "/camera/image_raw": "sensor_msgs/msg/Image",
        }
    )
    resp_list = handler.handle_message({"type": "list_topics"}, now=1.0)
    assert resp_list["ok"] is True
    assert len(resp_list["topics"]) == 2

    resp_sub = handler.handle_message(
        {
            "type": "subscribe_topic",
            "operator_id": "op-1",
            "topic": "/vision/beacons",
            "max_hz": 50.0,
        },
        now=1.0,
    )
    assert resp_sub["ok"] is True
    assert resp_sub["max_hz"] == 15.0

    resp_blocked = handler.handle_message(
        {"type": "subscribe_topic", "operator_id": "op-1", "topic": "/camera/image_raw"},
        now=1.0,
    )
    assert resp_blocked["ok"] is False

    resp_pub = handler.handle_message(
        {"type": "publish_topic", "topic": "/cmd_vel", "payload": {"linear_x": 9.9}},
        now=1.0,
    )
    assert resp_pub["ok"] is False

    handler.on_operator_disconnect("op-1", now=1.1)
    assert handler.topic_registry.subscriber_count("/vision/beacons") == 0
