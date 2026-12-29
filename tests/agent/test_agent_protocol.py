"""Unit tests for the pure-Python AgentProtocolHandler and frame encoding."""

from __future__ import annotations

from pathlib import Path

import pytest

from romarionette.agent.protocol import AgentProtocolHandler, decode_frame, encode_frame
from romarionette.agent.safety import SafetyState
from romarionette.core.artifacts.recorder import load_recorded_events

_CLIP = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "warehouse_fleet_sample"
    / "recordings"
    / "beacon_clip.jsonl"
)


def test_protocol_lease_clamp_deadman_estop_and_mark() -> None:
    handler = AgentProtocolHandler(
        project="demo",
        config_sha256="abc123",
        deadman_timeout_s=0.2,
        max_linear_mps=1.0,
        max_angular_rps=2.0,
    )

    preflight = handler.handle_message({"type": "preflight"}, now=0.0)
    assert preflight["ok"] is True
    assert preflight["preflight"]["config_sha256"] == "abc123"

    # Rejected while READ_ONLY
    denied = handler.handle_message(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.1},
        now=0.0,
    )
    assert denied["ok"] is False

    # Exclusive acquire
    assert handler.handle_message({"type": "acquire_lease", "operator_id": "op1"}, now=0.0)["ok"]
    assert not handler.handle_message({"type": "acquire_lease", "operator_id": "op2"}, now=0.05)[
        "ok"
    ]

    # Velocity clamped to max_linear_mps / max_angular_rps
    cmd = handler.handle_message(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 9.0, "wz": -5.0},
        now=0.1,
    )
    assert cmd["ok"] is True
    assert cmd["last_cmd_vel"] == [1.0, -2.0]

    # Heartbeat & clip marker
    assert handler.handle_message({"type": "heartbeat", "operator_id": "op1"}, now=0.15)["ok"]
    mark = handler.handle_message({"type": "mark_clip", "label": "issue_seen"}, now=0.16)
    assert mark["ok"] is True
    assert mark["buffered_events"] == 1

    # Dead-man timeout trips SAFE_IDLE and zeros velocity
    expired = handler.handle_message(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.0},
        now=0.6,
    )
    assert expired["ok"] is False
    assert expired["lease"]["state"] == SafetyState.SAFE_IDLE
    assert expired["last_cmd_vel"] == [0.0, 0.0]

    # E-Stop & reset
    assert handler.handle_message({"type": "estop"}, now=0.7)["lease"]["state"] == "E_STOP"
    assert handler.handle_message({"type": "reset_estop"}, now=0.8)["lease"]["state"] == "READ_ONLY"

    unknown = handler.handle_message({"type": "bogus"}, now=0.9)
    assert unknown["ok"] is False
    assert "Unknown message type" in unknown["error"]


def test_protocol_bag_replay_and_json_frame_roundtrip() -> None:
    events = load_recorded_events(_CLIP)
    handler = AgentProtocolHandler(bag_events=events)
    resp = handler.handle_message({"type": "get_telemetry"}, now=0.0)
    assert resp["ok"] is True
    assert resp["telemetry"]["topic"] == "/clock"

    encoded = encode_frame(resp, binary=False)
    assert isinstance(encoded, str)
    assert decode_frame(encoded) == resp

    with pytest.raises(TypeError, match="object"):
        decode_frame("[1, 2, 3]")
