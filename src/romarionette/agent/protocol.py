"""Pure-Python control-plane protocol handler for Marionette Agent and Mock-Agent."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from romarionette.agent.mock_agent import MockAgent
from romarionette.agent.ros_gateway import TopicThrottle
from romarionette.core.recorder import RecordedEvent, RollingRingBuffer


def encode_frame(payload: dict[str, Any], *, binary: bool = False) -> bytes | str:
    """Encode a control-plane message as JSON text or binary MessagePack."""
    if not binary:
        return json.dumps(payload, separators=(",", ":"))
    try:
        import msgpack
    except ImportError as exc:
        raise RuntimeError(
            "Install optional dependency: pip install 'romarionette[agent]'"
        ) from exc
    return bytes(msgpack.packb(payload, use_bin_type=True))


def decode_frame(raw: bytes | str) -> dict[str, Any]:
    """Decode a JSON text or binary MessagePack control-plane frame."""
    if isinstance(raw, str):
        data = json.loads(raw)
    else:
        try:
            import msgpack
        except ImportError as exc:
            raise RuntimeError(
                "Install optional dependency: pip install 'romarionette[agent]'"
            ) from exc
        data = msgpack.unpackb(raw, raw=False)
    if not isinstance(data, dict):
        raise TypeError("Control-plane frame must decode to a JSON/MsgPack object.")
    return data


def _clamp(value: float, limit: float) -> float:
    return max(-limit, min(limit, float(value)))


class AgentProtocolHandler:
    """Transport-agnostic control-plane dispatcher shared by HTTP and WebSocket."""

    def __init__(
        self,
        *,
        project: str = "marionette",
        profile: str = "sim",
        config_sha256: str = "",
        deadman_timeout_s: float = 0.2,
        max_linear_mps: float = 1.5,
        max_angular_rps: float = 2.0,
        telemetry_max_hz: float = 10.0,
        bag_events: Sequence[RecordedEvent] = (),
        doctor_checks: Sequence[dict[str, object]] = (),
        gateway: Any | None = None,
        tunable_params: dict[str, tuple[float, float, float]] | None = None,
    ) -> None:
        self.project = project
        self.profile = profile
        self.config_sha256 = config_sha256
        self.max_linear_mps = float(max_linear_mps)
        self.max_angular_rps = float(max_angular_rps)
        self.mock = MockAgent(deadman_timeout_s=deadman_timeout_s)
        self.throttle = TopicThrottle(max_hz=telemetry_max_hz)
        self.ring_buffer = RollingRingBuffer(window_s=10.0)
        self.active_subscribers: int = 0
        self._bag_events: list[RecordedEvent] = list(bag_events)
        self._bag_index: int = 0
        self._doctor_checks: list[dict[str, object]] = list(doctor_checks)
        self.gateway = gateway
        self.mission_state: str = "IDLE"
        self.current_stage: str = "idle"
        self.tunable_params: dict[str, tuple[float, float, float]] = dict(
            tunable_params
            or {
                "max_speed_mps": (0.5, 0.05, 1.5),
                "arrival_tol_m": (0.03, 0.01, 0.25),
            }
        )

    def _zero_gateway(self) -> None:
        self.mock.last_cmd_vel = (0.0, 0.0)
        if self.gateway is not None:
            self.gateway.publish_cmd_vel(0.0, 0.0)

    def tick_deadman(self, now: float) -> bool:
        """Trip dead-man watchdog if expired, zeroing velocity on mock and live gateway."""
        tripped = self.mock.lease.tick(now)
        if tripped:
            self._zero_gateway()
        return tripped

    def on_operator_disconnect(self, operator_id: str | None, *, now: float) -> bool:
        """Immediately revoke lease and zero velocity if the active holder disconnects."""
        if not operator_id:
            return False
        if self.mock.lease.holder_id == operator_id:
            self.mock.lease.holder_id = None
            if self.mock.lease.state != "E_STOP":
                self.mock.lease.state = "SAFE_IDLE"
            self._zero_gateway()
            return True
        self.tick_deadman(now)
        return False

    def lease_state(self) -> dict[str, object]:
        """Return ``ControlLeaseState`` matching ``marionette.types.ts``."""
        lease = self.mock.lease
        return {
            "state": lease.state,
            "holder_id": lease.holder_id,
            "deadman_timeout_s": lease.deadman_timeout_s,
            "last_heartbeat": lease.last_heartbeat,
        }

    def preflight_info(self) -> dict[str, object]:
        """Return config hash and doctor summary for the Client Pre-Flight screen."""
        return {
            "project": self.project,
            "profile": self.profile,
            "config_sha256": self.config_sha256,
            "doctor_checks": list(self._doctor_checks),
        }

    def telemetry(self, sim_time: float) -> dict[str, object]:
        """Return live gateway odom if attached, else bag replay or mock telemetry."""
        if self.gateway is not None:
            odom = self.gateway.latest_odom() or {"x": 0.0, "y": 0.0, "yaw": 0.0}
            return {
                "sim_time": sim_time,
                "state": self.mock.lease.state,
                "holder_id": self.mock.lease.holder_id,
                "mission_state": self.mission_state,
                "last_cmd_vel": list(self.mock.last_cmd_vel),
                "pose": odom,
            }
        if self._bag_events:
            event = self._bag_events[self._bag_index % len(self._bag_events)]
            self._bag_index += 1
            return {
                "sim_time": event.sim_time,
                "state": self.mock.lease.state,
                "holder_id": self.mock.lease.holder_id,
                "pose": dict(event.payload) if isinstance(event.payload, dict) else {},
                "topic": event.topic,
            }
        return self.mock.telemetry_snapshot(sim_time)

    def handle_message(self, msg: dict[str, Any], *, now: float) -> dict[str, Any]:
        """Dispatch a single control-plane message and return its structured response."""
        msg_type = msg.get("type")
        operator_id = str(msg.get("operator_id", ""))

        if msg_type == "acquire_lease":
            ok = self.mock.lease.acquire(operator_id, now)
            return {"ok": ok, "lease": self.lease_state()}
        if msg_type == "release_lease":
            ok = self.mock.lease.release(operator_id)
            return {"ok": ok, "lease": self.lease_state()}
        if msg_type == "heartbeat":
            ok = self.mock.lease.heartbeat(operator_id, now)
            return {"ok": ok, "lease": self.lease_state()}
        if msg_type == "cmd_vel":
            vx = _clamp(float(msg.get("vx", 0.0)), self.max_linear_mps)
            wz = _clamp(float(msg.get("wz", 0.0)), self.max_angular_rps)
            ok = self.mock.send_cmd_vel(operator_id, vx, wz, now)
            if ok and self.gateway is not None:
                self.gateway.publish_cmd_vel(vx, wz)
            elif not ok and self.gateway is not None:
                self.gateway.publish_cmd_vel(0.0, 0.0)
            return {
                "ok": ok,
                "lease": self.lease_state(),
                "last_cmd_vel": list(self.mock.last_cmd_vel),
            }
        if msg_type == "estop":
            self.mock.trigger_estop()
            self._zero_gateway()
            self.mission_state = "ABORTED"
            return {"ok": True, "lease": self.lease_state()}
        if msg_type == "reset_estop":
            self.mock.lease.reset_estop()
            if self.mission_state == "ABORTED":
                self.mission_state = "IDLE"
            return {"ok": True, "lease": self.lease_state()}
        if msg_type == "mission_command":
            if not self.mock.lease.can_command(operator_id, now):
                return {
                    "ok": False,
                    "error": "Lease required for mission_command",
                    "lease": self.lease_state(),
                }
            action = str(msg.get("action", "")).upper()
            stage = msg.get("stage")
            if action == "ARM":
                self.mission_state = "ARMED"
            elif action == "START":
                self.mission_state = "RUNNING"
            elif action == "PAUSE":
                self.mission_state = "PAUSED"
                self._zero_gateway()
            elif action == "ABORT":
                self.mission_state = "ABORTED"
                self._zero_gateway()
            elif action == "JUMP_TO_STAGE" and stage:
                self.current_stage = str(stage)
            else:
                return {"ok": False, "error": f"Invalid mission action: {action!r}"}
            return {
                "ok": True,
                "mission_state": self.mission_state,
                "current_stage": self.current_stage,
                "lease": self.lease_state(),
            }
        if msg_type == "get_params":
            return {
                "ok": True,
                "params": {
                    k: {"value": v[0], "min": v[1], "max": v[2]}
                    for k, v in self.tunable_params.items()
                },
            }
        if msg_type == "set_param":
            if not self.mock.lease.can_command(operator_id, now):
                return {
                    "ok": False,
                    "error": "Lease required for set_param",
                    "lease": self.lease_state(),
                }
            name = str(msg.get("name", ""))
            if name not in self.tunable_params:
                return {"ok": False, "error": f"Unknown tunable param: {name!r}"}
            _cur, lo, hi = self.tunable_params[name]
            val = float(msg.get("value", _cur))
            if val < lo or val > hi:
                return {
                    "ok": False,
                    "error": f"Value {val} out of bounds [{lo}, {hi}] for {name!r}",
                }
            self.tunable_params[name] = (val, lo, hi)
            return {"ok": True, "name": name, "value": val}
        if msg_type == "ping":
            return {"ok": True, "type": "pong", "server_time": now}
        if msg_type == "mark_clip":
            label = str(msg.get("label", "client_mark"))
            metadata = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else None
            self.ring_buffer.mark(now, label, metadata=metadata)
            return {"ok": True, "buffered_events": len(self.ring_buffer.events())}
        if msg_type == "preflight":
            return {"ok": True, "preflight": self.preflight_info()}
        if msg_type == "get_telemetry":
            return {"ok": True, "telemetry": self.telemetry(now)}
        return {"ok": False, "error": f"Unknown message type: {msg_type!r}"}


__all__ = ["AgentProtocolHandler", "decode_frame", "encode_frame"]
