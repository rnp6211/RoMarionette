"""Unit tests for Agent HTTP topic observation routes and /vision/preview.svg."""

from __future__ import annotations

from pathlib import Path

import pytest

from romarionette.agent.protocol import AgentProtocolHandler


def _write_manifest(workspace: Path) -> None:
    (workspace / "marionette.yaml").write_text(
        """version: 1
project: preview_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
topics:
  odom: "/odom"
  beacons: "/vision/beacons"
  camera_raw: "/camera/image_raw"
""",
        encoding="utf-8",
    )


def test_render_vision_preview_svg_reflects_state_pose_and_beacons() -> None:
    from romarionette.agent.protocol import render_vision_preview_svg

    handler = AgentProtocolHandler(
        project="preview_demo",
        allowed_topics={
            "/odom": "nav_msgs/msg/Odometry",
            "/vision/beacons": "geometry_msgs/msg/PointStamped",
        },
    )
    handler.topic_registry.subscribe("op1", "/vision/beacons", max_hz=10.0)
    assert handler.topic_registry.record_sample("/vision/beacons", 4.2, {"x": 1.25, "y": -0.35})
    svg = render_vision_preview_svg(handler, 4.2)
    assert "<svg" in svg
    assert "sim_time=4.20s" in svg
    assert "READ_ONLY" in svg
    assert "1.25" in svg
    assert "-0.35" in svg


def test_agent_http_topics_and_latest_allowlist_and_rejection(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from romarionette.agent.server import create_agent_app

    _write_manifest(tmp_path)
    app = create_agent_app(tmp_path, profile="mock")
    client = TestClient(app)

    res = client.get("/topics")
    assert res.status_code == 200
    topic_names = {entry["topic"] for entry in res.json()["topics"]}
    assert "/odom" in topic_names
    assert "/vision/beacons" in topic_names

    latest_ok = client.get("/topics/latest", params={"topic": "/vision/beacons"})
    assert latest_ok.status_code == 200
    assert latest_ok.json()["topic"] == "/vision/beacons"

    latest_denied = client.get("/topics/latest", params={"topic": "/secret/internal"})
    assert latest_denied.status_code == 403


def test_agent_vision_preview_svg_endpoint(tmp_path: Path) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from romarionette.agent.server import create_agent_app

    _write_manifest(tmp_path)
    app = create_agent_app(tmp_path, profile="mock")
    client = TestClient(app)

    res = client.get("/vision/preview.svg")
    assert res.status_code == 200
    assert "image/svg+xml" in res.headers["content-type"]
    assert res.headers.get("cache-control") == "no-store"
    body = res.text
    assert "<svg" in body
    assert "sim_time=" in body
    assert "READ_ONLY" in body
