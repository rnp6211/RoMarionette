"""Reusable black-box test helper for Marionette Client / Agent control-plane tests."""

from __future__ import annotations

from typing import Any

from romarionette.agent.protocol import AgentProtocolHandler


class MarionetteClientHelper:
    """Assertion helper verifying lease safety, dead-man, disconnect, mission, and param flows."""

    def __init__(self, handler: AgentProtocolHandler) -> None:
        self.handler = handler
        self.transitions: list[dict[str, object]] = []

    def _record(self, action: str, resp: dict[str, Any]) -> dict[str, Any]:
        lease = resp.get("lease") or self.handler.lease_state()
        self.transitions.append(
            {"action": action, "ok": resp.get("ok"), "state": lease.get("state")}
        )
        return resp

    def assert_read_only_by_default(self, *, now: float = 0.0) -> None:
        """Assert initial state is ``READ_ONLY`` and unleased ``cmd_vel`` is rejected."""
        state = self.handler.lease_state()
        assert state["state"] == "READ_ONLY", f"Expected READ_ONLY, got {state['state']!r}"
        assert state["holder_id"] is None
        resp = self._record(
            "unleased_cmd_vel",
            self.handler.handle_message(
                {"type": "cmd_vel", "operator_id": "intruder", "vx": 0.5, "wz": 0.0}, now=now
            ),
        )
        assert resp["ok"] is False
        assert list(resp["last_cmd_vel"]) == [0.0, 0.0]

    def assert_single_operator_exclusion(self, op1: str, op2: str, *, now: float = 1.0) -> None:
        """Assert only one operator may hold the lease at a time."""
        r1 = self._record(
            "acquire_op1",
            self.handler.handle_message({"type": "acquire_lease", "operator_id": op1}, now=now),
        )
        assert r1["ok"] is True
        r2 = self._record(
            "acquire_op2",
            self.handler.handle_message(
                {"type": "acquire_lease", "operator_id": op2}, now=now + 0.01
            ),
        )
        assert r2["ok"] is False
        r_rel = self._record(
            "release_op1",
            self.handler.handle_message(
                {"type": "release_lease", "operator_id": op1}, now=now + 0.02
            ),
        )
        assert r_rel["ok"] is True
        r3 = self._record(
            "acquire_op2_after",
            self.handler.handle_message(
                {"type": "acquire_lease", "operator_id": op2}, now=now + 0.03
            ),
        )
        assert r3["ok"] is True
        self.handler.handle_message({"type": "release_lease", "operator_id": op2}, now=now + 0.04)

    def assert_deadman_trips(self, op: str, *, start: float = 2.0) -> None:
        """Assert missing heartbeats trip ``SAFE_IDLE`` and zero ``cmd_vel``."""
        assert (
            self.handler.handle_message({"type": "acquire_lease", "operator_id": op}, now=start)[
                "ok"
            ]
            is True
        )
        assert (
            self.handler.handle_message(
                {"type": "cmd_vel", "operator_id": op, "vx": 0.4, "wz": 0.0}, now=start + 0.05
            )["ok"]
            is True
        )
        timeout = float(self.handler.mock.lease.deadman_timeout_s)
        tripped = self.handler.tick_deadman(start + 0.05 + timeout + 0.05)
        assert tripped is True
        assert self.handler.lease_state()["state"] == "SAFE_IDLE"
        assert self.handler.mock.last_cmd_vel == (0.0, 0.0)

    def assert_disconnect_zeros_vel(self, op: str, *, now: float = 3.0) -> None:
        """Assert abrupt WS disconnect revokes active lease and zeros ``cmd_vel``."""
        assert (
            self.handler.handle_message({"type": "acquire_lease", "operator_id": op}, now=now)["ok"]
            is True
        )
        assert (
            self.handler.handle_message(
                {"type": "cmd_vel", "operator_id": op, "vx": 0.6, "wz": 0.1}, now=now + 0.01
            )["ok"]
            is True
        )
        revoked = self.handler.on_operator_disconnect(op, now=now + 0.02)
        assert revoked is True
        assert self.handler.lease_state()["state"] == "SAFE_IDLE"
        assert self.handler.mock.last_cmd_vel == (0.0, 0.0)

    def assert_estop_overrides_lease(self, holder: str, stopper: str, *, now: float = 4.0) -> None:
        """Assert any operator can trigger priority ``E_STOP`` and lock out commands."""
        assert (
            self.handler.handle_message({"type": "acquire_lease", "operator_id": holder}, now=now)[
                "ok"
            ]
            is True
        )
        self.handler.handle_message({"type": "estop", "operator_id": stopper}, now=now + 0.01)
        assert self.handler.lease_state()["state"] == "E_STOP"
        assert self.handler.mock.last_cmd_vel == (0.0, 0.0)
        assert (
            self.handler.handle_message(
                {"type": "acquire_lease", "operator_id": holder}, now=now + 0.02
            )["ok"]
            is False
        )
        assert (
            self.handler.handle_message(
                {"type": "reset_estop", "operator_id": stopper}, now=now + 0.03
            )["ok"]
            is True
        )
        assert self.handler.lease_state()["state"] == "READ_ONLY"

    def assert_cmd_vel_clamped(self, op: str, vx: float, wz: float, *, now: float = 5.0) -> None:
        """Assert out-of-range velocity commands are clamped to configured limits."""
        assert (
            self.handler.handle_message({"type": "acquire_lease", "operator_id": op}, now=now)["ok"]
            is True
        )
        resp = self.handler.handle_message(
            {"type": "cmd_vel", "operator_id": op, "vx": vx, "wz": wz}, now=now + 0.01
        )
        assert abs(resp["last_cmd_vel"][0]) <= self.handler.max_linear_mps
        assert abs(resp["last_cmd_vel"][1]) <= self.handler.max_angular_rps
        self.handler.handle_message({"type": "release_lease", "operator_id": op}, now=now + 0.02)

    def assert_mission_and_param_flow(self, op: str, *, now: float = 6.0) -> None:
        """Assert mission commands and whitelisted parameter bounds work under a lease."""
        assert (
            self.handler.handle_message({"type": "acquire_lease", "operator_id": op}, now=now)["ok"]
            is True
        )
        assert (
            self.handler.handle_message(
                {"type": "mission_command", "operator_id": op, "action": "ARM"}, now=now
            )["mission_state"]
            == "ARMED"
        )
        assert (
            self.handler.handle_message(
                {"type": "mission_command", "operator_id": op, "action": "START"}, now=now
            )["mission_state"]
            == "RUNNING"
        )
        assert (
            self.handler.handle_message(
                {
                    "type": "mission_command",
                    "operator_id": op,
                    "action": "JUMP_TO_STAGE",
                    "stage": "hold",
                },
                now=now,
            )["current_stage"]
            == "hold"
        )
        assert (
            self.handler.handle_message(
                {"type": "set_param", "operator_id": op, "name": "max_speed_mps", "value": 0.8},
                now=now,
            )["ok"]
            is True
        )
        assert (
            self.handler.handle_message(
                {"type": "set_param", "operator_id": op, "name": "max_speed_mps", "value": 99.0},
                now=now,
            )["ok"]
            is False
        )
        assert (
            self.handler.handle_message({"type": "ping", "operator_id": op}, now=now)["type"]
            == "pong"
        )
        self.handler.handle_message({"type": "release_lease", "operator_id": op}, now=now + 0.01)

    def assert_mark_clip_persists(self, label: str = "test_mark", *, now: float = 7.0) -> int:
        """Assert ``mark_clip`` appends an event to the rolling ring buffer."""
        resp = self.handler.handle_message({"type": "mark_clip", "label": label}, now=now)
        assert resp["ok"] is True
        count = int(resp["buffered_events"])
        assert count >= 1
        return count

    def capture_client_forensics(self) -> dict[str, object]:
        """Return JSON-serializable snapshot of transitions, mission state, and lease."""
        return {
            "lease": self.handler.lease_state(),
            "mission_state": self.handler.mission_state,
            "current_stage": self.handler.current_stage,
            "last_cmd_vel": list(self.handler.mock.last_cmd_vel),
            "transitions": list(self.transitions),
        }


__all__ = ["MarionetteClientHelper"]
