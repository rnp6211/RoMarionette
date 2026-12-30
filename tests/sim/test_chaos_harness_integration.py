"""Integration tests for ChaosSession, chaos_applied, skid exemption, plugin, and evidence."""

from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest

from romarionette.core.artifacts.evidence import (
    EvidenceFrame,
    HudSnapshot,
    MapShape,
    render_evidence_sheet_svg,
)
from romarionette.core.artifacts.reporter import (
    RunSummary,
    format_root_cause_card,
    write_artifact_bundle,
)
from romarionette.core.sim.bridge import Pose
from romarionette.core.sim.chaos import (
    ChaosProfile,
    ComputeStressConfig,
    ObstacleChaosSpec,
    ProcessFaultSpec,
    SimWindow,
)
from romarionette.core.sim.harness import FakeSimBackend, MarionetteSimHelper
from romarionette.core.testing.expectations import ExpectationFailure
from romarionette.core.testing.invariants import PostStepInvariantAuditor
from romarionette.core.workspace.schema import TestingInvariantsConfig


class _SpyBridge:
    """In-memory spy implementing the Gazebo bridge surface used by ChaosSession."""

    def __init__(self, backend: FakeSimBackend) -> None:
        self._backend = backend
        self.spawned: list[tuple[str, Pose, tuple[float, float, float], bool]] = []
        self.removed: list[str] = []
        self.wrenches: list[tuple[str, tuple[float, float, float], tuple[float, float, float]]] = []
        self.skids: list[tuple[str, Pose, float, float, float]] = []

    def spawn_box_obstacle(
        self,
        name: str,
        pose: Pose,
        size_xyz: tuple[float, float, float],
        *,
        static: bool = True,
    ) -> bool:
        self.spawned.append((name, pose, size_xyz, static))
        return True

    def remove_entity(self, name: str) -> bool:
        self.removed.append(name)
        return True

    def apply_wrench(
        self,
        entity: str,
        *,
        force_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
        torque_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> bool:
        self.wrenches.append((entity, force_xyz, torque_xyz))
        return True

    def skid_entity(
        self,
        entity: str,
        current_pose: Pose,
        *,
        dx: float = 0.0,
        dy: float = 0.0,
        dyaw: float = 0.0,
    ) -> bool:
        self.skids.append((entity, current_pose, dx, dy, dyaw))
        self._backend.set_entity_pose(
            entity,
            Pose(current_pose.x + dx, current_pose.y + dy, current_pose.z, current_pose.yaw + dyaw),
        )
        return True


def test_skid_exempts_single_jump_only() -> None:
    inv_cfg = TestingInvariantsConfig(max_pose_jump_m=0.5)
    backend = FakeSimBackend(
        sim_t=0.0,
        dt=0.1,
        poses={"rover_a": Pose(0.0, 0.0), "rover_b": Pose(0.0, 0.0)},
    )
    spy_bridge = _SpyBridge(backend)
    backend._bridge = spy_bridge  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend, invariants_config=inv_cfg)

    with helper.chaos(ChaosProfile(name="skid_test", seed=11)) as session:
        with helper.step("intentional_skid"):
            assert session.skid_entity("rover_a", dx=1.2, dy=0.0, dyaw=0.1) is True
            helper.wait_sim(0.1)

        assert len(spy_bridge.skids) == 1
        assert backend.pose("rover_a") == Pose(1.2, 0.0, 0.0, 0.1)

        # Next step: unexempted jump on rover_a must FAIL invariant.
        with (
            pytest.raises(ExpectationFailure, match="pose_jump\\(rover_a\\)"),
            helper.step("unexempted_jump"),
        ):
            backend.set_entity_pose("rover_a", Pose(2.5, 0.0))
            helper.wait_sim(0.1)

        # Exempting rover_a must NOT exempt rover_b in the same step.
        with (
            pytest.raises(ExpectationFailure) as exc_info,
            helper.step("other_entity_jump"),
        ):
            assert session.skid_entity("rover_a", dx=1.0) is True
            backend.set_entity_pose("rover_b", Pose(1.0, 0.0))
            helper.wait_sim(0.1)
        failed_names = {r.name for r in exc_info.value.results}
        assert "invariant:pose_jump(rover_b)" in failed_names
        assert "invariant:pose_jump(rover_a)" not in failed_names

    # Direct auditor check: exemption for entity missing from start_poses does not leak.
    auditor = PostStepInvariantAuditor(inv_cfg)
    auditor.exempt_next_pose_jump("ghost")
    auditor.audit_step(
        backend,
        step_idx=1,
        step_title="empty",
        start_sim_s=0.0,
        end_sim_s=0.1,
        start_poses={},
        start_log_idx=0,
    )
    backend.set_entity_pose("ghost", Pose(0.0, 0.0))
    start_poses = {"ghost": Pose(0.0, 0.0)}
    backend.set_entity_pose("ghost", Pose(2.0, 0.0))
    res = auditor.audit_step(
        backend,
        step_idx=2,
        step_title="leak_check",
        start_sim_s=0.1,
        end_sim_s=0.2,
        start_poses=start_poses,
        start_log_idx=0,
    )
    ghost_res = [r for r in res if r.name == "invariant:pose_jump(ghost)"]
    assert len(ghost_res) == 1
    assert ghost_res[0].passed is False


def test_chaos_applied_expectation_catches_noop() -> None:
    backend = FakeSimBackend(sim_t=0.0, dt=0.1, poses={"rover": Pose(0.0, 0.0)})
    spy_bridge = _SpyBridge(backend)
    backend._bridge = spy_bridge  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend)

    # Empty/no-op profile: chaos_start/chaos_end timeline entries must NOT count as events_fired.
    with helper.chaos(ChaosProfile(name="noop", seed=7)) as session:
        helper.wait_sim(0.5)
        assert session.stats.events_fired == 0
        with pytest.raises(ExpectationFailure, match="EXPECTED:"):
            helper.expect.chaos_applied(session, min_events=1, label="chaos_guard")

    # Passing when session is None fails cleanly.
    with pytest.raises(ExpectationFailure, match="ACTUAL:"):
        helper.expect.chaos_applied(None, min_events=1)

    # Passing case once an actual fault fires.
    with helper.chaos(ChaosProfile(name="active", seed=7)) as session:
        assert session.spawn_obstacle("box_1", Pose(1.0, 0.0), (0.5, 0.5, 0.5)) is True
        assert session.stats.events_fired >= 1
        helper.expect.chaos_applied(session, min_events=1)

    event_types = {e["event"] for e in helper.timeline}
    assert "chaos_start" in event_types
    assert "chaos_end" in event_types


def test_cli_chaos_isolation_and_override(tmp_path: Path) -> None:
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        """
version: 1
project: chaos_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
chaos:
  profiles:
    brownout:
      seed: 42
      environment:
        obstacles:
          - name: cli_box
            pose: [1.5, 0.0, 0.25, 0.0]
            size_xyz: [0.5, 0.5, 0.5]
            static: true
            window:
              start_s: 0.0
              end_s: 2.0
    override_prof:
      seed: 123
      environment:
        obstacles:
          - name: override_box
            pose: [2.5, 1.0, 0.25, 0.0]
            size_xyz: [0.4, 0.4, 0.4]
            static: false
            window:
              start_s: 0.0
              end_s: 2.0
""",
        encoding="utf-8",
    )
    test_file = tmp_path / "test_cli_chaos.py"
    test_file.write_text(
        """
import pytest
from romarionette.pytest_plugin.markers import marionette_chaos

@marionette_chaos
def test_chaos_fixture_state(marionette_sim, marionette_chaos):
    import os
    expect_active = os.environ.get("EXPECT_CLI_CHAOS") == "1"
    if not expect_active:
        assert marionette_chaos is None
        assert marionette_sim.active_chaos is None
        return

    assert marionette_chaos is not None
    assert marionette_chaos.profile_name == "brownout"
    assert marionette_chaos.seed == 99
    assert marionette_sim.active_chaos is marionette_chaos

    marionette_sim.wait_sim(0.2)
    assert any(s.name == "cli_box" for s in marionette_chaos.active_map_shapes())

    with marionette_sim.chaos("override_prof") as inner:
        assert marionette_sim.active_chaos is inner
        assert inner.profile_name == "override_prof"
        assert inner.seed == 123
        marionette_sim.wait_sim(0.2)
        assert any(s.name == "override_box" for s in inner.active_map_shapes())

    assert marionette_sim.active_chaos is marionette_chaos
    assert marionette_sim.active_chaos.profile_name == "brownout"
    marionette_sim.expect.chaos_applied(marionette_chaos, min_events=1)
""",
        encoding="utf-8",
    )

    # Run 1: NO --marionette-chaos flag -> zero global chaos and strict marker registration.
    env_off = {"EXPECT_CLI_CHAOS": "0"}
    proc_off = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "-W",
            "error::pytest.PytestUnknownMarkWarning",
            "-q",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, **env_off},
        check=False,
    )
    assert proc_off.returncode == 0, proc_off.stdout + proc_off.stderr

    # Run 2: WITH --marionette-chaos, --marionette-chaos-seed, and --marionette-artifact-dir.
    artifact_dir = tmp_path / "artifacts"
    env_on = {"EXPECT_CLI_CHAOS": "1"}
    proc_on = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "--marionette-chaos",
            "brownout",
            "--marionette-chaos-seed",
            "99",
            "--marionette-artifact-dir",
            str(artifact_dir),
            "-W",
            "error::pytest.PytestUnknownMarkWarning",
            "-q",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, **env_on},
        check=False,
    )
    assert proc_on.returncode == 0, proc_on.stdout + proc_on.stderr

    chaos_events_path = artifact_dir / "chaos_events.json"
    assert chaos_events_path.is_file()
    chaos_data = json.loads(chaos_events_path.read_text(encoding="utf-8"))
    assert chaos_data["profile"] == "brownout"
    assert chaos_data["seed"] == 99
    assert chaos_data["events_fired"] >= 2
    assert chaos_data["zero_chaos_warning"] is False
    assert isinstance(chaos_data["events"], list)

    diag = json.loads((artifact_dir / "diagnosis.json").read_text(encoding="utf-8"))
    assert diag["chaos_profile"] == "brownout"
    assert diag["chaos_seed"] == 99
    assert diag["events_fired"] == chaos_data["events_fired"]
    assert diag["zero_chaos_warning"] is False


def test_chaos_evidence_svg_and_root_cause_card(tmp_path: Path) -> None:
    # 1. Round-trip serialization for HudSnapshot.active_chaos & EvidenceFrame.dynamic_shapes.
    dyn = MapShape(
        name="chaos_crate",
        kind="box",
        x=1.2,
        y=0.4,
        yaw=0.25,
        width=0.6,
        depth=0.5,
        is_floor=False,
        is_static=True,
    )
    frame = EvidenceFrame(
        frame_idx=0,
        sim_time_s=1.5,
        hud=HudSnapshot(
            sim_time_s=1.5,
            step_idx=1,
            step_total=1,
            step_title="obstacle_avoid",
            active_chaos=["brownout", "chaos_crate"],
        ),
        poses={"rover": Pose(0.0, 0.0)},
        dynamic_shapes=[dyn],
        keyframe=True,
        caption="avoid crate",
    )
    restored = EvidenceFrame.from_dict(frame.to_dict())
    assert restored.hud.active_chaos == ["brownout", "chaos_crate"]
    assert restored.dynamic_shapes == [dyn]

    # 2. Helper captures active_chaos and dynamic_shapes into evidence frames.
    backend = FakeSimBackend(sim_t=0.0, dt=0.1, poses={"rover": Pose(0.0, 0.0)})
    backend._bridge = _SpyBridge(backend)  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend)
    with helper.chaos(ChaosProfile(name="brownout", seed=42)) as session:
        session.spawn_obstacle("chaos_crate", Pose(1.2, 0.4, 0.0, 0.25), (0.6, 0.5, 0.5))
        with helper.step("avoid"):
            helper.wait_sim(0.1)

    frames_with_chaos = [f for f in helper.evidence_recorder.frames if f.hud.active_chaos]
    assert frames_with_chaos
    assert "brownout" in frames_with_chaos[0].hud.active_chaos
    assert any(s.name == "chaos_crate" for s in frames_with_chaos[0].dynamic_shapes)

    # 3. SVG renders amber [CHAOS: ...] pill and dashed dynamic obstacle box.
    svg = render_evidence_sheet_svg(frames_with_chaos, suite="chaos_suite", git_commit="abc1234")
    root = ET.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "[CHAOS:" in svg
    assert "brownout" in svg
    assert "#f59e0b" in svg
    assert "chaos_crate" in svg
    assert 'stroke-dasharray="5,3"' in svg

    # 4. Reporter writes chaos_events.json, diagnosis fields, and root-cause card line.
    chaos_info = helper.chaos_summary()
    assert chaos_info is not None
    summary = RunSummary(
        suite="chaos_suite",
        passed=False,
        git_commit="abc1234",
        sim_time_s=0.1,
        failure_reason="collision",
    )
    artifacts = write_artifact_bundle(
        tmp_path,
        summary,
        helper.timeline,
        chaos_info=chaos_info,
    )
    assert "chaos_events.json" in artifacts
    chaos_json = json.loads(artifacts["chaos_events.json"].read_text(encoding="utf-8"))
    for key in (
        "profile",
        "seed",
        "events_fired",
        "zero_chaos_warning",
        "counts",
        "backend_info",
        "events",
    ):
        assert key in chaos_json
    assert chaos_json["profile"] == "brownout"
    assert chaos_json["seed"] == 42
    # 1 spawn_obstacle + 1 remove_obstacle on session cleanup
    assert chaos_json["events_fired"] == 2
    assert [ev["action"] for ev in chaos_json["events"]] == ["spawn_obstacle", "remove_obstacle"]
    assert chaos_json["zero_chaos_warning"] is False

    diag = json.loads(artifacts["diagnosis.json"].read_text(encoding="utf-8"))
    assert diag["chaos_profile"] == "brownout"
    assert diag["chaos_seed"] == 42
    assert diag["events_fired"] == 2
    assert diag["zero_chaos_warning"] is False

    card = format_root_cause_card(summary, chaos_info=chaos_info)
    assert "Chaos: brownout (seed=42, events=2)" in card


def test_chaos_session_cleans_up_on_exception() -> None:
    backend = FakeSimBackend(sim_t=0.0, dt=0.1, poses={"rover": Pose(0.0, 0.0)})
    spy_bridge = _SpyBridge(backend)
    backend._bridge = spy_bridge  # type: ignore[attr-defined]
    helper = MarionetteSimHelper(backend)

    signals_sent: list[tuple[int, int]] = []
    profile = ChaosProfile(
        name="boom_profile",
        seed=55,
        obstacles=(
            ObstacleChaosSpec(
                name="temp_wall",
                pose=Pose(1.0, 0.0),
                size_xyz=(0.5, 1.0, 1.0),
                window=SimWindow(0.0, 5.0),
            ),
        ),
        process_faults=(
            ProcessFaultSpec(
                pid=4321,
                action="freeze",
                window=SimWindow(0.0, 5.0),
            ),
        ),
        compute_stress=ComputeStressConfig(
            cpu_workers=0,
            memory_mb=1,
            window=SimWindow(0.0, 5.0),
        ),
    )

    with (
        patch(
            "romarionette.core.sim.chaos.process.os.kill",
            side_effect=lambda pid, sig: signals_sent.append((pid, sig)),
        ),
        patch("romarionette.core.sim.chaos.process.signal.SIGSTOP", 19, create=True),
        patch("romarionette.core.sim.chaos.process.signal.SIGCONT", 18, create=True),
        pytest.raises(RuntimeError, match="boom"),
        helper.chaos(profile) as session,
    ):
        helper.wait_sim(0.2)
        session.spawn_obstacle("imperative_crate", Pose(2.0, 0.0), (0.3, 0.3, 0.3))
        assert session._compute_ctrl is not None and session._compute_ctrl.is_active
        assert any(s.name == "temp_wall" for s in session.active_map_shapes())
        raise RuntimeError("boom")

    assert helper.active_chaos is None
    assert "temp_wall" in spy_bridge.removed
    assert "imperative_crate" in spy_bridge.removed
    assert (4321, 19) in signals_sent
    assert (4321, 18) in signals_sent
    assert session._compute_ctrl is not None and not session._compute_ctrl.is_active
    assert session.active_map_shapes() == []
    assert session.active_labels() == []
    assert any(ev["event"] == "chaos_end" for ev in helper.timeline)


def test_marionette_chaos_fixture_reversed_order(tmp_path: Path) -> None:
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        """
version: 1
project: reversed_chaos
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
chaos:
  profiles:
    brownout:
      seed: 17
""",
        encoding="utf-8",
    )
    test_file = tmp_path / "test_reversed.py"
    test_file.write_text(
        """
def test_reversed_fixture_order(marionette_chaos, marionette_sim):
    assert marionette_chaos is not None
    assert marionette_chaos is marionette_sim.active_chaos
    assert marionette_chaos.profile_name == "brownout"
    assert marionette_chaos.seed == 17
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "--marionette-chaos",
            "brownout",
            "-q",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_chaos_session_pid_resolver_offline_adapter_and_cleanup_guard() -> None:
    backend = FakeSimBackend(sim_t=0.0, dt=0.1, poses={"rover": Pose(0.0, 0.0)})
    helper = MarionetteSimHelper(backend)

    # 1. pid_resolver is invoked for process_name-only specs.
    resolved_names: list[str] = []
    signals_sent: list[tuple[int, int]] = []
    profile = ChaosProfile(
        name="proc_name_chaos",
        seed=33,
        process_faults=(
            ProcessFaultSpec(
                process_name="nav_node",
                action="freeze",
                window=SimWindow(0.0, 2.0),
            ),
        ),
    )

    def _fake_resolver(name: str) -> list[int]:
        resolved_names.append(name)
        return [8765]

    with (
        patch(
            "romarionette.core.sim.chaos.process.os.kill",
            side_effect=lambda pid, sig: signals_sent.append((pid, sig)),
        ),
        patch("romarionette.core.sim.chaos.process.signal.SIGSTOP", 19, create=True),
        patch("romarionette.core.sim.chaos.process.signal.SIGCONT", 18, create=True),
        helper.chaos(profile, pid_resolver=_fake_resolver) as session,
    ):
        helper.wait_sim(0.2)
        assert session.stats.backend_info.get("bridge_mode") == "offline_adapter"
        assert session.spawn_obstacle("obs_off", Pose(1.0, 0.0), (0.5, 0.5, 0.5)) is True
        assert session.apply_wrench("rover", force_xyz=(1.0, 0.0, 0.0)) is True
        # skid_entity still updates FakeSimBackend pose.
        assert session.skid_entity("rover", dx=0.5) is True
        assert backend.pose("rover") == Pose(0.5, 0.0, 0.0, 0.0)

    assert "nav_node" in resolved_names
    assert (8765, 19) in signals_sent
    assert (8765, 18) in signals_sent

    # Imperative offline adapter events are explicitly tagged.
    events_by_action = {ev.action: ev for ev in session.events}
    assert events_by_action["spawn_obstacle"].detail.get("offline_adapter") is True
    assert events_by_action["apply_wrench"].detail.get("offline_adapter") is True
    assert events_by_action["remove_obstacle"].detail.get("offline_adapter") is True

    # Calling imperative methods after cleanup raises RuntimeError.
    with pytest.raises(RuntimeError, match="cleaned up"):
        session.spawn_obstacle("late_box", Pose(0.0, 0.0), (0.5, 0.5, 0.5))
    with pytest.raises(RuntimeError, match="cleaned up"):
        session.skid_entity("rover", dx=0.1)
    with pytest.raises(RuntimeError, match="cleaned up"):
        session.apply_wrench("rover", force_xyz=(1.0, 0.0, 0.0))

    # Unresolved process_name logs a warning cleanly once (never crashes).
    warn_profile = ChaosProfile(
        name="missing_proc",
        seed=1,
        process_faults=(
            ProcessFaultSpec(
                process_name="definitely_missing_proc",
                action="freeze",
                window=SimWindow(0.0, 2.0),
            ),
        ),
    )
    with (
        patch("romarionette.core.sim.harness.logger.warning") as mock_warn,
        helper.chaos(warn_profile, pid_resolver=lambda _n: []),
    ):
        helper.wait_sim(0.3)
    assert mock_warn.call_count == 1

    # format_root_cause_card falls back to "unknown" when profile is None.
    summary = RunSummary(suite="s", passed=False, git_commit="abc", failure_reason="fail")
    card = format_root_cause_card(
        summary, chaos_info={"profile": None, "seed": 5, "events_fired": 0}
    )
    assert "Chaos: unknown (seed=5, events=0)" in card


def test_chaos_session_emits_skid_wrench_occluder_overlays_and_chaos_keyframes() -> None:
    from romarionette.core.sim.chaos import (
        ActuationChaosConfig,
        LaserScanChaosConfig,
        NetworkFaultConfig,
    )

    backend = FakeSimBackend(
        sim_t=1.0,
        dt=0.1,
        poses={"rover_beta": Pose(0.5, 0.0, 0.15, 0.0), "rover_alpha": Pose(0.0, 1.0, 0.11, 0.0)},
    )
    helper = MarionetteSimHelper(backend)
    profile = ChaosProfile(
        name="all_visuals",
        seed=42,
        network=NetworkFaultConfig(blackout_windows=(SimWindow(0.0, 5.0),)),
        actuation=ActuationChaosConfig(velocity_scale=0.5),
        laser_scan=LaserScanChaosConfig(occluded_sectors_rad=((-0.5, 0.5),)),
    )
    with helper.chaos(profile) as session, helper.step("trigger chaos visuals"):
        session.skid_entity("rover_beta", dx=-0.3, dy=0.0, dyaw=0.0)
        session.apply_wrench("rover_beta", force_xyz=(-5.0, 0.0, 0.0))
        session.spawn_obstacle(
            "beacon_occluder", Pose(1.0, 0.65, 0.45, 0.0), (0.15, 0.6, 0.9), static=True
        )
        helper.wait_sim(0.2)
        poses = backend.poses
        overlays = session.active_overlays(poses)
        kinds = {ov["kind"] for ov in overlays}
        assert "skid" in kinds
        assert "wrench" in kinds
        assert "sightline" in kinds
        assert "lidar_blind" in kinds
        assert "banner" in kinds
        chaos_frames = [f for f in helper.evidence_recorder.frames if f.step_event == "chaos"]
        assert len(chaos_frames) >= 1
        assert any(f.hold_s >= 0.8 and f.keyframe for f in chaos_frames)


def test_chaos_session_emits_estimated_poses_when_odom_slip_active() -> None:
    from romarionette.core.sim.chaos import OdomSlipConfig

    backend = FakeSimBackend(
        sim_t=0.0,
        dt=0.1,
        poses={"rover_beta": Pose(1.0, 0.0, 0.15, 0.0)},
    )
    helper = MarionetteSimHelper(backend)
    profile = ChaosProfile(
        name="slip_dual_pose",
        seed=42,
        odom_slip=OdomSlipConfig(
            linear_scale=0.7,
            skid_offset_xy_yaw=(-0.25, 0.1, 0.08),
        ),
    )
    with helper.chaos(profile) as session:
        # Stationary at anchor -> zero error (no redundant ghost box).
        assert session.estimated_poses(backend.poses) == {}
        # Move rover_beta 0.4m forward -> encoder lags at 0.7x (1.0 + 0.28 = 1.28m).
        backend.poses["rover_beta"] = Pose(1.4, 0.0, 0.15, 0.0)
        est = session.estimated_poses(backend.poses)
        assert "rover_beta" in est
        assert est["rover_beta"].x == pytest.approx(1.28)
        assert est["rover_beta"].y == pytest.approx(0.0)
        helper.capture_evidence_frame(caption="dual pose")
    recorded = helper.evidence_recorder.frames[-1]
    assert "rover_beta" in recorded.estimated_poses
    assert recorded.estimated_poses["rover_beta"].x == pytest.approx(1.28)
