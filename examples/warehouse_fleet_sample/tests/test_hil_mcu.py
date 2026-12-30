"""HIL MCU command-latency test (real UDP loopback when no physical MCU is configured).

Set ``MARIONETTE_MCU_HOST`` (and optional ``MARIONETTE_MCU_PORT``) to target a
physical bench MCU. When unset, this test runs against an in-process UDP loopback
responder exercising real OS sockets and deadline checks (explicitly disclosed
as loopback, not physical hardware verification).
"""

from __future__ import annotations

import os
import socket
import threading
from contextlib import contextmanager

from romarionette.core.artifacts.recorder import RecordedEvent
from romarionette.core.sim.hil import HilReplaySession, UdpHilTransport
from romarionette.pytest_plugin.markers import marionette_covers


@contextmanager
def _udp_loopback_mcu():
    """Spin up a lightweight UDP echo responder returning ``ACK:<payload>``."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(0.1)
    host, port = sock.getsockname()
    stop = threading.Event()

    def _serve() -> None:
        while not stop.is_set():
            try:
                data, addr = sock.recvfrom(2048)
            except TimeoutError:
                continue
            except OSError:
                break
            sock.sendto(b"ACK:" + data, addr)

    thread = threading.Thread(target=_serve, name="hil_udp_loopback_mcu", daemon=True)
    thread.start()
    try:
        yield host, port, True
    finally:
        stop.set()
        thread.join(timeout=1.0)
        sock.close()


@marionette_covers("control", "mcu_command_latency", tier="hil", priority="P0")
def test_hil_mcu_command_latency_and_safe_idle(marionette_expect) -> None:
    env_host = os.environ.get("MARIONETTE_MCU_HOST", "").strip()
    env_port = int(os.environ.get("MARIONETTE_MCU_PORT", "9000"))

    def _run_session(host: str, port: int, *, is_loopback: bool) -> None:
        transport = UdpHilTransport(host, port)
        try:
            events = [
                RecordedEvent(sim_time=0.0, topic="/cmd_vel", payload={"vx": 0.20, "wz": 0.00}),
                RecordedEvent(sim_time=0.1, topic="/cmd_vel", payload={"vx": 0.10, "wz": 0.05}),
                RecordedEvent(sim_time=0.2, topic="/cmd_vel", payload={"vx": 0.00, "wz": 0.00}),
            ]
            session = HilReplaySession(transport, events, max_response_latency_ms=50.0)
            report = session.run()
            marionette_expect.equals("hil_sent_count", report.sent_count, 3)
            marionette_expect.equals("hil_received_count", report.received_count, 3)
            marionette_expect.equals("hil_passed", report.passed, True)
            marionette_expect.that(
                "hil_max_latency_within_50ms",
                report.max_latency_ms <= 50.0,
                expected="max_latency_ms <= 50.0",
                actual=f"{report.max_latency_ms:.2f}ms (loopback={is_loopback})",
            )
            transport.send("/cmd_vel", b'{"estop":true}')
            estop_reply = transport.recv(timeout_s=0.05)
            marionette_expect.that(
                "hil_safe_idle_ack",
                estop_reply is not None and estop_reply[1].startswith(b"ACK:"),
                expected="ACK payload",
                actual=repr(estop_reply),
            )
        finally:
            transport.close()

    if env_host:
        _run_session(env_host, env_port, is_loopback=False)
    else:
        with _udp_loopback_mcu() as (host, port, is_loopback):
            _run_session(host, port, is_loopback=is_loopback)
