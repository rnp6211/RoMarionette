"""Hardware target export utilities: udev rules, model checksums, package filtering, and manifests."""

from __future__ import annotations

import fnmatch
import hashlib
from pathlib import Path, PurePosixPath

from romarionette.core.schema import MarionetteConfig, RobotConfig

_HASH_CHUNK_SIZE = 65536


def _infer_subsystem(device_path: str, kernel: str) -> str:
    """Infer the Linux udev subsystem from a device path and kernel node name."""
    if kernel.startswith("tty"):
        return "tty"
    if kernel.startswith("video"):
        return "video4linux"
    if kernel.startswith("hidraw"):
        return "hidraw"
    if "/input/" in device_path or kernel.startswith(("js", "event")):
        return "input"
    return "tty"


def generate_udev_rules(robot: RobotConfig) -> str:
    """Generate persistent udev rule lines for configured robot devices with symlinks."""
    lines: list[str] = []
    for device in robot.devices:
        if device.symlink is None:
            continue
        symlink_name = device.symlink.strip().removeprefix("/dev/").strip("/")
        kernel = PurePosixPath(device.path.strip()).name
        if not symlink_name or not kernel:
            continue

        subsystem = _infer_subsystem(device.path, kernel)
        parts = [
            f'SUBSYSTEM=="{subsystem}"',
            f'KERNEL=="{kernel}"',
            f'SYMLINK+="{symlink_name}"',
        ]
        if device.latency_ms is not None:
            parts.append(f'ATTR{{latency_timer}}="{device.latency_ms}"')
        lines.append(", ".join(parts))

    return "\n".join(lines)


def verify_model_sha256(model_path: Path, expected_sha256: str) -> bool:
    """Compute the SHA-256 hex digest of ``model_path`` and compare case-insensitively."""
    digest = hashlib.sha256()
    with model_path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest().lower() == expected_sha256.strip().lower()


def filter_robot_packages(robot: RobotConfig, all_packages: list[str]) -> list[str]:
    """Return sorted unique packages for ``robot`` excluding ``robot.exclude`` patterns."""
    candidates = robot.packages if robot.packages else all_packages
    filtered = {
        pkg
        for pkg in candidates
        if not any(fnmatch.fnmatchcase(pkg, pattern) for pattern in robot.exclude)
    }
    return sorted(filtered)


def build_export_manifest(robot_id: str, config: MarionetteConfig) -> dict[str, object]:
    """Build a JSON-serializable export manifest dictionary for ``robot_id``."""
    robot = config.robots[robot_id]
    all_packages = sorted(
        {pkg for subsystem in config.subsystems.values() for pkg in subsystem.packages}
    )
    return {
        "robot_id": robot_id,
        "board": robot.board,
        "arch": robot.arch,
        "ros_base": robot.ros_base,
        "packages": filter_robot_packages(robot, all_packages),
        "udev_rules": generate_udev_rules(robot),
        "gpu": robot.gpu,
        "agent_port": robot.agent_port,
    }


__all__ = [
    "build_export_manifest",
    "filter_robot_packages",
    "generate_udev_rules",
    "verify_model_sha256",
]
