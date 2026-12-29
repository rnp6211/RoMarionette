"""Deterministic Tier HIL serial/UDP replay harness for physical microcontroller testing."""

from __future__ import annotations

import json
import socket
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from romarionette.core.artifacts.recorder import RecordedEvent


class HilTransport(Protocol):
    """Minimal byte-oriented transport for HIL replay."""

    def send(self, topic: str, payload: bytes) -> None: ...
    def recv(self, timeout_s: float) -> tuple[str, bytes] | None: ...
    def close(self) -> None: ...


class FakeHilTransport:
    """In-memory deterministic loopback transport for fast unit tests."""

    def __init__(self, responses: Sequence[tuple[str, bytes]] = ()) -> None:
        self.sent: list[tuple[str, bytes]] = []
        self._responses: list[tuple[str, bytes]] = list(responses)

    def send(self, topic: str, payload: bytes) -> None:
        self.sent.append((topic, payload))

    def recv(self, timeout_s: float) -> tuple[str, bytes] | None:
        if not self._responses:
            return None
        return self._responses.pop(0)

    def close(self) -> None:
        return None


class UdpHilTransport:
    """Stdlib UDP datagram transport for desk/loopback HIL replay."""

    def __init__(self, host: str, port: int, *, local_port: int = 0) -> None:
        self._target = (host, int(port))
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("0.0.0.0", int(local_port)))

    def send(self, topic: str, payload: bytes) -> None:
        self._sock.sendto(payload, self._target)

    def recv(self, timeout_s: float) -> tuple[str, bytes] | None:
        self._sock.settimeout(max(0.001, float(timeout_s)))
        try:
            data, _addr = self._sock.recvfrom(65535)
        except TimeoutError:
            return None
        return ("udp_reply", data)

    def close(self) -> None:
        self._sock.close()


class SerialHilTransport:
    """Lazy ``pyserial`` wrapper for physical MCU UART replay."""

    def __init__(self, device: str, baudrate: int = 115200) -> None:
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError(
                "Install optional dependency 'pyserial' to use SerialHilTransport."
            ) from exc
        self._serial = serial.Serial(device, baudrate=baudrate, timeout=0.1)

    def send(self, topic: str, payload: bytes) -> None:
        self._serial.write(payload + b"\n")

    def recv(self, timeout_s: float) -> tuple[str, bytes] | None:
        self._serial.timeout = max(0.001, float(timeout_s))
        line = self._serial.readline()
        if not line:
            return None
        return ("serial_reply", line.rstrip(b"\r\n"))

    def close(self) -> None:
        self._serial.close()


@dataclass(frozen=True, slots=True)
class HilReplayReport:
    """Summary metrics from a deterministic Tier HIL replay session."""

    sent_count: int
    received_count: int
    max_latency_ms: float
    missed_deadlines: int
    passed: bool


class HilReplaySession:
    """Replay ``RecordedEvent`` frames over a ``HilTransport`` and assert latency bounds."""

    def __init__(
        self,
        transport: HilTransport,
        events: Sequence[RecordedEvent],
        *,
        max_response_latency_ms: float = 100.0,
    ) -> None:
        self._transport = transport
        self._events = list(events)
        self._max_latency_ms = float(max_response_latency_ms)

    def run(self) -> HilReplayReport:
        sent = 0
        received = 0
        missed = 0
        max_latency_ms = 0.0
        timeout_s = max(0.005, self._max_latency_ms / 1000.0)

        for event in self._events:
            payload = json.dumps(event.payload, separators=(",", ":")).encode("utf-8")
            t0 = time.monotonic()
            self._transport.send(event.topic, payload)
            sent += 1
            reply = self._transport.recv(timeout_s=timeout_s)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            if reply is None or elapsed_ms > self._max_latency_ms:
                missed += 1
            else:
                received += 1
                max_latency_ms = max(max_latency_ms, elapsed_ms)

        return HilReplayReport(
            sent_count=sent,
            received_count=received,
            max_latency_ms=max_latency_ms,
            missed_deadlines=missed,
            passed=(missed == 0 and received == sent),
        )


__all__ = [
    "FakeHilTransport",
    "HilReplayReport",
    "HilReplaySession",
    "HilTransport",
    "SerialHilTransport",
    "UdpHilTransport",
]
