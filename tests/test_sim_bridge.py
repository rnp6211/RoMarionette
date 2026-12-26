"""Unit tests for the Gazebo simulation bridge client and command builder."""

import math
import re
import subprocess
from dataclasses import FrozenInstanceError

import pytest

from romarionette.core.sim_bridge import Pose, SimBridgeClient, build_bridge_command


class _RecordingRunner:
    """Fake subprocess runner recording invoked commands and returning a canned result."""

    def __init__(
        self, returncode: int = 0, stdout: str | None = "data: true\n", stderr: str = ""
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
            stdout=self.stdout,  # type: ignore[arg-type]
            stderr=self.stderr,
        )


def test_pose_defaults_and_frozen() -> None:
    pose = Pose(x=1.0, y=-3.5)
    assert pose.x == 1.0
    assert pose.y == -3.5
    assert pose.z == 0.0
    assert pose.yaw == 0.0

    with pytest.raises(FrozenInstanceError):
        pose.x = 2.0  # type: ignore[misc]


def test_build_bridge_command_humble_defaults() -> None:
    cmd = build_bridge_command("field_world")
    assert cmd[:4] == ["ros2", "run", "ros_gz_bridge", "parameter_bridge"]
    assert "/world/field_world/control@ros_gz_interfaces/srv/ControlWorld" in cmd
    assert "/world/field_world/set_pose@ros_gz_interfaces/srv/SetEntityPose" in cmd
    assert "/clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock" in cmd


@pytest.mark.parametrize("ros_distro", ["jazzy", "lyrical"])
def test_build_bridge_command_gz_distros(ros_distro: str) -> None:
    cmd = build_bridge_command("arena", ros_distro=ros_distro)
    assert cmd[:4] == ["ros2", "run", "ros_gz_bridge", "parameter_bridge"]
    assert "/world/arena/control@ros_gz_interfaces/srv/ControlWorld" in cmd
    assert "/world/arena/set_pose@ros_gz_interfaces/srv/SetEntityPose" in cmd
    assert "/clock@rosgraph_msgs/msg/Clock[gz.msgs.Clock" in cmd


def test_build_bridge_command_validation() -> None:
    with pytest.raises(ValueError, match="world_name"):
        build_bridge_command("   ")
    with pytest.raises(ValueError, match="ros_distro|ROS distro"):
        build_bridge_command("field_world", ros_distro="foxy")


def test_pause_and_unpause_humble_uses_ign() -> None:
    runner = _RecordingRunner(returncode=0, stdout="data: true\n")
    client = SimBridgeClient("field_world", runner=runner, ros_distro="humble")

    assert client.pause() is True
    assert client.unpause() is True
    assert len(runner.commands) == 2

    pause_cmd, unpause_cmd = runner.commands
    assert pause_cmd[0] == "ign"
    assert pause_cmd[1:4] == ["service", "-s", "/world/field_world/control"]
    assert "--reqtype" in pause_cmd
    assert pause_cmd[pause_cmd.index("--reqtype") + 1] == "ignition.msgs.WorldControl"
    assert pause_cmd[pause_cmd.index("--reptype") + 1] == "ignition.msgs.Boolean"
    assert pause_cmd[pause_cmd.index("--req") + 1] == "pause: true"

    assert unpause_cmd[0] == "ign"
    assert unpause_cmd[unpause_cmd.index("--req") + 1] == "pause: false"


@pytest.mark.parametrize("ros_distro", ["jazzy", "lyrical"])
def test_pause_and_unpause_jazzy_and_lyrical_use_gz(ros_distro: str) -> None:
    runner = _RecordingRunner(returncode=0, stdout="data: true\n")
    client = SimBridgeClient("sim_world", runner=runner, ros_distro=ros_distro)

    assert client.pause() is True
    assert client.unpause() is True

    pause_cmd, unpause_cmd = runner.commands
    assert pause_cmd[0] == "gz"
    assert pause_cmd[1:4] == ["service", "-s", "/world/sim_world/control"]
    assert pause_cmd[pause_cmd.index("--reqtype") + 1] == "gz.msgs.WorldControl"
    assert pause_cmd[pause_cmd.index("--reptype") + 1] == "gz.msgs.Boolean"
    assert pause_cmd[pause_cmd.index("--req") + 1] == "pause: true"

    assert unpause_cmd[0] == "gz"
    assert unpause_cmd[unpause_cmd.index("--req") + 1] == "pause: false"


def test_set_entity_pose_formatting_and_quaternion() -> None:
    runner = _RecordingRunner(returncode=0, stdout="data: true\n")
    client = SimBridgeClient("field_world", runner=runner, ros_distro="jazzy")

    pose = Pose(x=1.5, y=-2.25, z=0.4, yaw=math.pi / 2)
    assert client.set_entity_pose("rover_01", pose) is True

    assert len(runner.commands) == 1
    cmd = runner.commands[0]
    assert cmd[0] == "gz"
    assert cmd[1:4] == ["service", "-s", "/world/field_world/set_pose"]
    assert cmd[cmd.index("--reqtype") + 1] == "gz.msgs.Pose"
    assert cmd[cmd.index("--reptype") + 1] == "gz.msgs.Boolean"

    req = cmd[cmd.index("--req") + 1]
    assert 'name: "rover_01"' in req
    assert "position: {x: 1.5, y: -2.25, z: 0.4}" in req

    match = re.search(
        r"orientation:\s*\{x:\s*([^,]+),\s*y:\s*([^,]+),\s*z:\s*([^,]+),\s*w:\s*([^}]+)\}",
        req,
    )
    assert match is not None
    qx, qy, qz, qw = (float(group) for group in match.groups())
    assert math.isclose(qx, 0.0, abs_tol=1e-12)
    assert math.isclose(qy, 0.0, abs_tol=1e-12)
    assert math.isclose(qz, math.sin(math.pi / 4), rel_tol=1e-9, abs_tol=1e-12)
    assert math.isclose(qw, math.cos(math.pi / 4), rel_tol=1e-9, abs_tol=1e-12)


def test_set_entity_pose_humble_and_validation() -> None:
    runner = _RecordingRunner(returncode=0, stdout="data: true\n")
    client = SimBridgeClient("field_world", runner=runner, ros_distro="humble")

    assert client.set_entity_pose('bot_"1"', Pose(x=0.0, y=0.0)) is True
    cmd = runner.commands[0]
    assert cmd[0] == "ign"
    assert cmd[cmd.index("--reqtype") + 1] == "ignition.msgs.Pose"
    req = cmd[cmd.index("--req") + 1]
    assert r'name: "bot_\"1\""' in req
    assert "orientation: {x: 0.0, y: 0.0, z: 0.0, w: 1.0}" in req

    with pytest.raises(ValueError, match="entity_name"):
        client.set_entity_pose("", Pose(x=0.0, y=0.0))


@pytest.mark.parametrize(
    ("returncode", "stdout", "expected"),
    [
        (0, "data: true\n", True),
        (0, "data: TRUE\r\n", True),
        (0, "", True),
        (0, None, True),
        (0, "data: false\n", False),
        (0, "data: False", False),
        (0, "Service call timed out\n", False),
        (1, "data: true\n", False),
        (2, "", False),
    ],
)
def test_boolean_return_handling(
    returncode: int,
    stdout: str | None,
    expected: bool,
) -> None:
    runner = _RecordingRunner(returncode=returncode, stdout=stdout)
    client = SimBridgeClient("field_world", runner=runner, ros_distro="humble")

    assert client.pause() is expected
    assert client.unpause() is expected
    assert client.set_entity_pose("rover", Pose(x=1.0, y=2.0)) is expected


def test_spawn_box_obstacle_builds_create_service_command() -> None:
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="data: true\n", stderr="")

    client = SimBridgeClient("field_world", runner=fake_runner, ros_distro="humble")
    assert client.spawn_box_obstacle("crate_1", Pose(1.0, 2.0, 0.5, 0.0), (0.4, 0.4, 1.0))
    assert len(calls) == 1
    assert "/world/field_world/create" in calls[0]
    assert any("crate_1" in part and "0.4 0.4 1.0" in part for part in calls[0])


def test_remove_entity_builds_remove_service_command() -> None:
    calls: list[list[str]] = []

    def fake_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="data: true\n", stderr="")

    client = SimBridgeClient("field_world", runner=fake_runner, ros_distro="jazzy")
    assert client.remove_entity("crate_1")
    assert len(calls) == 1
    assert "/world/field_world/remove" in calls[0]
    assert any('name: "crate_1"' in part and "type: MODEL" in part for part in calls[0])
