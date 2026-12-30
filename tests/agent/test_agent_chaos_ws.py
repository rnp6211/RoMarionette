"""TDD tests for AgentLinkChaosConfig, ChaosAgentTransport, FastAPI WS chaos, and CLI flags."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from romarionette.agent.protocol import AgentProtocolHandler
from romarionette.agent.safety import SafetyState
from romarionette.core.sim.chaos import (
    AgentLinkChaosConfig,
    ChaosAgentTransport,
    ChaosEngine,
    SimWindow,
)


@pytest.fixture(autouse=True, scope="module")
def _restore_optional_sys_modules() -> Iterator[None]:
    """Keep optional agent deps out of ``sys.modules`` for downstream lazy-import tests."""
    optional_roots = ("fastapi", "msgpack", "qrcode")
    preloaded = {root for root in optional_roots if root in sys.modules}
    yield
    for root in optional_roots:
        if root in preloaded:
            continue
        for mod_name in [
            name for name in sys.modules if name == root or name.startswith(f"{root}.")
        ]:
            sys.modules.pop(mod_name, None)


def test_inprocess_agent_disconnect_triggers_safe_idle_and_recovers() -> None:
    """Disconnect window revokes active lease to SAFE_IDLE, zeros cmd_vel, and permits recovery."""
    handler = AgentProtocolHandler(deadman_timeout_s=0.2)
    engine = ChaosEngine(seed=42, epoch_s=0.0)
    cfg = AgentLinkChaosConfig(disconnect_windows=(SimWindow(1.0, 2.0),))
    transport = ChaosAgentTransport(handler, cfg, engine=engine)

    # Before disconnect window: acquire lease and send velocity command.
    acq = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=0.5)
    assert len(acq) == 1
    assert acq[0]["ok"] is True
    assert acq[0]["lease"]["state"] == SafetyState.LEASED

    cmd_ok = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.6, "wz": 0.1},
        now=0.6,
    )
    assert len(cmd_ok) == 1
    assert cmd_ok[0]["ok"] is True
    assert handler.mock.last_cmd_vel == (0.6, 0.1)

    # Inside disconnect window: frame triggers disconnect, SAFE_IDLE, and zeroed cmd_vel.
    dropped = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.8, "wz": -0.2},
        now=1.5,
    )
    assert dropped == []
    assert handler.mock.lease.state == SafetyState.SAFE_IDLE
    assert handler.mock.lease.holder_id is None
    assert handler.mock.last_cmd_vel == (0.0, 0.0)
    assert engine.stats.counts["agent_disconnected"] == 1
    assert any(evt.action == "disconnect" for evt in engine.events)

    # After disconnect window: old command is denied until operator re-acquires lease.
    after_denied = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.4, "wz": 0.0},
        now=2.5,
    )
    assert len(after_denied) == 1
    assert after_denied[0]["ok"] is False
    assert after_denied[0]["lease"]["state"] == SafetyState.SAFE_IDLE

    recovered = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=2.6)
    assert len(recovered) == 1
    assert recovered[0]["ok"] is True
    assert recovered[0]["lease"]["state"] == SafetyState.LEASED


def test_inprocess_heartbeat_drop_trips_deadman() -> None:
    """Dropping all heartbeats causes dead-man watchdog to trip to SAFE_IDLE."""
    handler = AgentProtocolHandler(deadman_timeout_s=0.2)
    engine = ChaosEngine(seed=7, epoch_s=0.0)
    cfg = AgentLinkChaosConfig(heartbeat_drop_rate=1.0)
    transport = ChaosAgentTransport(handler, cfg, engine=engine)

    acq = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=0.0)
    assert len(acq) == 1
    assert acq[0]["ok"] is True

    cmd_before = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.0},
        now=0.1,
    )
    assert len(cmd_before) == 1
    assert cmd_before[0]["ok"] is True

    # Heartbeats at 0.15s and 0.25s are dropped, so last_heartbeat remains 0.0s.
    assert transport.send({"type": "heartbeat", "operator_id": "op1"}, now=0.15) == []
    assert transport.send({"type": "heartbeat", "operator_id": "op1"}, now=0.25) == []
    assert engine.stats.counts["agent_dropped"] == 2
    assert sum(1 for evt in engine.events if evt.action == "drop") == 2

    # Past 0.2s dead-man timeout from 0.0s, command trips SAFE_IDLE and zeros velocity.
    expired = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.0},
        now=0.25,
    )
    assert len(expired) == 1
    assert expired[0]["ok"] is False
    assert expired[0]["lease"]["state"] == SafetyState.SAFE_IDLE
    assert expired[0]["last_cmd_vel"] == [0.0, 0.0]


def test_inprocess_duplicate_message_delivery() -> None:
    """duplicate_rate=1.0 delivers each accepted frame twice and increments agent_duplicated."""
    handler = AgentProtocolHandler(deadman_timeout_s=0.2)
    engine = ChaosEngine(seed=99, epoch_s=0.0)
    cfg = AgentLinkChaosConfig(duplicate_rate=1.0)
    transport = ChaosAgentTransport(handler, cfg, engine=engine)

    acq = transport.send({"type": "acquire_lease", "operator_id": "op1"}, now=0.0)
    assert len(acq) == 2
    assert all(resp["ok"] is True for resp in acq)
    assert all(resp["lease"]["holder_id"] == "op1" for resp in acq)

    cmds = transport.send(
        {"type": "cmd_vel", "operator_id": "op1", "vx": 0.3, "wz": 0.2},
        now=0.05,
    )
    assert len(cmds) == 2
    assert all(resp["ok"] is True for resp in cmds)
    assert all(resp["last_cmd_vel"] == [0.3, 0.2] for resp in cmds)
    assert engine.stats.counts["agent_duplicated"] == 2
    assert sum(1 for evt in engine.events if evt.action == "duplicate") == 2


def test_live_fastapi_ws_chaos_disconnect_and_reconnect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live FastAPI TestClient WebSocket enforces chaos disconnect (1011) and reconnects."""
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from romarionette.agent.server import create_agent_app

    clock = {"t": 100.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])

    chaos_cfg = AgentLinkChaosConfig(disconnect_windows=(SimWindow(1.0, 2.0, relative=True),))
    app = create_agent_app(tmp_path, profile="mock", chaos_config=chaos_cfg)

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "acquire_lease", "operator_id": "op1"}))
            acq = json.loads(ws.receive_text())
            assert acq["ok"] is True
            assert acq["lease"]["state"] == SafetyState.LEASED

            # Advance monotonic clock into disconnect window [1.0, 2.0] relative to epoch 100.0.
            clock["t"] = 101.5
            ws.send_text(
                json.dumps({"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.0})
            )
            with pytest.raises(WebSocketDisconnect) as exc_info:
                ws.receive_text()
            assert exc_info.value.code == 1011
            assert exc_info.value.reason == "chaos_disconnect"

        assert client.get("/health").json()["state"] == SafetyState.SAFE_IDLE

        # Advance past disconnect window and reconnect cleanly.
        clock["t"] = 102.5
        with client.websocket_connect("/ws") as ws2:
            ws2.send_text(json.dumps({"type": "acquire_lease", "operator_id": "op1"}))
            acq2 = json.loads(ws2.receive_text())
            assert acq2["ok"] is True
            assert acq2["lease"]["state"] == SafetyState.LEASED


def test_live_fastapi_asgi_ws_chaos_drop_disconnect_and_reconnect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct ASGI test of create_agent_app /ws chaos drop, 1011 disconnect, and reconnect."""
    pytest.importorskip("fastapi")
    anyio = pytest.importorskip("anyio")

    from romarionette.agent.server import create_agent_app

    clock = {"t": 50.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])

    chaos_cfg = AgentLinkChaosConfig(
        disconnect_windows=(SimWindow(1.0, 2.0, relative=True),),
        heartbeat_drop_rate=1.0,
    )
    app = create_agent_app(tmp_path, profile="mock", chaos_config=chaos_cfg)

    async def _run_ws_session(
        messages: list[dict[str, Any]], advance_after_first: float | None = None
    ) -> list[dict[str, Any]]:
        inbox: list[dict[str, Any]] = [{"type": "websocket.connect"}]
        for msg in messages:
            inbox.append({"type": "websocket.receive", "text": json.dumps(msg)})
        inbox.append({"type": "websocket.disconnect", "code": 1000})

        sent: list[dict[str, Any]] = []
        idx = 0

        async def _receive() -> dict[str, Any]:
            nonlocal idx
            if idx == 2 and advance_after_first is not None:
                clock["t"] = advance_after_first
            item = inbox[idx]
            idx += 1
            return item

        async def _send(event: dict[str, Any]) -> None:
            sent.append(event)

        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "path": "/ws",
            "raw_path": b"/ws",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
            "subprotocols": [],
        }
        await app(scope, _receive, _send)
        return sent

    # Session 1: acquire at t=50.0, heartbeat dropped silently, then cmd_vel at t=51.5 triggers 1011 close.
    sent_1 = anyio.run(
        _run_ws_session,
        [
            {"type": "acquire_lease", "operator_id": "op1"},
            {"type": "heartbeat", "operator_id": "op1"},
            {"type": "cmd_vel", "operator_id": "op1", "vx": 0.5, "wz": 0.0},
        ],
        51.5,
    )
    accept_evts = [e for e in sent_1 if e["type"] == "websocket.accept"]
    text_evts = [json.loads(e["text"]) for e in sent_1 if e["type"] == "websocket.send"]
    close_evts = [e for e in sent_1 if e["type"] == "websocket.close"]

    assert len(accept_evts) == 1
    # Only acquire_lease got a reply; heartbeat was silently dropped; cmd_vel triggered disconnect.
    assert len(text_evts) == 1
    assert text_evts[0]["ok"] is True
    assert len(close_evts) == 1
    assert close_evts[0]["code"] == 1011
    assert close_evts[0]["reason"] == "chaos_disconnect"

    # Session 2: past disconnect window at t=52.5, operator can reconnect and re-acquire lease.
    clock["t"] = 52.5
    sent_2 = anyio.run(_run_ws_session, [{"type": "acquire_lease", "operator_id": "op1"}])
    text_evts_2 = [json.loads(e["text"]) for e in sent_2 if e["type"] == "websocket.send"]
    assert len(text_evts_2) == 1
    assert text_evts_2[0]["ok"] is True
    assert text_evts_2[0]["lease"]["state"] == SafetyState.LEASED


@pytest.mark.parametrize(
    "kwargs",
    [
        {"drop_rate": -0.1},
        {"drop_rate": 1.1},
        {"drop_rate": float("nan")},
        {"heartbeat_drop_rate": -0.01},
        {"heartbeat_drop_rate": 1.01},
        {"heartbeat_drop_rate": float("inf")},
        {"duplicate_rate": -0.5},
        {"duplicate_rate": 1.5},
        {"duplicate_rate": float("nan")},
        {"delay_ms": -1.0},
        {"delay_ms": float("nan")},
        {"delay_ms": float("inf")},
        {"delay_ms": float("-inf")},
    ],
)
def test_agent_link_chaos_validation_errors(kwargs: dict[str, float]) -> None:
    """Invalid AgentLinkChaosConfig probabilities or negative/non-finite delay raise ValueError."""
    with pytest.raises(ValueError):
        AgentLinkChaosConfig(**kwargs)


def test_cli_agent_accepts_chaos_and_chaos_seed_options(tmp_path: Path) -> None:
    """`romarionette agent --chaos ... --chaos-seed ...` wires chaos_config and validates profiles."""
    from romarionette.cli.main import app as cli_app

    (tmp_path / "marionette.yaml").write_text(
        """version: 1
project: chaos_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
""",
        encoding="utf-8",
    )

    with (
        patch("romarionette.cli.agent.create_agent_app") as mock_create,
        patch("romarionette.cli.agent.serve_agent"),
    ):
        result = CliRunner().invoke(
            cli_app,
            [
                "agent",
                "--path",
                str(tmp_path),
                "--chaos",
                '{"drop_rate": 0.25, "heartbeat_drop_rate": 0.5}',
                "--chaos-seed",
                "123",
            ],
        )
    assert result.exit_code == 0, result.output
    chaos_cfg = mock_create.call_args.kwargs["chaos_config"]
    assert isinstance(chaos_cfg, AgentLinkChaosConfig)
    assert chaos_cfg.drop_rate == 0.25
    assert chaos_cfg.heartbeat_drop_rate == 0.5
    assert chaos_cfg.seed == 123

    bad_result = CliRunner().invoke(
        cli_app,
        ["agent", "--path", str(tmp_path), "--chaos", "unknown_profile"],
    )
    assert bad_result.exit_code != 0
