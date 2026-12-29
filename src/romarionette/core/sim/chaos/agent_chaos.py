"""Deterministic Robot-Agent <-> GCS WebSocket link chaos configuration and transport."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.network import (
    _validate_non_negative_finite,
    _validate_probability,
)

if TYPE_CHECKING:
    from romarionette.agent.protocol import AgentProtocolHandler


@dataclass(frozen=True, slots=True)
class AgentLinkChaosConfig:
    """Configuration for deterministic Robot-Agent <-> GCS WebSocket link chaos."""

    disconnect_windows: tuple[SimWindow, ...] = ()
    drop_rate: float = 0.0
    heartbeat_drop_rate: float = 0.0
    delay_ms: float = 0.0
    duplicate_rate: float = 0.0
    seed: int = 42

    def __post_init__(self) -> None:
        for name in ("drop_rate", "heartbeat_drop_rate", "duplicate_rate"):
            _validate_probability(name, getattr(self, name))
        _validate_non_negative_finite("delay_ms", self.delay_ms)


def should_drop_ws_frame(
    config: AgentLinkChaosConfig,
    rng: random.Random,
    sim_time_s: float,
    epoch_s: float,
    msg_type: str,
) -> tuple[bool, bool]:
    """Evaluate WS frame chaos policy, returning ``(disconnect_now, drop_msg)``."""
    if any(w.is_active(sim_time_s, epoch_s) for w in config.disconnect_windows):
        return (True, True)
    if (
        msg_type == "heartbeat"
        and config.heartbeat_drop_rate > 0.0
        and rng.random() < config.heartbeat_drop_rate
    ):
        return (False, True)
    if config.drop_rate > 0.0 and rng.random() < config.drop_rate:
        return (False, True)
    return (False, False)


class ChaosAgentTransport:
    """In-process deterministic chaos wrapper around ``AgentProtocolHandler``."""

    def __init__(
        self,
        handler: AgentProtocolHandler,
        config: AgentLinkChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "agent_link",
    ) -> None:
        self.handler = handler
        self.config = config
        self.engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self.fault_id = fault_id
        self._rng = self.engine.rng(fault_id)

    def send(self, msg: dict[str, Any], *, now: float) -> list[dict[str, Any]]:
        """Deliver ``msg`` through the chaos link, returning 0, 1, or 2 responses."""
        msg_type = str(msg.get("type", ""))
        disconnect_now, drop_msg = should_drop_ws_frame(
            self.config,
            self._rng,
            now,
            self.engine.epoch_s,
            msg_type,
        )
        if disconnect_now:
            operator_id = msg.get("operator_id") or self.handler.mock.lease.holder_id
            if operator_id:
                self.handler.on_operator_disconnect(str(operator_id), now=now)
            self.engine.record(
                now, "agent_link", self.fault_id, "disconnect", {"msg_type": msg_type}
            )
            self.engine.bump("agent_disconnected")
            return []

        if drop_msg:
            self.engine.record(now, "agent_link", self.fault_id, "drop", {"msg_type": msg_type})
            self.engine.bump("agent_dropped")
            return []

        resp = self.handler.handle_message(msg, now=now)
        if self.config.duplicate_rate > 0.0 and self._rng.random() < self.config.duplicate_rate:
            resp2 = self.handler.handle_message(msg, now=now)
            self.engine.bump("agent_duplicated")
            self.engine.record(
                now, "agent_link", self.fault_id, "duplicate", {"msg_type": msg_type}
            )
            return [resp, resp2]
        return [resp]


def resolve_agent_chaos_config(
    chaos: str | None,
    *,
    seed: int | None = None,
    workspace_config: Any | None = None,
) -> AgentLinkChaosConfig | None:
    """Resolve an optional CLI ``--chaos`` JSON spec or profile name to ``AgentLinkChaosConfig``."""
    if chaos is None:
        return None

    raw_spec: Any = None
    stripped = chaos.strip()
    if stripped.startswith("{"):
        try:
            raw_spec = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid --chaos JSON: {exc}") from exc
        if not isinstance(raw_spec, dict):
            raise ValueError("--chaos JSON must decode to an object.")
    else:
        profiles = getattr(workspace_config, "chaos", None)
        if isinstance(profiles, dict) and chaos in profiles:
            raw_spec = profiles[chaos]
        elif profiles is not None and hasattr(profiles, chaos):
            raw_spec = getattr(profiles, chaos)
        else:
            raise ValueError(f"Unknown chaos profile: {chaos!r}")

    if isinstance(raw_spec, AgentLinkChaosConfig):
        if seed is None:
            return raw_spec
        return AgentLinkChaosConfig(
            disconnect_windows=raw_spec.disconnect_windows,
            drop_rate=raw_spec.drop_rate,
            heartbeat_drop_rate=raw_spec.heartbeat_drop_rate,
            delay_ms=raw_spec.delay_ms,
            duplicate_rate=raw_spec.duplicate_rate,
            seed=seed,
        )

    if not isinstance(raw_spec, dict):
        raise TypeError(f"Chaos profile {chaos!r} must be a mapping.")

    data = dict(raw_spec)
    if "disconnect_windows" in data and data["disconnect_windows"] is not None:
        windows: list[SimWindow] = []
        for item in data["disconnect_windows"]:
            if isinstance(item, SimWindow):
                windows.append(item)
            elif isinstance(item, dict):
                windows.append(SimWindow(**item))
            else:
                windows.append(SimWindow(*item))
        data["disconnect_windows"] = tuple(windows)
    if seed is not None:
        data["seed"] = seed
    return AgentLinkChaosConfig(**data)
