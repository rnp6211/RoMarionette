"""Deterministic mock robot agent for local client and safety verification."""

import math

from romarionette.agent.safety import ControlLease


class MockAgent:
    """In-memory mock robot agent enforcing single-operator control leases."""

    def __init__(self, *, deadman_timeout_s: float = 0.2) -> None:
        self.lease = ControlLease(deadman_timeout_s=deadman_timeout_s)
        self.last_cmd_vel: tuple[float, float] = (0.0, 0.0)

    def telemetry_snapshot(self, sim_time: float) -> dict[str, object]:
        """Return deterministic telemetry state and circular pose at ``sim_time``."""
        return {
            "sim_time": sim_time,
            "state": self.lease.state,
            "holder_id": self.lease.holder_id,
            "pose": {
                "x": round(math.cos(sim_time), 4),
                "y": round(math.sin(sim_time), 4),
                "yaw": round(sim_time, 4),
            },
        }

    def send_cmd_vel(self, operator_id: str, vx: float, wz: float, now: float) -> bool:
        """Accept ``(vx, wz)`` only when ``operator_id`` holds a valid lease at ``now``."""
        if self.lease.can_command(operator_id, now):
            self.last_cmd_vel = (float(vx), float(wz))
            return True
        self.last_cmd_vel = (0.0, 0.0)
        return False

    def trigger_estop(self) -> None:
        """Immediately latch E-stop on the lease and zero commanded velocity."""
        self.lease.estop()
        self.last_cmd_vel = (0.0, 0.0)
