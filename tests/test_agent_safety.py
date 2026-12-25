"""Unit tests for the agent safety state machine and ControlLease dead-man's switch."""

import pytest

from romarionette.agent import ControlLease, SafetyState


def test_initial_state_and_validation() -> None:
    lease = ControlLease()
    assert lease.holder_id is None
    assert lease.last_heartbeat == 0.0
    assert lease.deadman_timeout_s == 0.2
    assert lease.state == SafetyState.READ_ONLY
    assert lease.state == "READ_ONLY"
    assert str(lease.state) == "READ_ONLY"

    with pytest.raises(ValueError, match="deadman_timeout_s"):
        ControlLease(deadman_timeout_s=-0.1)


def test_single_operator_exclusivity_and_release() -> None:
    lease = ControlLease(deadman_timeout_s=0.2)

    assert lease.acquire("", 1.0) is False
    assert lease.acquire("   ", 1.0) is False
    assert lease.state == SafetyState.READ_ONLY

    assert lease.acquire("op-1", 1.0) is True
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"
    assert lease.last_heartbeat == 1.0

    # Different operator cannot steal an active, non-expired lease.
    assert lease.acquire("op-2", 1.1) is False
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"
    assert lease.last_heartbeat == 1.0

    # Same operator re-acquiring refreshes heartbeat.
    assert lease.acquire("op-1", 1.15) is True
    assert lease.last_heartbeat == 1.15

    # Non-holder cannot release the lease.
    assert lease.release("op-2") is False
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"

    # Active holder releases cleanly back to READ_ONLY, allowing op-2 to acquire.
    assert lease.release("op-1") is True
    assert lease.state == SafetyState.READ_ONLY
    assert lease.holder_id is None
    assert lease.release("op-1") is False

    assert lease.acquire("op-2", 1.2) is True
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-2"


def test_heartbeat_renewal_keeps_lease_alive_and_rejects_non_holders() -> None:
    lease = ControlLease(deadman_timeout_s=0.2)

    assert lease.heartbeat("op-1", 0.5) is False

    assert lease.acquire("op-1", 1.0) is True
    assert lease.heartbeat("op-2", 1.1) is False
    assert lease.last_heartbeat == 1.0

    assert lease.heartbeat("op-1", 1.15) is True
    assert lease.last_heartbeat == 1.15
    assert lease.tick(1.30) is False
    assert lease.state == SafetyState.LEASED

    assert lease.heartbeat("op-1", 1.30) is True
    assert lease.last_heartbeat == 1.30
    assert lease.tick(1.45) is False
    assert lease.can_command("op-1", 1.45) is True


def test_deadman_timeout_trips_to_safe_idle_and_allows_reacquire() -> None:
    lease = ControlLease(deadman_timeout_s=0.2)
    assert lease.acquire("op-1", 10.0) is True

    # Exact boundary does not trip (> deadman_timeout_s required).
    assert lease.tick(10.2) is False
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"

    # Exceeding dead-man timeout clears holder and transitions to SAFE_IDLE.
    assert lease.tick(10.2001) is True
    assert lease.state == SafetyState.SAFE_IDLE
    assert lease.holder_id is None

    # Subsequent ticks and heartbeats in SAFE_IDLE return False.
    assert lease.tick(10.5) is False
    assert lease.heartbeat("op-1", 10.5) is False

    # A new operator can acquire after SAFE_IDLE, or directly when an old lease expired.
    assert lease.acquire("op-2", 11.0) is True
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-2"

    # Direct takeover by op-1 without an explicit tick() call once op-2 expires.
    assert lease.acquire("op-1", 11.25) is True
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"
    assert lease.last_heartbeat == 11.25


def test_estop_priority_and_reset_estop() -> None:
    lease = ControlLease(deadman_timeout_s=0.2)
    assert lease.acquire("op-1", 1.0) is True

    lease.estop()
    assert lease.state == SafetyState.E_STOP
    assert lease.holder_id is None

    # All lease operations are blocked while in E_STOP.
    assert lease.acquire("op-1", 1.05) is False
    assert lease.acquire("op-2", 2.0) is False
    assert lease.heartbeat("op-1", 1.05) is False
    assert lease.release("op-1") is False
    assert lease.tick(2.0) is False
    assert lease.can_command("op-1", 1.05) is False
    assert lease.state == SafetyState.E_STOP

    # reset_estop restores READ_ONLY and permits fresh lease acquisition.
    lease.reset_estop()
    assert lease.state == SafetyState.READ_ONLY
    assert lease.holder_id is None
    assert lease.acquire("op-2", 2.1) is True
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-2"

    # reset_estop does not clobber an active non-E_STOP state.
    lease.reset_estop()
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-2"


def test_can_command_runs_tick_and_enforces_holder() -> None:
    lease = ControlLease(deadman_timeout_s=0.2)

    assert lease.can_command("op-1", 0.0) is False

    assert lease.acquire("op-1", 5.0) is True
    assert lease.can_command("op-1", 5.1) is True
    assert lease.can_command("op-2", 5.1) is False
    assert lease.state == SafetyState.LEASED
    assert lease.holder_id == "op-1"

    # Calling can_command past timeout triggers dead-man trip to SAFE_IDLE.
    assert lease.can_command("op-1", 5.25) is False
    assert lease.state == SafetyState.SAFE_IDLE
    assert lease.holder_id is None
