"""Unit tests for MarionetteClientHelper and AgentProtocolHandler safety invariants."""

from __future__ import annotations

from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.core.client_harness import MarionetteClientHelper


def test_client_harness_verifies_full_safety_and_mission_contract() -> None:
    handler = AgentProtocolHandler(project="warehouse_fleet_sample", deadman_timeout_s=0.2)
    helper = MarionetteClientHelper(handler)

    helper.assert_read_only_by_default()
    helper.assert_single_operator_exclusion("op1", "op2")
    helper.assert_deadman_trips("op1")
    helper.assert_disconnect_zeros_vel("op1")
    helper.assert_estop_overrides_lease("op1", "safety_observer")
    helper.assert_cmd_vel_clamped("op1", vx=9.0, wz=-9.0)
    helper.assert_mission_and_param_flow("op1")
    assert helper.assert_mark_clip_persists("incident_01") >= 1

    forensics = helper.capture_client_forensics()
    assert forensics["current_stage"] == "hold"
    assert forensics["transitions"]
