"""Sim-time rolling event ring buffer and JSONL black-box recorder."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path

MARKER_TOPIC = "/marionette/marker"


@dataclass(frozen=True, slots=True)
class RecordedEvent:
    """Immutable sim-time event captured in the rolling ring buffer."""

    sim_time: float
    topic: str
    payload: dict[str, object]


class RollingRingBuffer:
    """Rolling sim-time window buffer of recorded events with JSONL export."""

    def __init__(self, window_s: float = 5.0) -> None:
        if not math.isfinite(window_s) or window_s < 0.0:
            raise ValueError(f"Invalid window_s {window_s!r}: must be a finite number >= 0.")
        self.window_s: float = float(window_s)
        self._events: deque[RecordedEvent] = deque()

    def push(self, event: RecordedEvent) -> None:
        """Append ``event`` and evict buffered events older than ``event.sim_time - window_s``."""
        self._events.append(event)
        cutoff = event.sim_time - self.window_s
        while self._events and self._events[0].sim_time < cutoff:
            self._events.popleft()

    def mark(
        self,
        sim_time: float,
        label: str,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Push a ``/marionette/marker`` event into the ring buffer."""
        if not label or not label.strip():
            raise ValueError("Marker label must be a non-empty string.")
        payload: dict[str, object] = {"label": label}
        if metadata is not None:
            payload["metadata"] = dict(metadata)
        self.push(RecordedEvent(sim_time=sim_time, topic=MARKER_TOPIC, payload=payload))

    def events(self) -> list[RecordedEvent]:
        """Return a snapshot copy of currently buffered events."""
        return list(self._events)

    def flush_jsonl(self, path: Path) -> Path:
        """Write buffered events as JSON lines to ``path``, creating parent directories."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle:
            for event in self._events:
                record = {
                    "sim_time": event.sim_time,
                    "topic": event.topic,
                    "payload": event.payload,
                }
                handle.write(json.dumps(record) + "\n")
        return target


def load_recorded_events(path: Path) -> list[RecordedEvent]:
    """Load recorded events from a JSONL file written by ``RollingRingBuffer.flush_jsonl``."""
    source = Path(path)
    events: list[RecordedEvent] = []
    with source.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            record = json.loads(stripped)
            events.append(
                RecordedEvent(
                    sim_time=float(record["sim_time"]),
                    topic=str(record["topic"]),
                    payload=dict(record["payload"]),
                )
            )
    return events


def build_bag_play_command(
    bag_path: Path,
    *,
    rate: float = 1.0,
    clock: bool = True,
) -> list[str]:
    """Build a ``ros2 bag play`` command list for Tier 1 MCAP/rosbag2 replay."""
    if rate <= 0.0:
        raise ValueError(f"rate must be positive, got {rate!r}.")
    cmd = ["ros2", "bag", "play", str(bag_path), "--rate", str(rate)]
    if clock:
        cmd.append("--clock")
    return cmd


__all__ = [
    "MARKER_TOPIC",
    "RecordedEvent",
    "RollingRingBuffer",
    "build_bag_play_command",
    "load_recorded_events",
]
