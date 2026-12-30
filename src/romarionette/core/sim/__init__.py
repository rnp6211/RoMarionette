"""Simulation bridges, offline/ROS backends, chaos sessions, and test helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from romarionette.core.sim.backends import FakeSimBackend, SimBackend
    from romarionette.core.sim.chaos_session import ChaosSession
    from romarionette.core.sim.sessions import (
        AttachedSimSession,
        ManagedSimSession,
        MarionetteBagHelper,
    )
    from romarionette.core.sim.sim_helper import MarionetteSimHelper

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "SimBackend": ("romarionette.core.sim.backends", "SimBackend"),
    "FakeSimBackend": ("romarionette.core.sim.backends", "FakeSimBackend"),
    "ChaosSession": ("romarionette.core.sim.chaos_session", "ChaosSession"),
    "MarionetteSimHelper": ("romarionette.core.sim.sim_helper", "MarionetteSimHelper"),
    "MarionetteBagHelper": ("romarionette.core.sim.sessions", "MarionetteBagHelper"),
    "ManagedSimSession": ("romarionette.core.sim.sessions", "ManagedSimSession"),
    "AttachedSimSession": ("romarionette.core.sim.sessions", "AttachedSimSession"),
}


def __getattr__(name: str) -> Any:
    spec = _LAZY_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = spec
    import importlib

    module = importlib.import_module(module_name)
    return getattr(module, attr_name)


__all__ = [
    "AttachedSimSession",
    "ChaosSession",
    "FakeSimBackend",
    "ManagedSimSession",
    "MarionetteBagHelper",
    "MarionetteSimHelper",
    "SimBackend",
]
