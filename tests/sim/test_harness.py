"""Unit tests for the Marionette simulation harness, bag helper, and session managers."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Mapping
from typing import Any

import pytest

from romarionette.core.artifacts.recorder import MARKER_TOPIC, RecordedEvent
from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.harness import (
    AttachedSimSession,
    FakeSimBackend,
    ManagedSimSession,
    MarionetteBagHelper,
    MarionetteSimHelper,
    SimBackend,
)
from romarionette.core.testing.runner import ScenarioSequence


class _TraceBackend:
    """Custom SimBackend recording call order for teleport and spin verification."""

    def __init__(
        self,
        *,
        pause_ok: bool = True,
        set_pose_ok: bool = True,
        unpause_ok: bool = True,
        raise_on_set_pose: bool = False,
    ) -> None:
        self.sim_t = 10.0
        self.calls: list[str] = []
        self.pause_ok = pause_ok
        self.set_pose_ok = set_pose_ok
        self.unpause_ok = unpause_ok
        self.raise_on_set_pose = raise_on_set_pose
        self.poses: dict[str, Pose] = {}
        self.topic_ages: dict[str, float] = {}

    def sim_time(self) -> float:
        return self.sim_t

    def spin_once(self, timeout_s: float = 0.05) -> None:
        self.calls.append(f"spin_once:{timeout_s}")
        self.sim_t += timeout_s

    def topic_age_s(self, topic: str) -> float | None:
        return self.topic_ages.get(topic)

    def pose(self, entity: str) -> Pose | None:
        return self.poses.get(entity)

    def pause(self) -> bool:
        self.calls.append("pause")
        return self.pause_ok

    def unpause(self) -> bool:
        self.calls.append("unpause")
        return self.unpause_ok

    def set_entity_pose(self, entity: str, pose: Pose) -> bool:
        self.calls.append(f"set_entity_pose:{entity}")
        if self.raise_on_set_pose:
            raise RuntimeError("bridge failure")
        if self.set_pose_ok:
            self.poses[entity] = pose
        return self.set_pose_ok


class _FakeProcess:
    """In-memory subprocess handle for testing ManagedSimSession without OS processes."""

    def __init__(
        self,
        cmd: list[str],
        env: Mapping[str, str] | None = None,
        *,
        exit_code: int | None = None,
        timeout_on_wait: bool = False,
    ) -> None:
        self.cmd = list(cmd)
        self.env = dict(env) if env is not None else {}
        self.exit_code = exit_code
        self.timeout_on_wait = timeout_on_wait
        self.terminated = False
        self.killed = False
        self.wait_calls: list[float | None] = []

    def poll(self) -> int | None:
        return self.exit_code

    def terminate(self) -> None:
        self.terminated = True
        if not self.timeout_on_wait:
            self.exit_code = 0

    def kill(self) -> None:
        self.killed = True
        self.exit_code = -9

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self.timeout_on_wait and not self.killed:
            raise subprocess.TimeoutExpired(cmd=self.cmd, timeout=timeout or 0.0)
        return 0 if self.exit_code is None else self.exit_code


def test_fake_sim_backend_defaults_and_protocol() -> None:
    backend = FakeSimBackend()
    assert isinstance(backend, SimBackend)
    assert backend.sim_time() == 0.0
    assert backend.dt == 0.05
    assert backend.paused is False
    assert backend.poses == {}
    assert backend.topic_ages == {}

    backend.spin_once()
    assert backend.sim_time() == pytest.approx(0.05)

    backend.spin_once(0.2)
    assert backend.sim_time() == pytest.approx(0.25)

    assert backend.pause() is True
    assert backend.paused is True
    backend.spin_once(1.0)
    assert backend.sim_time() == pytest.approx(0.25)

    assert backend.unpause() is True
    assert backend.paused is False
    backend.spin_once(0.1)
    assert backend.sim_time() == pytest.approx(0.35)


def test_fake_sim_backend_poses_topics_and_validation() -> None:
    backend = FakeSimBackend()
    assert backend.pose("rover") is None
    assert backend.topic_age_s("/odom") is None

    pose = Pose(x=1.5, y=-2.0, z=0.3, yaw=0.75)
    assert backend.set_entity_pose("rover", pose) is True
    assert backend.pose("rover") == pose

    backend.topic_ages["/odom"] = 0.02
    assert backend.topic_age_s("/odom") == 0.02

    with pytest.raises(ValueError, match="timeout_s"):
        backend.spin_once(-0.1)
    with pytest.raises(ValueError, match="entity"):
        backend.set_entity_pose("  ", pose)


def test_sim_helper_wait_sim_advances_via_spin_once_without_sleep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbidden_sleep(_seconds: float) -> None:
        raise AssertionError("time.sleep must never be called")

    monkeypatch.setattr("time.sleep", _forbidden_sleep)

    backend = FakeSimBackend()
    helper = MarionetteSimHelper(backend)

    assert helper.sim_time() == 0.0
    assert helper.wait_sim(0.0) == 0.0

    t_after = helper.wait_sim(0.12)
    assert t_after == pytest.approx(0.12)
    assert helper.sim_time() == pytest.approx(0.12)

    with pytest.raises(ValueError, match="seconds"):
        helper.wait_sim(-0.5)

    backend.pause()
    with pytest.raises(RuntimeError, match="stalled"):
        helper.wait_sim(0.5)


def test_sim_helper_wait_until_succeeds_and_times_out_with_sim_context() -> None:
    backend = FakeSimBackend(sim_t=5.0, dt=0.1)
    helper = MarionetteSimHelper(backend)

    # Already satisfied predicate does not advance sim time.
    assert helper.wait_until(lambda: True, sim_timeout_s=1.0, description="immediate") == 5.0
    assert helper.sim_time() == 5.0

    # Predicate becomes True on the 3rd step (sim_t ~= 5.3).
    t_done = helper.wait_until(
        lambda: helper.sim_time() >= 5.25,
        sim_timeout_s=1.0,
        description="odom ready",
    )
    assert t_done == pytest.approx(5.3)

    # Timeout raises AssertionError containing description and sim-time context.
    with pytest.raises(AssertionError, match="nav goal") as exc_info:
        helper.wait_until(lambda: False, sim_timeout_s=0.4, description="nav goal")
    msg = str(exc_info.value)
    assert "0.400s" in msg
    assert "5.300s" in msg

    # Paused backend stalls and raises AssertionError with sim-time context.
    backend.pause()
    with pytest.raises(AssertionError, match="stalled"):
        helper.wait_until(lambda: False, sim_timeout_s=1.0, description="paused wait")


def test_sim_helper_pause_unpause_and_teleport_order() -> None:
    trace = _TraceBackend()
    helper = MarionetteSimHelper(trace)
    target = Pose(x=3.0, y=4.0, z=0.0, yaw=1.57)

    assert helper.pause() is True
    assert helper.unpause() is True
    trace.calls.clear()

    assert helper.teleport("rover", target) is True
    assert trace.calls == ["pause", "set_entity_pose:rover", "unpause"]
    assert trace.pose("rover") == target

    # If pause fails, set_entity_pose is not attempted.
    fail_pause = _TraceBackend(pause_ok=False)
    assert MarionetteSimHelper(fail_pause).teleport("rover", target) is False
    assert fail_pause.calls == ["pause"]

    # If set_entity_pose returns False, unpause is still executed.
    fail_pose = _TraceBackend(set_pose_ok=False)
    assert MarionetteSimHelper(fail_pose).teleport("rover", target) is False
    assert fail_pose.calls == ["pause", "set_entity_pose:rover", "unpause"]

    # If set_entity_pose raises, unpause still runs in finally.
    raising_pose = _TraceBackend(raise_on_set_pose=True)
    with pytest.raises(RuntimeError, match="bridge failure"):
        MarionetteSimHelper(raising_pose).teleport("rover", target)
    assert raising_pose.calls == ["pause", "set_entity_pose:rover", "unpause"]


def test_sim_helper_sequence_metrics_topic_freshness_and_forensics() -> None:
    backend = FakeSimBackend(
        poses={"rover": Pose(x=1.0, y=2.0, z=0.5, yaw=0.25)},
        topic_ages={"/odom": 0.15, "/scan": 2.5},
    )
    helper = MarionetteSimHelper(backend)

    seq = helper.sequence()
    assert isinstance(seq, ScenarioSequence)
    timings = seq.stage("warmup").step("wait", lambda: helper.wait_sim(0.2)).run(helper.sim_time)
    assert timings == [{"stage": "warmup", "sim_time_s": pytest.approx(0.2)}]

    helper.record_metric("pose_error_m", 0.012)
    assert helper.metrics == {"pose_error_m": 0.012}
    with pytest.raises(ValueError, match="Metric name"):
        helper.record_metric(" ", 1.0)
    with pytest.raises(ValueError, match="Metric value"):
        helper.record_metric("bad", float("nan"))

    assert helper.assert_topic_fresh("/odom", max_age_s=0.5) == pytest.approx(0.15)
    with pytest.raises(AssertionError, match="no recorded messages"):
        helper.assert_topic_fresh("/missing", max_age_s=1.0)
    with pytest.raises(AssertionError, match="stale"):
        helper.assert_topic_fresh("/scan", max_age_s=1.0)

    forensics = helper.capture_forensics(entities=("rover", "ghost"))
    assert forensics["sim_time"] == pytest.approx(0.2)
    assert forensics["metrics"] == {"pose_error_m": 0.012}
    assert forensics["poses"] == {
        "rover": {"x": 1.0, "y": 2.0, "z": 0.5, "yaw": 0.25},
        "ghost": None,
    }
    # Verify forensics payload is strictly JSON-serializable.
    json.dumps(forensics)


def test_marionette_bag_helper_filtering_markers_and_duration() -> None:
    empty_bag = MarionetteBagHelper()
    assert empty_bag.events() == []
    assert empty_bag.filter_topic("/odom") == []
    assert empty_bag.markers() == []
    assert empty_bag.sim_duration_s() == 0.0

    e1 = RecordedEvent(sim_time=4.0, topic="/odom", payload={"x": 1.0})
    e2 = RecordedEvent(sim_time=1.5, topic=MARKER_TOPIC, payload={"label": "start"})
    e3 = RecordedEvent(sim_time=6.5, topic="/scan", payload={"ranges": 360})
    e4 = RecordedEvent(sim_time=5.0, topic="/marionette/marker", payload={"label": "goal"})

    bag = MarionetteBagHelper([e1, e2, e3, e4])
    snapshot = bag.events()
    assert snapshot == [e1, e2, e3, e4]
    snapshot.clear()
    assert len(bag.events()) == 4

    assert bag.filter_topic("/odom") == [e1]
    assert bag.markers() == [e2, e4]
    assert bag.sim_duration_s() == pytest.approx(5.0)

    single_bag = MarionetteBagHelper([e1])
    assert single_bag.sim_duration_s() == 0.0


def test_managed_sim_session_lifecycle_and_termination() -> None:
    spawned: list[_FakeProcess] = []

    def fake_popen(cmd: list[str], *, env: Mapping[str, str] | None = None) -> _FakeProcess:
        proc = _FakeProcess(cmd, env=env)
        spawned.append(proc)
        return proc

    cmd = ["ros2", "launch", "rover_sim", "sim.launch.py"]
    with ManagedSimSession(cmd, domain_id=142, popen_factory=fake_popen) as session:
        assert len(spawned) == 1
        proc = spawned[0]
        assert session.process is proc
        assert proc.cmd == cmd
        assert proc.env["ROS_DOMAIN_ID"] == "142"
        assert proc.terminated is False

    assert proc.terminated is True
    assert proc.killed is False
    assert session.process is None


def test_managed_sim_session_kills_on_timeout_and_terminates_on_exception() -> None:
    proc = _FakeProcess(["gz", "sim"], timeout_on_wait=True)

    def fake_popen(cmd: list[str], *, env: Mapping[str, str] | None = None) -> _FakeProcess:
        return proc

    with (
        pytest.raises(RuntimeError, match="boom"),
        ManagedSimSession(["gz", "sim"], domain_id=7, popen_factory=fake_popen),
    ):
        raise RuntimeError("boom")

    assert proc.terminated is True
    assert proc.killed is True
    assert len(proc.wait_calls) == 2


def test_managed_sim_session_skips_terminate_if_already_exited_and_validates_args() -> None:
    exited_proc = _FakeProcess(["echo", "done"], exit_code=0)

    def fake_popen(cmd: list[str], *, env: Mapping[str, str] | None = None) -> _FakeProcess:
        return exited_proc

    with ManagedSimSession(["echo", "done"], domain_id=0, popen_factory=fake_popen):
        pass

    assert exited_proc.terminated is False
    assert exited_proc.killed is False

    with pytest.raises(ValueError, match="launch_cmd"):
        ManagedSimSession([], domain_id=10)
    with pytest.raises(ValueError, match="domain_id"):
        ManagedSimSession(["cmd"], domain_id=-1)
    with pytest.raises(ValueError, match="domain_id"):
        ManagedSimSession(["cmd"], domain_id=True)  # type: ignore[arg-type]


def test_attached_sim_session_never_signals_or_kills_external_processes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbidden_popen(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("AttachedSimSession must not spawn subprocesses")

    def _forbidden_kill(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("AttachedSimSession must not signal or kill processes")

    monkeypatch.setattr(subprocess, "Popen", _forbidden_popen)
    monkeypatch.setattr("os.kill", _forbidden_kill)

    with AttachedSimSession(domain_id=155) as session:
        assert session.domain_id == 155
        assert session.active is True

    assert session.active is False

    with pytest.raises(ValueError, match="domain_id"):
        AttachedSimSession(domain_id=-5)


def test_isolation_scope_resets_and_restores_on_exception() -> None:
    backend = FakeSimBackend(sim_t=1.0, poses={"bot": Pose(0.0, 0.0, 0.0, 0.0)})
    backend.topic_ages["/odom"] = 0.2
    helper = MarionetteSimHelper(backend)

    with (
        pytest.raises(RuntimeError, match="boom"),
        helper.isolation_scope({"bot": Pose(2.0, 3.0, 0.0, 0.5)}) as cutoff,
    ):
        assert cutoff == pytest.approx(1.0)
        assert backend.poses["bot"] == Pose(2.0, 3.0, 0.0, 0.5)
        assert backend.topic_ages == {}
        assert not backend.paused
        raise RuntimeError("boom")

    assert not backend.paused
    assert backend.last_cmd_vel == (0.0, 0.0, 0.0)


def test_wait_for_ready_and_fresh_message() -> None:
    from romarionette.core.workspace.schema import ReadinessConfig

    backend = FakeSimBackend(sim_t=0.0, dt=0.1)
    backend.topic_ages["/odom"] = 0.0
    backend.tfs = {("odom", "base_link")}
    backend.messages = {"/odom": (0.5, {"x": 1.0})}
    helper = MarionetteSimHelper(backend)

    ready_cfg = ReadinessConfig(
        topics=["/odom"], tf_frames=[["odom", "base_link"]], sim_timeout_s=2.0
    )
    assert helper.wait_for_ready(ready_cfg) >= 0.0
    assert helper.wait_for_fresh_message("/odom", after_sim_s=0.1, timeout_s=1.0) == {"x": 1.0}
    with pytest.raises(TimeoutError):
        helper.wait_for_fresh_message("/odom", after_sim_s=0.9, timeout_s=0.5)


def test_robotics_motion_and_log_assertions() -> None:
    backend = FakeSimBackend(
        sim_t=0.0,
        dt=0.1,
        poses={"a": Pose(0.0, 0.0, 0.0, 0.0), "b": Pose(2.0, 0.0, 0.0, 0.0)},
        topic_ages={"/odom": 0.01},
    )
    backend.topic_hz = {"/odom": 20.0}
    backend.lifecycle_states = {"planner": "active"}
    backend.logs = ["INFO: started"]
    helper = MarionetteSimHelper(backend)

    assert helper.assert_topic_hz("/odom", 15.0) == pytest.approx(20.0)
    assert helper.assert_latency_within("/odom", 50.0) == pytest.approx(10.0)
    helper.assert_lifecycle_active("planner", timeout_s=0.5)
    helper.assert_pose_within("a", Pose(0.0, 0.0, 0.0, 0.0), xy_tol=0.1, yaw_tol=0.1)
    assert helper.assert_no_drift("a", duration_s=0.2, max_drift_m=0.05) == pytest.approx(0.0)
    assert helper.assert_separation("a", "b", min_dist_m=1.5) == pytest.approx(2.0)
    helper.assert_holds_for(lambda: True, duration_s=0.2)
    assert helper.assert_rtf_above(0.5, samples=[0.8, 0.9, 1.0]) == pytest.approx(0.8)
    stats = helper.record_series_metrics("lat", [1.0, 2.0, 3.0, 4.0])
    assert stats["lat.mean"] == pytest.approx(2.5)
    helper.assert_log_absent("FATAL")
    with pytest.raises(AssertionError):
        helper.assert_log_absent("INFO")
    ev = helper.note_event("dock_reached", {"ok": True})
    assert ev.topic == "/marionette/marker"


def test_publish_cmd_vel_supports_secondary_robot_topic() -> None:
    backend = FakeSimBackend(sim_t=0.0, dt=0.1)
    helper = MarionetteSimHelper(backend)

    assert helper.publish_cmd_vel(0.25, 0.0, 0.05, topic="/rover_alpha/cmd_vel") is True
    assert backend.last_cmd_vel_by_topic["/rover_alpha/cmd_vel"] == (0.25, 0.0, 0.05)

    assert helper.zero_cmd_vel(topic="/rover_alpha/cmd_vel") is True
    assert backend.last_cmd_vel_by_topic["/rover_alpha/cmd_vel"] == (0.0, 0.0, 0.0)

    assert helper.publish_cmd_vel(0.1, 0.0, 0.0) is True
    assert backend.last_cmd_vel == (0.1, 0.0, 0.0)


def test_no_drift_drains_stale_pose_before_sampling() -> None:
    class DrainingFakeBackend(FakeSimBackend):
        def __init__(self) -> None:
            super().__init__(
                sim_t=48.78,
                dt=0.1,
                poses={"rover_beta": Pose(0.9965, 0.0, 0.15, 0.0)},
            )
            self.drains = 0

        def drain_callbacks(self, max_callbacks: int = 32) -> int:
            self.drains += 1
            if self.drains == 1:
                self.poses["rover_beta"] = Pose(0.9722, 0.0, 0.15, 0.0)
                return 1
            return 0

    backend = DrainingFakeBackend()
    helper = MarionetteSimHelper(backend)

    drift = helper.assert_no_drift("rover_beta", duration_s=0.5, max_drift_m=0.01)
    assert drift <= 0.001
    assert backend.drains >= 2

    res = helper.expect.no_drift("rover_beta", duration_s=0.5, max_drift_m=0.01)
    assert res.passed is True
    assert res.delta is not None and res.delta <= 0.001

    plain = FakeSimBackend(sim_t=0.0, dt=0.1, poses={"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)})
    plain_helper = MarionetteSimHelper(plain)
    assert plain_helper.assert_no_drift("rover_beta", duration_s=0.2, max_drift_m=0.01) == 0.0
