"""Hardware target export utilities: udev rules, model checksums, package filtering, and bundles."""

from __future__ import annotations

import fnmatch
import gzip
import hashlib
import json
import shlex
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from ruamel.yaml import YAML

from romarionette.core.schema import MarionetteConfig, RobotConfig

_HASH_CHUNK_SIZE = 65536
_REMOTE_ROOT = "/opt/marionette"
_REMOTE_CURRENT_LINK = f"{_REMOTE_ROOT}/current"
_REMOTE_NEXT_LINK = f"{_REMOTE_ROOT}/.current.next"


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


def _render_systemd_unit(robot_id: str, config: MarionetteConfig, robot: RobotConfig) -> str:
    """Render a systemd service unit with explicit ROS base and workspace overlay sourcing."""
    ros_distro = config.target.ros_distro
    overlay_setup = f"{_REMOTE_CURRENT_LINK}/install/setup.bash"
    exec_cmd = (
        f"set -e; source /opt/ros/{ros_distro}/setup.bash; "
        f"if [ -f {overlay_setup} ]; then source {overlay_setup}; fi; "
        f"exec romarionette agent --port {robot.agent_port}"
    )
    lines = [
        "[Unit]",
        f"Description=Marionette hardware runtime for {robot_id} ({config.project})",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={_REMOTE_CURRENT_LINK}",
        f"Environment=ROS_DISTRO={ros_distro}",
        f"Environment=MARIONETTE_ROBOT_ID={robot_id}",
        f"Environment=MARIONETTE_AGENT_PORT={robot.agent_port}",
        f"ExecStart=/bin/bash -lc '{exec_cmd}'",
        "Restart=on-failure",
        "RestartSec=5",
        "",
        "[Install]",
        "WantedBy=multi-user.target",
    ]
    return "\n".join(lines) + "\n"


def _write_deterministic_tar_gz(archive_path: Path, files: list[Path]) -> None:
    """Write a reproducible gzip-compressed tar archive containing ``files``."""

    def _normalize_member(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = 0
        info.gid = 0
        info.uname = "root"
        info.gname = "root"
        info.mtime = 0
        return info

    with (
        archive_path.open("wb") as raw_handle,
        gzip.GzipFile(fileobj=raw_handle, mode="wb", mtime=0) as gz_handle,
        tarfile.open(fileobj=gz_handle, mode="w") as tar,
    ):
        for file_path in sorted(files, key=lambda path: path.name):
            tar.add(file_path, arcname=file_path.name, filter=_normalize_member)


def _resolve_ros_base_image(ros_base: str, ros_distro: str) -> str:
    """Convert a package-style ``ros_base`` name into a Docker base image reference."""
    normalized = ros_base.strip()
    if ":" in normalized or "/" in normalized:
        return normalized
    if normalized.startswith("ros-"):
        return f"ros:{normalized.removeprefix('ros-')}"
    return f"ros:{ros_distro}-ros-base"


def _render_dockerfile_hw(
    robot_id: str,
    config: MarionetteConfig,
    robot: RobotConfig,
    packages: list[str],
) -> str:
    """Render a multi-stage hardware ``Dockerfile.hw`` derived from ``robot.ros_base``."""
    ros_distro = config.target.ros_distro
    base_image = _resolve_ros_base_image(robot.ros_base, ros_distro)
    build_cmd = f"source /opt/ros/{ros_distro}/setup.bash && colcon build --install-base /opt/marionette/install"
    if packages:
        build_cmd += f" --packages-select {' '.join(packages)}"

    lines = [
        f"ARG ROS_BASE={base_image}",
        f"# Target ros_base: {robot.ros_base}",
        "",
        "FROM ${ROS_BASE} AS builder",
        'SHELL ["/bin/bash", "-lc"]',
        "WORKDIR /opt/marionette/src",
        "COPY . /opt/marionette/src",
        f"RUN {build_cmd}",
        "",
        "FROM ${ROS_BASE} AS runtime",
        (
            f'LABEL marionette.robot_id="{robot_id}" '
            f'marionette.board="{robot.board}" '
            f'marionette.arch="{robot.arch}" '
            f'marionette.ros_base="{robot.ros_base}"'
        ),
        (
            f"ENV ROS_DISTRO={ros_distro} "
            f"MARIONETTE_ROBOT_ID={robot_id} "
            f"MARIONETTE_AGENT_PORT={robot.agent_port}"
        ),
        "WORKDIR /opt/marionette",
        "COPY --from=builder /opt/marionette/install /opt/marionette/install",
        "COPY marionette-manifest.json /opt/marionette/marionette-manifest.json",
        f"COPY 99-marionette-{robot_id}.rules /etc/udev/rules.d/99-marionette-{robot_id}.rules",
        f"EXPOSE {robot.agent_port}",
        (
            'ENTRYPOINT ["/bin/bash", "-lc", '
            f'"source /opt/ros/{ros_distro}/setup.bash && '
            'source /opt/marionette/install/setup.bash && exec \\"$@\\"", "--"]'
        ),
        f'CMD ["romarionette", "agent", "--port", "{robot.agent_port}"]',
    ]
    return "\n".join(lines) + "\n"


def _build_compose_payload(
    robot_id: str,
    config: MarionetteConfig,
    robot: RobotConfig,
) -> dict[str, Any]:
    """Build the Docker Compose specification with device mappings and optional NVIDIA GPU."""
    device_mappings: list[str] = []
    for device in robot.devices:
        if device.symlink:
            symlink_name = device.symlink.strip().removeprefix("/dev/").strip("/")
            container_path = f"/dev/{symlink_name}" if symlink_name else device.path
        else:
            container_path = device.path
        device_mappings.append(f"{device.path}:{container_path}")

    environment: dict[str, str] = {
        "ROS_DISTRO": config.target.ros_distro,
        "MARIONETTE_ROBOT_ID": robot_id,
        "MARIONETTE_AGENT_PORT": str(robot.agent_port),
    }
    service: dict[str, Any] = {
        "build": {
            "context": ".",
            "dockerfile": "Dockerfile.hw",
        },
        "container_name": f"marionette-{robot_id}",
        "restart": "unless-stopped",
        "ports": [f"{robot.agent_port}:{robot.agent_port}"],
        "environment": environment,
    }
    if device_mappings:
        service["devices"] = device_mappings

    if robot.gpu.strip().lower() == "nvidia":
        service["runtime"] = "nvidia"
        environment["NVIDIA_VISIBLE_DEVICES"] = "all"
        environment["NVIDIA_DRIVER_CAPABILITIES"] = "all"
        service["deploy"] = {
            "resources": {
                "reservations": {
                    "devices": [
                        {
                            "driver": "nvidia",
                            "count": "all",
                            "capabilities": ["gpu"],
                        }
                    ]
                }
            }
        }

    return {"services": {robot_id: service}}


def _write_lf_text(path: Path, content: str) -> None:
    """Write UTF-8 text using Unix LF line endings for Linux deployment artifacts."""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def _write_yaml(path: Path, payload: dict[str, Any]) -> None:
    """Serialize ``payload`` to ``path`` using ruamel.yaml with LF line endings."""
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        yaml.dump(payload, handle)


def write_export_bundle(
    robot_id: str,
    config: MarionetteConfig,
    output_dir: Path,
    *,
    fmt: Literal["bundle", "docker"] = "bundle",
) -> dict[str, Path]:
    """Export hardware deployment artifacts for ``robot_id`` into ``output_dir / robot_id``."""
    if robot_id not in config.robots:
        raise KeyError(robot_id)
    if fmt not in ("bundle", "docker"):
        raise ValueError(f"Unsupported export format {fmt!r}: expected 'bundle' or 'docker'.")

    robot = config.robots[robot_id]
    bundle_dir = output_dir / robot_id
    bundle_dir.mkdir(parents=True, exist_ok=True)

    manifest = build_export_manifest(robot_id, config)
    manifest_path = bundle_dir / "marionette-manifest.json"
    _write_lf_text(manifest_path, json.dumps(manifest, indent=2) + "\n")

    rules_text = generate_udev_rules(robot)
    rules_path = bundle_dir / f"99-marionette-{robot_id}.rules"
    _write_lf_text(rules_path, f"{rules_text}\n" if rules_text else "")

    artifacts: dict[str, Path] = {
        "manifest": manifest_path,
        "udev_rules": rules_path,
    }
    if fmt == "bundle":
        service_path = bundle_dir / f"romarionette-{robot_id}.service"
        _write_lf_text(service_path, _render_systemd_unit(robot_id, config, robot))
        archive_path = bundle_dir / f"{robot_id}.tar.gz"
        _write_deterministic_tar_gz(archive_path, [manifest_path, rules_path, service_path])
        artifacts["service"] = service_path
        artifacts["archive"] = archive_path
    else:
        packages = [str(pkg) for pkg in manifest["packages"]]  # type: ignore[attr-defined]
        dockerfile_path = bundle_dir / "Dockerfile.hw"
        _write_lf_text(
            dockerfile_path,
            _render_dockerfile_hw(robot_id, config, robot, packages),
        )
        compose_path = bundle_dir / "docker-compose.hw.yml"
        _write_yaml(compose_path, _build_compose_payload(robot_id, config, robot))
        artifacts["dockerfile"] = dockerfile_path
        artifacts["compose"] = compose_path

    return artifacts


def build_deploy_plan(robot_id: str, host: str, config: MarionetteConfig) -> list[str]:
    """Build deterministic atomic SSH symlink-swap deploy and remote doctor verification steps."""
    if robot_id not in config.robots:
        raise KeyError(robot_id)
    target_host = host.strip()
    if not target_host:
        raise ValueError("Deploy target host must be a non-empty string.")

    manifest = build_export_manifest(robot_id, config)
    canonical_manifest = json.dumps(
        manifest,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    release_hash = hashlib.sha256(canonical_manifest.encode("utf-8")).hexdigest()[:12]
    release_dir = f"{_REMOTE_ROOT}/releases/{robot_id}-{release_hash}"
    quoted_host = shlex.quote(target_host)
    archive_name = f"{robot_id}.tar.gz"

    return [
        f"ssh {quoted_host} mkdir -p {release_dir}",
        f"scp {robot_id}/{archive_name} {quoted_host}:{release_dir}/{archive_name}",
        f"ssh {quoted_host} tar -xzf {release_dir}/{archive_name} -C {release_dir}",
        (
            f"ssh {quoted_host} "
            f"'ln -sfn {release_dir} {_REMOTE_NEXT_LINK} && "
            f"mv -Tf {_REMOTE_NEXT_LINK} {_REMOTE_CURRENT_LINK}'"
        ),
        f"ssh {quoted_host} 'cd {_REMOTE_CURRENT_LINK} && romarionette doctor --profile hw'",
    ]


__all__ = [
    "build_deploy_plan",
    "build_export_manifest",
    "filter_robot_packages",
    "generate_udev_rules",
    "verify_model_sha256",
    "write_export_bundle",
]
