"""Unit tests for the deterministic MockAgent and its safety lease integration."""

import math

from romarionette.agent.mock_agent import MockAgent
from romarionette.agent.safety import SafetyState


def test_telemetry_snapshot_reports_lease_and_circular_pose() -> None:
    agent = MockAgent(deadman_timeout_s=0.2)

    initial = agent.telemetry_snapshot(0.0)
    assert initial == {
        "sim_time": 0.0,
        "state": SafetyState.READ_ONLY,
        "holder_id": None,
        "pose": {"x": 1.0, "y": 0.0, "yaw": 0.0},
    }

    assert agent.lease.acquire("op-1", now=1.0)
    leased = agent.telemetry_snapshot(1.25)
    assert leased == {
        "sim_time": 1.25,
        "state": SafetyState.LEASED,
        "holder_id": "op-1",
        "pose": {
            "x": round(math.cos(1.25), 4),
            "y": round(math.sin(1.25), 4),
            "yaw": 1.25,
        },
    }


def test_send_cmd_vel_rejected_in_read_only() -> None:
    agent = MockAgent(deadman_timeout_s=0.2)

    assert not agent.send_cmd_vel("op-1", 0.5, -0.2, now=1.0)
    assert agent.last_cmd_vel == (0.0, 0.0)
    assert agent.lease.state == SafetyState.READ_ONLY


def test_send_cmd_vel_allowed_when_leased_and_rejects_other_operator() -> None:
    agent = MockAgent(deadman_timeout_s=0.2)
    assert agent.lease.acquire("op-1", now=1.0)

    assert agent.send_cmd_vel("op-1", 0.8, 0.25, now=1.1)
    assert agent.last_cmd_vel == (0.8, 0.25)

    assert not agent.send_cmd_vel("op-2", 0.3, 0.0, now=1.15)
    assert agent.last_cmd_vel == (0.0, 0.0)


def test_send_cmd_vel_zeroed_on_deadman_timeout() -> None:
    agent = MockAgent(deadman_timeout_s=0.2)
    assert agent.lease.acquire("op-1", now=1.0)

    assert agent.send_cmd_vel("op-1", 0.6, 0.1, now=1.1)
    assert agent.last_cmd_vel == (0.6, 0.1)

    assert not agent.send_cmd_vel("op-1", 0.6, 0.1, now=1.25)
    assert agent.last_cmd_vel == (0.0, 0.0)
    assert agent.lease.state == SafetyState.SAFE_IDLE
    assert agent.lease.holder_id is None


def test_trigger_estop_revokes_lease_and_zeros_velocity() -> None:
    agent = MockAgent(deadman_timeout_s=0.2)
    assert agent.lease.acquire("op-1", now=1.0)
    assert agent.send_cmd_vel("op-1", 0.9, -0.4, now=1.05)
    assert agent.last_cmd_vel == (0.9, -0.4)

    agent.trigger_estop()

    assert agent.lease.state == SafetyState.E_STOP
    assert agent.lease.holder_id is None
    assert agent.last_cmd_vel == (0.0, 0.0)
    assert not agent.send_cmd_vel("op-1", 0.5, 0.0, now=1.1)
    assert agent.last_cmd_vel == (0.0, 0.0)
