"""Anti-false-positive tests for Phase D: Tier HIL UDP loopback, ChaosRelayQueue, jump helper."""

from __future__ import annotations

import json
import socket
import threading

from romarionette.core.artifacts.recorder import RecordedEvent
from romarionette.core.sim.chaos import ChaosRelayQueue, NetworkFaultConfig, TopicRelaySpec
from romarionette.core.sim.hil import FakeHilTransport, HilReplaySession, UdpHilTransport
from romarionette.tui.tabs.dev_refs import build_editor_jump_command


def test_hil_replay_session_with_real_udp_loopback() -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(1.0)
    port = server.getsockname()[1]

    stop = threading.Event()

    def echo_loop() -> None:
        while not stop.is_set():
            try:
                data, addr = server.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            server.sendto(data, addr)

    t = threading.Thread(target=echo_loop, daemon=True)
    t.start()
    try:
        transport = UdpHilTransport("127.0.0.1", port)
        events = [
            RecordedEvent(sim_time=0.1, topic="/imu", payload={"wz": 0.1}),
            RecordedEvent(sim_time=0.2, topic="/imu", payload={"wz": 0.2}),
        ]
        report = HilReplaySession(transport, events, max_response_latency_ms=500.0).run()
        transport.close()
        assert report.passed is True
        assert report.sent_count == 2
        assert report.received_count == 2
        assert report.missed_deadlines == 0
    finally:
        stop.set()
        server.close()


def test_hil_replay_session_detects_dropped_responses() -> None:
    transport = FakeHilTransport(responses=[])
    events = [RecordedEvent(sim_time=0.1, topic="/imu", payload={"wz": 0.1})]
    report = HilReplaySession(transport, events, max_response_latency_ms=10.0).run()
    assert report.passed is False
    assert report.missed_deadlines == 1
    assert json.loads(transport.sent[0][1].decode("utf-8")) == {"wz": 0.1}


def test_chaos_relay_queue_delays_and_drops_deterministically() -> None:
    q = ChaosRelayQueue(NetworkFaultConfig(latency_ms=100.0, jitter_ms=0.0, drop_rate=0.0, seed=42))
    deliver_at = q.enqueue(1.0, "msg-1")
    assert deliver_at == [1.1]
    assert q.pop_ready(1.05) == []
    assert q.pop_ready(1.10) == ["msg-1"]

    drop_q = ChaosRelayQueue(
        NetworkFaultConfig(latency_ms=0.0, jitter_ms=0.0, drop_rate=1.0, seed=42)
    )
    for i in range(20):
        assert drop_q.enqueue(float(i), i) == []
    assert drop_q.pop_ready(100.0) == []


def test_build_editor_jump_command_supports_code_vim_and_malformed() -> None:
    assert build_editor_jump_command("src/node.py:42", editor="code") == [
        "code",
        "--goto",
        "src/node.py:42",
    ]
    assert build_editor_jump_command("src/node.py:42", editor="vim") == [
        "vim",
        "+42",
        "src/node.py",
    ]
    assert build_editor_jump_command("src/node.py", editor="vim") == ["vim", "src/node.py"]


def test_ros2_chaos_relay_forwards_delayed_messages_via_clock() -> None:
    from romarionette.core.sim.chaos import Ros2ChaosRelay

    published: list[object] = []
    relay = Ros2ChaosRelay(
        TopicRelaySpec(
            input_topic="/odom_in",
            output_topic="/odom_out",
            msg_type=object,
            network=NetworkFaultConfig(latency_ms=100.0, jitter_ms=0.0, drop_rate=0.0, seed=7),
        ),
        publish_fn=published.append,
    )
    relay.on_message("m1", sim_time_s=1.0)
    relay.on_clock(1.05)
    assert published == []
    relay.on_clock(1.10)
    assert published == ["m1"]


def test_ros2_chaos_relay_start_raises_without_rclpy() -> None:
    import pytest

    from romarionette.core.sim.chaos import Ros2ChaosRelay

    relay = Ros2ChaosRelay(TopicRelaySpec("/in", "/out", object, NetworkFaultConfig()))
    with pytest.raises(RuntimeError, match="rclpy"):
        relay.start()
