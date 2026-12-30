"""TDD unit tests for multi-topic Ros2ChaosRelay and Ros2ChaosRelayManager."""

from __future__ import annotations

import builtins
import sys
import threading
import types
from types import SimpleNamespace

import pytest

from romarionette.core.sim.chaos import (
    ChaosEngine,
    NetworkFaultConfig,
    Ros2ChaosRelay,
    Ros2ChaosRelayManager,
    TopicRelaySpec,
    resolve_ros_msg_type,
)


def _install_fake_rclpy(monkeypatch: pytest.MonkeyPatch):
    """Install minimal fake rclpy + rosgraph_msgs + std_msgs/geometry_msgs in sys.modules."""
    state: dict[str, object] = {
        "nodes": [],
        "destroyed": [],
        "pubs": [],
        "subs": [],
        "spin_calls": 0,
        "spin_event": threading.Event(),
    }

    class FakeNode:
        def __init__(self, name: str) -> None:
            self.name = name
            self.destroyed = False
            state["nodes"].append(self)  # type: ignore[attr-defined]

        def create_publisher(self, msg_type, topic: str, qos):
            sent: list[object] = []
            pub = SimpleNamespace(
                msg_type=msg_type,
                topic=topic,
                qos=qos,
                sent=sent,
                publish=sent.append,
            )
            state["pubs"].append(pub)  # type: ignore[attr-defined]
            return pub

        def create_subscription(self, msg_type, topic: str, cb, qos) -> None:
            state["subs"].append(  # type: ignore[attr-defined]
                SimpleNamespace(msg_type=msg_type, topic=topic, cb=cb, qos=qos)
            )

        def destroy_node(self) -> None:
            self.destroyed = True
            state["destroyed"].append(self.name)  # type: ignore[attr-defined]

    def fake_spin_once(_node, timeout_sec: float = 0.01) -> None:
        state["spin_calls"] = int(state["spin_calls"]) + 1  # type: ignore[arg-type]
        spin_event: threading.Event = state["spin_event"]  # type: ignore[assignment]
        spin_event.set()

    rclpy_mod = types.ModuleType("rclpy")
    rclpy_mod.ok = lambda: True  # type: ignore[attr-defined]
    rclpy_mod.init = lambda: None  # type: ignore[attr-defined]
    rclpy_mod.create_node = lambda name: FakeNode(name)  # type: ignore[attr-defined]
    rclpy_mod.spin_once = fake_spin_once  # type: ignore[attr-defined]

    rclpy_qos_mod = types.ModuleType("rclpy.qos")
    rclpy_qos_mod.qos_profile_sensor_data = object()  # type: ignore[attr-defined]

    rosgraph_mod = types.ModuleType("rosgraph_msgs")
    rosgraph_msg_mod = types.ModuleType("rosgraph_msgs.msg")
    rosgraph_msg_mod.Clock = object  # type: ignore[attr-defined]

    std_mod = types.ModuleType("std_msgs")
    std_msg_mod = types.ModuleType("std_msgs.msg")

    class FakeString:
        pass

    std_msg_mod.String = FakeString  # type: ignore[attr-defined]

    geom_mod = types.ModuleType("geometry_msgs")
    geom_msg_mod = types.ModuleType("geometry_msgs.msg")

    class FakeTwist:
        pass

    geom_msg_mod.Twist = FakeTwist  # type: ignore[attr-defined]

    for mod_name, mod in (
        ("rclpy", rclpy_mod),
        ("rclpy.qos", rclpy_qos_mod),
        ("rosgraph_msgs", rosgraph_mod),
        ("rosgraph_msgs.msg", rosgraph_msg_mod),
        ("std_msgs", std_mod),
        ("std_msgs.msg", std_msg_mod),
        ("geometry_msgs", geom_mod),
        ("geometry_msgs.msg", geom_msg_mod),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod)

    return state


def test_relay_applies_payload_mutator_then_network_delay() -> None:
    engine = ChaosEngine(seed=7)
    published: list[object] = []
    mutator_calls: list[tuple[object, float]] = []

    def mutate(msg: dict[str, float], sim_time_s: float) -> dict[str, float]:
        mutator_calls.append((dict(msg), sim_time_s))
        return {"vx": msg["vx"] * 0.5}

    spec = TopicRelaySpec(
        input_topic="/cmd_vel_in",
        output_topic="/cmd_vel_out",
        msg_type=object,
        network=NetworkFaultConfig(latency_ms=150.0, jitter_ms=0.0, drop_rate=0.0, seed=7),
        payload_mutator=mutate,
        fault_id="cmd_vel_relay",
    )
    relay = Ros2ChaosRelay(spec, publish_fn=published.append, engine=engine)

    scheduled = relay.on_message({"vx": 2.0}, sim_time_s=1.0)
    assert mutator_calls == [({"vx": 2.0}, 1.0)]
    assert scheduled == [pytest.approx(1.15)]

    assert relay.on_clock(1.10) == []
    assert published == []

    ready = relay.on_clock(1.15)
    assert ready == [{"vx": 1.0}]
    assert published == [{"vx": 1.0}]


def test_relay_drops_when_payload_mutator_returns_none() -> None:
    published: list[object] = []
    spec = TopicRelaySpec(
        input_topic="/scan_in",
        output_topic="/scan_out",
        msg_type=object,
        network=NetworkFaultConfig(latency_ms=50.0, jitter_ms=0.0, drop_rate=0.0, seed=11),
        payload_mutator=lambda _msg, _t: None,
    )
    relay = Ros2ChaosRelay(spec, publish_fn=published.append)

    assert relay.on_message("scan-frame", sim_time_s=2.0) == []
    assert relay.on_clock(10.0) == []
    assert published == []


def test_relay_manager_multiple_topics_unique_names_and_clean_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _install_fake_rclpy(monkeypatch)
    engine = ChaosEngine(seed=19)

    specs = [
        TopicRelaySpec(
            input_topic="/chatter_in",
            output_topic="/chatter_out",
            msg_type="std_msgs/msg/String",
            network=NetworkFaultConfig(latency_ms=100.0, jitter_ms=0.0, drop_rate=0.0, seed=19),
            payload_mutator=lambda msg, _t: f"mut:{msg}",
            fault_id="chatter_relay",
        ),
        TopicRelaySpec(
            input_topic="/cmd_in",
            output_topic="/cmd_out",
            msg_type="geometry_msgs/msg/Twist",
            network=NetworkFaultConfig(latency_ms=200.0, jitter_ms=0.0, drop_rate=0.0, seed=23),
            fault_id="cmd_relay",
        ),
    ]

    with Ros2ChaosRelayManager(specs, engine=engine) as mgr_a:
        mgr_a.start()
        spin_event: threading.Event = state["spin_event"]  # type: ignore[assignment]
        assert spin_event.wait(timeout=1.0), "Background spin thread did not invoke spin_once"
        assert int(state["spin_calls"]) >= 1  # type: ignore[arg-type]

        # Also check explicit spin_once works without error while running.
        mgr_a.spin_once(0.01)

        subs = state["subs"]  # type: ignore[assignment]
        pubs = state["pubs"]  # type: ignore[assignment]
        clock_subs = [s for s in subs if s.topic == "/clock"]  # type: ignore[attr-defined]
        assert len(clock_subs) == 1

        in_subs = {s.topic: s for s in subs if s.topic != "/clock"}  # type: ignore[attr-defined]
        out_pubs = {p.topic: p for p in pubs}  # type: ignore[attr-defined]
        assert set(in_subs) == {"/chatter_in", "/cmd_in"}
        assert set(out_pubs) == {"/chatter_out", "/cmd_out"}

        in_subs["/chatter_in"].cb("hello")
        in_subs["/cmd_in"].cb("twist-1")

        # Advance /clock to 1.0 (messages stamped at 0.0 -> 0.1s and 0.2s)
        clock_subs[0].cb(SimpleNamespace(clock=SimpleNamespace(sec=1, nanosec=0)))
        assert out_pubs["/chatter_out"].sent == ["mut:hello"]
        assert out_pubs["/cmd_out"].sent == ["twist-1"]

        bg_thread = mgr_a._thread
        assert bg_thread is not None
        assert bg_thread.daemon is True

    assert bg_thread is not None
    assert not bg_thread.is_alive()
    assert mgr_a._node is None

    mgr_b = Ros2ChaosRelayManager(specs, engine=engine)
    mgr_b.start()
    try:
        nodes = state["nodes"]  # type: ignore[assignment]
        assert len(nodes) == 2
        assert nodes[0].name != nodes[1].name  # type: ignore[attr-defined]
        assert nodes[0].destroyed is True  # type: ignore[attr-defined]
    finally:
        mgr_b.close()
    assert len(state["destroyed"]) == 2  # type: ignore[arg-type]


def test_resolve_ros_msg_type_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class CustomMsg:
        pass

    assert resolve_ros_msg_type(CustomMsg) is CustomMsg

    for bad in ("", "geometry_msgs/Twist", "geometry_msgs/srv/Spawn", "a/b/c/d", "/msg/Twist"):
        with pytest.raises(ValueError):
            resolve_ros_msg_type(bad)

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "nonexistent_pkg.msg":
            raise ImportError("No module named 'nonexistent_pkg'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="rclpy"):
        resolve_ros_msg_type("nonexistent_pkg/msg/Foo")

    std_mod = types.ModuleType("fake_msgs")
    std_msg_mod = types.ModuleType("fake_msgs.msg")
    monkeypatch.setitem(sys.modules, "fake_msgs", std_mod)
    monkeypatch.setitem(sys.modules, "fake_msgs.msg", std_msg_mod)
    with pytest.raises(RuntimeError, match="ROS 2"):
        resolve_ros_msg_type("fake_msgs/msg/MissingType")


def test_relay_start_raises_cleanly_without_rclpy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "rclpy", raising=False)
    monkeypatch.delitem(sys.modules, "rosgraph_msgs", raising=False)
    monkeypatch.delitem(sys.modules, "rosgraph_msgs.msg", raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "rclpy" or name.startswith(("rclpy.", "rosgraph_msgs")):
            raise ImportError(f"No module named {name!r}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    spec = TopicRelaySpec("/in", "/out", object, NetworkFaultConfig())
    relay = Ros2ChaosRelay(spec)
    with pytest.raises(RuntimeError, match="rclpy"):
        relay.start()

    mgr = Ros2ChaosRelayManager([spec])
    with pytest.raises(RuntimeError, match="rclpy"):
        mgr.start()


def test_ros_relay_records_mutated_and_dropped_payload_events() -> None:
    engine = ChaosEngine(seed=13)
    calls = {"n": 0}

    def mutator(msg: dict[str, float], _sim_time_s: float) -> dict[str, float] | None:
        calls["n"] += 1
        if calls["n"] == 2:
            return None
        return {"vx": msg["vx"] * 0.5}

    relay = Ros2ChaosRelay(
        TopicRelaySpec(
            input_topic="/cmd_in",
            output_topic="/cmd_out",
            msg_type=object,
            network=NetworkFaultConfig(seed=13),
            payload_mutator=mutator,
        ),
        engine=engine,
    )
    relay.on_message({"vx": 0.4}, sim_time_s=0.1)
    relay.on_message({"vx": 0.4}, sim_time_s=0.2)

    assert engine.stats.counts.get("relay_messages_mutated", 0) == 1
    assert engine.stats.counts.get("relay_messages_dropped", 0) == 1
    assert engine.stats.events_fired >= 2


def test_chaos_session_skips_ros_relays_on_offline_fake_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper
    from romarionette.core.workspace.schema import (
        ChaosProfileConfig,
        ChaosWorkspaceConfig,
        MarionetteConfig,
        TargetConfig,
        TopicRelayYamlConfig,
    )

    monkeypatch.delitem(sys.modules, "rclpy", raising=False)
    cfg = MarionetteConfig(
        version=1,
        project="relay_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        chaos=ChaosWorkspaceConfig(
            profiles={
                "motor_brownout": ChaosProfileConfig(
                    seed=7,
                    relays=[
                        TopicRelayYamlConfig(
                            input_topic="/rover_alpha/cmd_vel_raw",
                            output_topic="/rover_alpha/cmd_vel",
                            msg_type="geometry_msgs/msg/Twist",
                            mutator="cmd_vel",
                        )
                    ],
                )
            }
        ),
    )
    helper = MarionetteSimHelper(FakeSimBackend(), config=cfg)
    with helper.chaos("motor_brownout") as session:
        assert session.stats.backend_info.get("relays") == "offline_skipped"


def test_relay_manager_uses_dedicated_executor(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_rclpy(monkeypatch)
    exec_state = {"added": 0, "spins": 0, "removed": 0, "shutdown": 0}
    spin_event = threading.Event()

    class FakeExecutor:
        def add_node(self, _node) -> None:
            exec_state["added"] += 1

        def spin_once(self, timeout_sec: float = 0.01) -> None:
            exec_state["spins"] += 1
            spin_event.set()

        def remove_node(self, _node) -> None:
            exec_state["removed"] += 1

        def shutdown(self) -> None:
            exec_state["shutdown"] += 1

    exec_mod = types.ModuleType("rclpy.executors")
    exec_mod.SingleThreadedExecutor = FakeExecutor  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "rclpy.executors", exec_mod)

    mgr = Ros2ChaosRelayManager([TopicRelaySpec("/in", "/out", "std_msgs/msg/String")])
    mgr.start()
    try:
        assert spin_event.wait(timeout=2.0)
    finally:
        mgr.close()

    assert exec_state["added"] == 1
    assert exec_state["spins"] >= 1
    assert exec_state["removed"] == 1
    assert exec_state["shutdown"] == 1
