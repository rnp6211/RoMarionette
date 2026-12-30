"""Client-robot reconnect recovery tests under deterministic AgentLinkChaos."""

from __future__ import annotations

from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.core.sim.chaos import (
    AgentLinkChaosConfig,
    ChaosAgentTransport,
    ChaosEngine,
    SimWindow,
)
from romarionette.pytest_plugin.markers import marionette_chaos


def _run_disconnect_scenario(seed: int) -> tuple[list[str], dict[str, int]]:
    handler = AgentProtocolHandler(deadman_timeout_s=0.3)
    engine = ChaosEngine(seed=seed)
    transport = ChaosAgentTransport(
        handler,
        AgentLinkChaosConfig(
            disconnect_windows=(SimWindow(1.0, 2.0),),
            heartbeat_drop_rate=0.0,
            duplicate_rate=0.0,
            seed=seed,
        ),
        engine=engine,
    )

    acq = transport.send({"type": "acquire_lease", "operator_id": "py_client"}, now=0.0)
    assert len(acq) == 1 and acq[0]["ok"] is True
    drive = transport.send(
        {"type": "cmd_vel", "operator_id": "py_client", "vx": 0.35, "wz": 0.0},
        now=0.1,
    )
    assert len(drive) == 1 and drive[0]["ok"] is True
    assert handler.mock.last_cmd_vel == (0.35, 0.0)

    # Disconnect window forces immediate lease revocation and zero velocity.
    assert transport.send({"type": "heartbeat", "operator_id": "py_client"}, now=1.2) == []
    assert handler.mock.lease.holder_id is None
    assert handler.mock.lease.state == "SAFE_IDLE"
    assert handler.mock.last_cmd_vel == (0.0, 0.0)

    # Commands after reconnect fail until the client explicitly re-acquires the lease.
    stale_cmd = transport.send(
        {"type": "cmd_vel", "operator_id": "py_client", "vx": 0.25, "wz": 0.0},
        now=2.2,
    )
    assert len(stale_cmd) == 1 and stale_cmd[0]["ok"] is False
    assert handler.mock.last_cmd_vel == (0.0, 0.0)

    reacq = transport.send({"type": "acquire_lease", "operator_id": "py_client"}, now=2.3)
    assert len(reacq) == 1 and reacq[0]["ok"] is True
    recovered = transport.send(
        {"type": "cmd_vel", "operator_id": "py_client", "vx": 0.25, "wz": 0.0},
        now=2.4,
    )
    assert len(recovered) == 1 and recovered[0]["ok"] is True
    assert handler.mock.last_cmd_vel == (0.25, 0.0)

    return [ev.action for ev in engine.events], dict(engine.stats.counts)


@marionette_chaos
def test_client_recovers_after_agent_disconnect_window() -> None:
    actions_a, counts_a = _run_disconnect_scenario(seed=42)
    actions_b, counts_b = _run_disconnect_scenario(seed=42)
    assert actions_a == actions_b
    assert counts_a == counts_b
    assert counts_a["agent_disconnected"] == 1


@marionette_chaos
def test_client_deadman_trips_on_heartbeat_drops_and_recovers() -> None:
    handler = AgentProtocolHandler(deadman_timeout_s=0.2)
    engine = ChaosEngine(seed=7)
    drop_transport = ChaosAgentTransport(
        handler,
        AgentLinkChaosConfig(heartbeat_drop_rate=1.0, seed=7),
        engine=engine,
    )

    acq = drop_transport.send({"type": "acquire_lease", "operator_id": "py_client"}, now=0.0)
    assert len(acq) == 1 and acq[0]["ok"] is True
    assert (
        drop_transport.send(
            {"type": "cmd_vel", "operator_id": "py_client", "vx": 0.4, "wz": 0.0},
            now=0.05,
        )[0]["ok"]
        is True
    )
    assert drop_transport.send({"type": "heartbeat", "operator_id": "py_client"}, now=0.1) == []
    assert handler.tick_deadman(now=0.3) is True
    assert handler.mock.lease.state == "SAFE_IDLE"
    assert handler.mock.last_cmd_vel == (0.0, 0.0)

    clean_transport = ChaosAgentTransport(
        handler,
        AgentLinkChaosConfig(heartbeat_drop_rate=0.0, seed=7),
        engine=engine,
    )
    reacq = clean_transport.send({"type": "acquire_lease", "operator_id": "py_client"}, now=0.4)
    assert len(reacq) == 1 and reacq[0]["ok"] is True
    hb = clean_transport.send({"type": "heartbeat", "operator_id": "py_client"}, now=0.45)
    assert len(hb) == 1 and hb[0]["ok"] is True
    assert engine.stats.counts["agent_dropped"] == 1
