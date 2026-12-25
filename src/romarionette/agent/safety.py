"""Safety state machine and single-operator dead-man's switch control lease."""

from dataclasses import dataclass
from enum import Enum


class SafetyState(str, Enum):
    """Operational safety states for the on-robot control lease."""

    READ_ONLY = "READ_ONLY"
    LEASED = "LEASED"
    SAFE_IDLE = "SAFE_IDLE"
    E_STOP = "E_STOP"

    def __str__(self) -> str:
        return self.value


@dataclass(slots=True)
class ControlLease:
    """Single-operator control lease with dead-man's switch and E-stop priority."""

    holder_id: str | None = None
    last_heartbeat: float = 0.0
    deadman_timeout_s: float = 0.2
    state: SafetyState | str = SafetyState.READ_ONLY

    def __post_init__(self) -> None:
        if self.deadman_timeout_s < 0:
            raise ValueError("deadman_timeout_s must be non-negative.")
        self.state = SafetyState(self.state)

    def acquire(self, operator_id: str, now: float) -> bool:
        """Grant the lease if not in E-stop and unheld, held by caller, or expired."""
        if not operator_id or not operator_id.strip():
            return False

        self.tick(now)

        if self.state == SafetyState.E_STOP:
            return False

        if self.holder_id is None or self.holder_id == operator_id:
            self.holder_id = operator_id
            self.last_heartbeat = now
            self.state = SafetyState.LEASED
            return True

        return False

    def release(self, operator_id: str) -> bool:
        """Release an active lease held by ``operator_id`` back to ``READ_ONLY``."""
        if self.state == SafetyState.E_STOP:
            return False

        if self.state == SafetyState.LEASED and self.holder_id == operator_id:
            self.holder_id = None
            self.state = SafetyState.READ_ONLY
            return True

        return False

    def heartbeat(self, operator_id: str, now: float) -> bool:
        """Refresh ``last_heartbeat`` for the active holder when not in E-stop."""
        if self.state != SafetyState.LEASED or self.holder_id != operator_id:
            return False

        self.last_heartbeat = now
        return True

    def tick(self, now: float) -> bool:
        """Trip dead-man's switch to ``SAFE_IDLE`` if leased and heartbeat expired."""
        if (
            self.state == SafetyState.LEASED
            and (now - self.last_heartbeat) > self.deadman_timeout_s
        ):
            self.holder_id = None
            self.state = SafetyState.SAFE_IDLE
            return True

        return False

    def estop(self) -> None:
        """Immediately revoke any active lease and transition to ``E_STOP``."""
        self.holder_id = None
        self.state = SafetyState.E_STOP

    def reset_estop(self) -> None:
        """Transition from ``E_STOP`` back to ``READ_ONLY``."""
        if self.state == SafetyState.E_STOP:
            self.holder_id = None
            self.state = SafetyState.READ_ONLY

    def can_command(self, operator_id: str, now: float) -> bool:
        """Evaluate dead-man timeout at ``now`` and check if ``operator_id`` holds the lease."""
        self.tick(now)
        return self.state == SafetyState.LEASED and self.holder_id == operator_id
