"""Deterministic Tier HIL serial/UDP replay harness with manifest wiring and forensic bundles."""

from __future__ import annotations

import html
import json
import os
import socket
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from romarionette.core.artifacts.recorder import RecordedEvent
from romarionette.core.sim.chaos.network import NetworkFaultConfig, NetworkFaultEngine
from romarionette.core.workspace.schema import MarionetteConfig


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
class HilConfigHandshakeResult:
    """Outcome of an optional ``config_sha256`` handshake with an MCU target."""

    expected_sha256: str
    actual_sha256: str | None
    matched: bool
    detail: str


@dataclass(frozen=True, slots=True)
class HilSessionConfig:
    """Resolved HIL transport settings derived from ``marionette.yaml`` and env overrides."""

    robot_id: str
    transport: str
    host: str | None
    port: int
    device: str | None
    baudrate: int
    max_latency_ms: float
    verify_config_sha256: bool
    is_loopback: bool

    @classmethod
    def from_robot(
        cls,
        robot_id: str,
        config: MarionetteConfig,
        *,
        env: Mapping[str, str] | None = None,
    ) -> HilSessionConfig:
        if robot_id not in config.robots:
            raise KeyError(f"Unknown robot_id {robot_id!r}.")
        robot = config.robots[robot_id]
        hil_cfg = robot.hil
        env_map = env if env is not None else os.environ

        transport = hil_cfg.transport if hil_cfg is not None else "udp"
        env_host = str(env_map.get("MARIONETTE_MCU_HOST", "") or "").strip()
        env_port_raw = str(env_map.get("MARIONETTE_MCU_PORT", "") or "").strip()
        host = env_host or (hil_cfg.host if hil_cfg is not None else None)
        port = (
            int(env_port_raw)
            if env_port_raw
            else (hil_cfg.port if hil_cfg is not None else 9000)
        )
        first_dev = robot.devices[0] if robot.devices else None
        device = (
            (hil_cfg.device if hil_cfg is not None else None)
            or (first_dev.symlink if first_dev else None)
            or (first_dev.path if first_dev else None)
        )
        baudrate = (
            hil_cfg.baudrate
            if hil_cfg is not None
            else (first_dev.baudrate if first_dev and first_dev.baudrate else 115200)
        )
        max_latency_ms = hil_cfg.max_latency_ms if hil_cfg is not None else 50.0
        verify_sha = hil_cfg.verify_config_sha256 if hil_cfg is not None else False
        is_loopback = (
            transport == "fake"
            or host in (None, "", "127.0.0.1", "localhost", "::1")
        )
        return cls(
            robot_id=robot_id,
            transport=transport,
            host=host,
            port=port,
            device=device,
            baudrate=baudrate,
            max_latency_ms=max_latency_ms,
            verify_config_sha256=verify_sha,
            is_loopback=is_loopback,
        )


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
        network_chaos: NetworkFaultConfig | None = None,
    ) -> None:
        self._transport = transport
        self._events = list(events)
        self._max_latency_ms = float(max_response_latency_ms)
        self._chaos_engine = (
            NetworkFaultEngine(network_chaos) if network_chaos is not None else None
        )

    def verify_config_sha256(
        self,
        expected_sha256: str,
        *,
        timeout_s: float = 0.25,
    ) -> HilConfigHandshakeResult:
        """Query the target MCU for its compiled ``config_sha256`` and compare."""
        expected = expected_sha256.strip().lower()
        probe = json.dumps({"cmd": "config_hash"}, separators=(",", ":")).encode("utf-8")
        self._transport.send("/marionette/config_hash", probe)
        reply = self._transport.recv(timeout_s=timeout_s)
        if reply is None:
            return HilConfigHandshakeResult(
                expected_sha256=expected,
                actual_sha256=None,
                matched=False,
                detail="No reply to config_hash handshake.",
            )
        raw = reply[1].decode("utf-8", errors="replace").strip()
        if raw.startswith("ACK:"):
            raw = raw[4:].strip()
        actual: str | None = None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            actual = raw.lower() if len(raw) == 64 else None
        else:
            if isinstance(parsed, dict) and parsed.get("config_sha256"):
                actual = str(parsed["config_sha256"]).strip().lower()
        matched = actual == expected
        return HilConfigHandshakeResult(
            expected_sha256=expected,
            actual_sha256=actual,
            matched=matched,
            detail=(
                f"config_sha256 matched ({expected[:12]})."
                if matched
                else f"config_sha256 mismatch (expected {expected[:12]}, got {actual!r})."
            ),
        )

    def run(self) -> HilReplayReport:
        sent = 0
        received = 0
        missed = 0
        max_latency_ms = 0.0
        timeout_s = max(0.005, self._max_latency_ms / 1000.0)

        for event in self._events:
            payload = json.dumps(event.payload, separators=(",", ":")).encode("utf-8")
            if self._chaos_engine is not None:
                deliveries = self._chaos_engine.apply(event.sim_time, payload)
                if not deliveries:
                    sent += 1
                    missed += 1
                    continue
                payload = deliveries[0][1]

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


def write_hil_artifact_bundle(
    output_dir: Path,
    robot_id: str,
    report: HilReplayReport,
    *,
    is_loopback: bool,
    handshake: HilConfigHandshakeResult | None = None,
    config_sha256: str | None = None,
) -> Path:
    """Write ``hil_report.json``, ``summary.json``, ``diagnosis.json``, ``timeline.jsonl``, and ``report.html``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    handshake_ok = True if handshake is None else handshake.matched
    passed = report.passed and handshake_ok

    categories: list[str] = []
    if not passed:
        if report.missed_deadlines > 0 or report.received_count < report.sent_count:
            categories.append("HIL_DEADLINE_MISSED")
        if handshake is not None and not handshake.matched:
            categories.append("HIL_CONFIG_MISMATCH")
        if not categories:
            categories.append("ASSERTION_FAILURE")
    else:
        categories.append("HEALTHY")

    failure_reason = None
    if not passed:
        parts: list[str] = []
        if report.missed_deadlines > 0:
            parts.append(
                f"HIL missed {report.missed_deadlines}/{report.sent_count} deadline(s) "
                f"(max_latency_ms={report.max_latency_ms:.2f})."
            )
        if handshake is not None and not handshake.matched:
            parts.append(handshake.detail)
        failure_reason = " ".join(parts) or "HIL check failed."

    hil_payload: dict[str, Any] = {
        "robot_id": robot_id,
        "is_loopback": is_loopback,
        "config_sha256": config_sha256,
        "passed": passed,
        "report": asdict(report),
        "handshake": asdict(handshake) if handshake is not None else None,
    }
    (output_dir / "hil_report.json").write_text(
        json.dumps(hil_payload, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / "summary.json").write_text(
        json.dumps(
            {
                "suite": f"hil:{robot_id}",
                "passed": passed,
                "is_loopback": is_loopback,
                "config_sha256": config_sha256,
                "failure_reason": failure_reason,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (output_dir / "diagnosis.json").write_text(
        json.dumps(
            {
                "status": "PASSED" if passed else "FAILED",
                "categories": categories,
                "failure_reason": failure_reason,
                "is_loopback": is_loopback,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    timeline_lines = [
        json.dumps(
            {
                "event": "hil_replay",
                "robot_id": robot_id,
                "sent": report.sent_count,
                "received": report.received_count,
                "missed": report.missed_deadlines,
                "max_latency_ms": round(report.max_latency_ms, 3),
                "is_loopback": is_loopback,
            }
        )
    ]
    if handshake is not None:
        timeline_lines.append(
            json.dumps(
                {
                    "event": "hil_config_handshake",
                    "robot_id": robot_id,
                    "matched": handshake.matched,
                    "detail": handshake.detail,
                }
            )
        )
    (output_dir / "timeline.jsonl").write_text("\n".join(timeline_lines) + "\n", encoding="utf-8")
    badge = "LOOPBACK (not physical MCU)" if is_loopback else "PHYSICAL MCU"
    status_word = "PASSED" if passed else "FAILED"
    (output_dir / "report.html").write_text(
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>HIL Report — {html.escape(robot_id)}</title></head>"
        "<body style='font-family:sans-serif;background:#111;color:#eee;padding:24px'>"
        f"<h1>HIL Report: {html.escape(robot_id)} — {status_word}</h1>"
        f"<p><strong>Backend:</strong> {html.escape(badge)}</p>"
        f"<p>Sent: {report.sent_count} | Received: {report.received_count} | "
        f"Missed: {report.missed_deadlines} | Max Latency: {report.max_latency_ms:.2f} ms</p>"
        f"<p>Categories: {html.escape(', '.join(categories))}</p>"
        "</body></html>\n",
        encoding="utf-8",
    )
    return output_dir


__all__ = [
    "FakeHilTransport",
    "HilConfigHandshakeResult",
    "HilReplayReport",
    "HilReplaySession",
    "HilSessionConfig",
    "HilTransport",
    "SerialHilTransport",
    "UdpHilTransport",
    "write_hil_artifact_bundle",
]
