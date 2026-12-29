"""Gazebo transport bridge command builder and simulation control client."""

import math
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_SERVICE_TIMEOUT_MS = 5000
_FALSE_REPLY_RE = re.compile(r"\bdata\s*:\s*false\b", re.IGNORECASE)
_TRUE_REPLY_RE = re.compile(r"\bdata\s*:\s*true\b", re.IGNORECASE)

Runner = Callable[[list[str]], subprocess.CompletedProcess[Any]]


@dataclass(frozen=True, slots=True)
class _GazeboFlavor:
    """Distro-specific Gazebo CLI binary and protobuf message namespace."""

    cli_binary: str
    msgs_prefix: str


_DISTRO_FLAVORS: dict[str, _GazeboFlavor] = {
    "humble": _GazeboFlavor(cli_binary="ign", msgs_prefix="ignition.msgs"),
    "jazzy": _GazeboFlavor(cli_binary="gz", msgs_prefix="gz.msgs"),
    "lyrical": _GazeboFlavor(cli_binary="gz", msgs_prefix="gz.msgs"),
}


@dataclass(frozen=True, slots=True)
class Pose:
    """Immutable 3D entity pose with planar yaw rotation in radians."""

    x: float
    y: float
    z: float = 0.0
    yaw: float = 0.0


def _require_non_empty(value: str, field_name: str) -> str:
    """Validate that ``value`` is a non-empty string and return it stripped."""
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string.")
    return cleaned


def _resolve_flavor(ros_distro: str) -> _GazeboFlavor:
    """Resolve the Gazebo CLI binary and message namespace for ``ros_distro``."""
    normalized = ros_distro.strip().lower()
    flavor = _DISTRO_FLAVORS.get(normalized)
    if flavor is None:
        supported = ", ".join(sorted(_DISTRO_FLAVORS))
        raise ValueError(f"Unsupported ROS distro {ros_distro!r}. Expected one of: {supported}.")
    return flavor


def _default_runner(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a Gazebo CLI command and capture text output without raising on failure."""
    return subprocess.run(cmd, check=False, capture_output=True, text=True)


def _escape_proto_string(value: str) -> str:
    """Escape backslashes and double quotes for protobuf text-format string literals."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _yaw_to_quaternion(yaw: float) -> tuple[float, float, float, float]:
    """Convert a planar yaw angle in radians to an ``(x, y, z, w)`` quaternion."""
    half_yaw = yaw * 0.5
    return (0.0, 0.0, math.sin(half_yaw), math.cos(half_yaw))


def _parse_boolean_result(result: subprocess.CompletedProcess[Any]) -> bool:
    """Interpret a Gazebo ``Boolean`` service call result as a Python ``bool``."""
    if result.returncode != 0:
        return False

    raw_stdout = result.stdout
    if raw_stdout is None:
        stdout = ""
    elif isinstance(raw_stdout, bytes):
        stdout = raw_stdout.decode("utf-8", errors="replace")
    else:
        stdout = str(raw_stdout)

    stripped = stdout.strip()
    if not stripped:
        return True
    if _FALSE_REPLY_RE.search(stripped):
        return False
    return bool(_TRUE_REPLY_RE.search(stripped))


def build_bridge_command(world_name: str, ros_distro: str = "humble") -> list[str]:
    """Return the sidecar ``ros2 run ros_gz_bridge parameter_bridge`` command.

    Bridges ``/world/<world_name>/control``, ``/world/<world_name>/set_pose``,
    and ``/clock`` for the target ROS 2 distribution.
    """
    world = _require_non_empty(world_name, "world_name")
    flavor = _resolve_flavor(ros_distro)
    return [
        "ros2",
        "run",
        "ros_gz_bridge",
        "parameter_bridge",
        f"/world/{world}/control@ros_gz_interfaces/srv/ControlWorld",
        f"/world/{world}/set_pose@ros_gz_interfaces/srv/SetEntityPose",
        f"/clock@rosgraph_msgs/msg/Clock[{flavor.msgs_prefix}.Clock",
    ]


class SimBridgeClient:
    """Control-plane client for pausing, unpausing, and teleporting entities in Gazebo."""

    def __init__(
        self,
        world_name: str,
        *,
        runner: Runner | None = None,
        ros_distro: str = "humble",
    ) -> None:
        self.world_name = _require_non_empty(world_name, "world_name")
        self.ros_distro = ros_distro.strip().lower()
        self._flavor = _resolve_flavor(self.ros_distro)
        self._runner: Runner = runner if runner is not None else _default_runner

    def _call_service(
        self,
        service_suffix: str,
        req_type: str,
        rep_type: str,
        req_payload: str,
    ) -> bool:
        cmd = [
            self._flavor.cli_binary,
            "service",
            "-s",
            f"/world/{self.world_name}/{service_suffix}",
            "--reqtype",
            f"{self._flavor.msgs_prefix}.{req_type}",
            "--reptype",
            f"{self._flavor.msgs_prefix}.{rep_type}",
            "--timeout",
            str(_SERVICE_TIMEOUT_MS),
            "--req",
            req_payload,
        ]
        return _parse_boolean_result(self._runner(cmd))

    def _set_paused(self, *, paused: bool) -> bool:
        payload = f"pause: {'true' if paused else 'false'}"
        return self._call_service("control", "WorldControl", "Boolean", payload)

    def pause(self) -> bool:
        """Pause simulation physics via ``/world/<world_name>/control``."""
        return self._set_paused(paused=True)

    def unpause(self) -> bool:
        """Resume simulation physics via ``/world/<world_name>/control``."""
        return self._set_paused(paused=False)

    def set_entity_pose(self, entity_name: str, pose: Pose) -> bool:
        """Set an entity's 3D pose via ``/world/<world_name>/set_pose``."""
        entity = _require_non_empty(entity_name, "entity_name")
        qx, qy, qz, qw = _yaw_to_quaternion(pose.yaw)
        escaped_name = _escape_proto_string(entity)
        payload = (
            f'name: "{escaped_name}", '
            f"position: {{x: {pose.x}, y: {pose.y}, z: {pose.z}}}, "
            f"orientation: {{x: {qx}, y: {qy}, z: {qz}, w: {qw}}}"
        )
        return self._call_service("set_pose", "Pose", "Boolean", payload)

    def spawn_box_obstacle(
        self,
        name: str,
        pose: Pose,
        size: tuple[float, float, float] = (0.5, 0.5, 1.0),
        *,
        static: bool = True,
    ) -> bool:
        """Spawn a box obstacle SDF model via ``/world/<world_name>/create``."""
        entity = _require_non_empty(name, "name")
        sx, sy, sz = size
        static_str = "true" if static else "false"
        sdf = (
            f'<sdf version="1.8"><model name="{entity}">'
            f"<static>{static_str}</static>"
            f"<pose>{pose.x} {pose.y} {pose.z} 0 0 {pose.yaw}</pose>"
            '<link name="link"><collision name="col"><geometry>'
            f"<box><size>{sx} {sy} {sz}</size></box>"
            "</geometry></collision></link></model></sdf>"
        )
        escaped_sdf = _escape_proto_string(sdf)
        payload = f'sdf: "{escaped_sdf}"'
        return self._call_service("create", "EntityFactory", "Boolean", payload)

    def remove_entity(self, name: str) -> bool:
        """Remove a model entity from the world via ``/world/<world_name>/remove``."""
        entity = _require_non_empty(name, "name")
        escaped_name = _escape_proto_string(entity)
        payload = f'name: "{escaped_name}", type: MODEL'
        return self._call_service("remove", "Entity", "Boolean", payload)
