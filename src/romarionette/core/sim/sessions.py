"""Bag replay helper and managed/attached simulation session context managers."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from types import TracebackType
from typing import Any

from romarionette.core.artifacts.recorder import MARKER_TOPIC, RecordedEvent
from romarionette.core.sim.backends import (
    _DEFAULT_SHUTDOWN_TIMEOUT_S,
    _validate_domain_id,
    _validate_non_negative_finite,
)


class MarionetteBagHelper:
    """In-memory event bag inspector for filtering topics, markers, and sim duration."""

    def __init__(self, events: Sequence[RecordedEvent] = ()) -> None:
        self._events: list[RecordedEvent] = list(events)

    def events(self) -> list[RecordedEvent]:
        """Return a snapshot copy of all recorded events."""
        return list(self._events)

    def filter_topic(self, topic: str) -> list[RecordedEvent]:
        """Return events matching ``topic`` in recorded order."""
        return [event for event in self._events if event.topic == topic]

    def markers(self) -> list[RecordedEvent]:
        """Return all ``/marionette/marker`` events."""
        return self.filter_topic(MARKER_TOPIC)

    def sim_duration_s(self) -> float:
        """Return ``max(sim_time) - min(sim_time)`` across events, or ``0.0`` if empty."""
        if not self._events:
            return 0.0
        times = [event.sim_time for event in self._events]
        return max(times) - min(times)


class ManagedSimSession:
    """Context manager owning a launched simulation process with ``ROS_DOMAIN_ID`` isolation."""

    def __init__(
        self,
        launch_cmd: list[str],
        domain_id: int,
        *,
        popen_factory: Callable[..., Any] = subprocess.Popen,
        shutdown_timeout_s: float = _DEFAULT_SHUTDOWN_TIMEOUT_S,
    ) -> None:
        if not launch_cmd:
            raise ValueError("launch_cmd must be a non-empty command list.")
        self.launch_cmd: list[str] = list(launch_cmd)
        self.domain_id: int = _validate_domain_id(domain_id)
        self._popen_factory = popen_factory
        self._shutdown_timeout_s: float = _validate_non_negative_finite(
            shutdown_timeout_s, "shutdown_timeout_s"
        )
        self.process: Any | None = None

    def __enter__(self) -> ManagedSimSession:  # noqa: PYI034
        if self.process is not None:
            raise RuntimeError("ManagedSimSession is already active.")
        env = dict(os.environ)
        env["ROS_DOMAIN_ID"] = str(self.domain_id)
        self.process = self._popen_factory(list(self.launch_cmd), env=env)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        proc = self.process
        if proc is None:
            return
        try:
            if type(proc.poll()) is not int:
                proc.terminate()
                try:
                    proc.wait(timeout=self._shutdown_timeout_s)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        finally:
            self.process = None


class AttachedSimSession:
    """Context manager attaching to an external simulation without signaling or killing it."""

    def __init__(self, domain_id: int) -> None:
        self.domain_id: int = _validate_domain_id(domain_id)
        self.active: bool = False

    def __enter__(self) -> AttachedSimSession:  # noqa: PYI034
        self.active = True
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.active = False


__all__ = ["AttachedSimSession", "ManagedSimSession", "MarionetteBagHelper"]
