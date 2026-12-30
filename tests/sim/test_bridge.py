"""Unit tests for Gazebo SimBridgeClient discrete perturbation commands."""

from __future__ import annotations

import logging
import subprocess

import pytest

from romarionette.core.sim.bridge import Pose, SimBridgeClient


class _FakeRunner:
    """Subprocess runner stub capturing exact commands and returning configurable output."""

    def __init__(
        self,
        *,
        returncode: int = 0,
        stdout: str = "data: true\n",
        stderr: str = "",
    ) -> None:
        self.commands: list[list[str]] = []
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr

    def __call__(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(list(cmd))
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=self.returncode,
            stdout=self.stdout,
            stderr=self.stderr,
        )


@pytest.mark.parametrize(
    ("ros_distro", "cli_bin", "msgs_prefix"),
    [
        ("humble", "ign", "ignition.msgs"),
        ("jazzy", "gz", "gz.msgs"),
    ],
)
def test_bridge_spawn_remove_wrench_and_skid_commands(
    ros_distro: str,
    cli_bin: str,
    msgs_prefix: str,
) -> None:
    """Verify exact ign/gz service commands for spawn, remove, wrench, and skid."""
    runner = _FakeRunner()
    client = SimBridgeClient("arena_world", runner=runner, ros_distro=ros_distro)

    # 1. spawn_box_obstacle
    ok_spawn = client.spawn_box_obstacle(
        "box_1",
        Pose(x=1.5, y=-2.0, z=0.25, yaw=0.5),
        size_xyz=(0.6, 0.8, 0.5),
        static=False,
        color_rgba=(0.1, 0.2, 0.3, 0.9),
    )
    assert ok_spawn is True
    spawn_cmd = runner.commands[-1]
    assert spawn_cmd[:4] == [cli_bin, "service", "-s", "/world/arena_world/create"]
    assert spawn_cmd[spawn_cmd.index("--reqtype") + 1] == f"{msgs_prefix}.EntityFactory"
    assert spawn_cmd[spawn_cmd.index("--reptype") + 1] == f"{msgs_prefix}.Boolean"
    spawn_req = spawn_cmd[spawn_cmd.index("--req") + 1]
    assert "box_1" in spawn_req
    assert "<static>false</static>" in spawn_req
    assert "<pose>1.5 -2.0 0.25 0 0 0.5</pose>" in spawn_req
    assert "<size>0.6 0.8 0.5</size>" in spawn_req
    assert "0.1 0.2 0.3 0.9" in spawn_req

    # 2. remove_entity
    ok_remove = client.remove_entity("box_1")
    assert ok_remove is True
    remove_cmd = runner.commands[-1]
    assert remove_cmd[:4] == [cli_bin, "service", "-s", "/world/arena_world/remove"]
    assert remove_cmd[remove_cmd.index("--reqtype") + 1] == f"{msgs_prefix}.Entity"
    assert remove_cmd[remove_cmd.index("--reptype") + 1] == f"{msgs_prefix}.Boolean"
    remove_req = remove_cmd[remove_cmd.index("--req") + 1]
    assert 'name: "box_1"' in remove_req
    assert "type: MODEL" in remove_req

    # 3. apply_wrench (publishes EntityWrench topic)
    ok_wrench = client.apply_wrench(
        "rover_01",
        force_xyz=(12.5, -3.0, 0.0),
        torque_xyz=(0.0, 0.0, 4.2),
    )
    assert ok_wrench is True
    wrench_cmd = runner.commands[-1]
    assert wrench_cmd[:6] == [
        cli_bin,
        "topic",
        "-t",
        "/world/arena_world/wrench",
        "-m",
        f"{msgs_prefix}.EntityWrench",
    ]
    assert wrench_cmd[6] == "-p"
    wrench_req = wrench_cmd[7]
    assert 'name: "rover_01"' in wrench_req
    assert "type: MODEL" in wrench_req
    assert "force: {x: 12.5, y: -3.0, z: 0.0}" in wrench_req
    assert "torque: {x: 0.0, y: 0.0, z: 4.2}" in wrench_req

    # 4. skid_entity delegates to set_entity_pose with displaced pose
    ok_skid = client.skid_entity(
        "rover_01",
        Pose(x=1.0, y=2.0, z=0.1, yaw=0.25),
        dx=0.3,
        dy=-0.4,
        dyaw=0.15,
    )
    assert ok_skid is True
    skid_cmd = runner.commands[-1]
    assert skid_cmd[:4] == [cli_bin, "service", "-s", "/world/arena_world/set_pose"]
    assert skid_cmd[skid_cmd.index("--reqtype") + 1] == f"{msgs_prefix}.Pose"
    assert skid_cmd[skid_cmd.index("--reptype") + 1] == f"{msgs_prefix}.Boolean"
    skid_req = skid_cmd[skid_cmd.index("--req") + 1]
    assert 'name: "rover_01"' in skid_req
    assert "position: {x: 1.3, y: 1.6, z: 0.1}" in skid_req


def test_bridge_logs_actionable_warnings_on_failure(caplog: pytest.LogCaptureFixture) -> None:
    """Spawn and wrench failures log warnings naming the required Gazebo plugins."""
    runner_false = _FakeRunner(returncode=0, stdout="data: false\n")
    client_false = SimBridgeClient("arena_world", runner=runner_false, ros_distro="humble")
    runner_err = _FakeRunner(returncode=1, stdout="", stderr="topic publish failed\n")
    client_err = SimBridgeClient("arena_world", runner=runner_err, ros_distro="humble")

    with caplog.at_level(logging.WARNING):
        assert client_false.spawn_box_obstacle("box_1", Pose(0.0, 0.0), (1.0, 1.0, 1.0)) is False
        assert client_err.apply_wrench("rover_01", force_xyz=(5.0, 0.0, 0.0)) is False

    text = caplog.text
    assert "ignition-gazebo-user-commands-system" in text
    assert "gz-sim-user-commands-system" in text
    assert "ignition-gazebo-apply-link-wrench-system" in text
    assert "gz-sim-apply-link-wrench-system" in text


def test_bridge_service_timeout_in_stderr_returns_false() -> None:
    """A timed-out ign service call exiting 0 with empty stdout must return False."""
    runner = _FakeRunner(returncode=0, stdout="", stderr="Service call timed out\n")
    client = SimBridgeClient("arena_world", runner=runner, ros_distro="humble")
    assert client.pause() is False
