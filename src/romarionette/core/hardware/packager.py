"""Real deployable hardware bundle and Docker Compose packager for 1-to-n robots."""

from __future__ import annotations

import gzip
import json
import shutil
import tarfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from ruamel.yaml import YAML

from romarionette.core.hardware.dds import render_dds_config
from romarionette.core.hardware.gates import (
    ExportGateError,
    resolve_calibration_file,
    run_export_gates,
    sha256_file,
    verify_model_sha256,
)
from romarionette.core.hardware.isolation import resolve_robot_packages
from romarionette.core.workspace.codegen import compute_config_sha256
from romarionette.core.workspace.schema import MarionetteConfig, RobotConfig


def _infer_subsystem(device_path: str, kernel: str) -> str:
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
    """Generate persistent udev rules, preferring USB VID/PID/serial over ``KERNEL==``."""
    lines: list[str] = []
    for device in robot.devices:
        if device.symlink is None:
            continue
        symlink_name = device.symlink.strip().removeprefix("/dev/").strip("/")
        kernel = PurePosixPath(device.path.strip()).name
        if not symlink_name or not kernel:
            continue

        subsystem = _infer_subsystem(device.path, kernel)
        parts = [f'SUBSYSTEM=="{subsystem}"']
        if device.vendor_id and device.product_id:
            parts.append(f'ATTRS{{idVendor}}=="{device.vendor_id.strip().lower()}"')
            parts.append(f'ATTRS{{idProduct}}=="{device.product_id.strip().lower()}"')
            if device.serial:
                parts.append(f'ATTRS{{serial}}=="{device.serial.strip()}"')
        else:
            parts.append(f'KERNEL=="{kernel}"')

        parts.append(f'SYMLINK+="{symlink_name}"')
        if device.latency_ms is not None:
            parts.append(f'ATTR{{latency_timer}}="{device.latency_ms}"')
        lines.append(", ".join(parts))

    return "\n".join(lines)


def _systemd_path(remote_root: str) -> str:
    """Convert ``~/...`` to systemd user-unit specifier ``%h/...``."""
    cleaned = remote_root.rstrip("/")
    if cleaned == "~":
        return "%h"
    if cleaned.startswith("~/"):
        return f"%h/{cleaned[2:]}"
    return cleaned


def _shell_path(remote_root: str) -> str:
    """Convert ``~/...`` to POSIX shell ``$HOME/...``."""
    cleaned = remote_root.rstrip("/")
    if cleaned == "~":
        return "$HOME"
    if cleaned.startswith("~/"):
        return f"$HOME/{cleaned[2:]}"
    return cleaned


def _resolve_ros_base_image(ros_base: str, ros_distro: str) -> str:
    normalized = ros_base.strip()
    if ":" in normalized or "/" in normalized:
        return normalized
    if normalized.startswith("ros-"):
        return f"ros:{normalized.removeprefix('ros-')}"
    return f"ros:{ros_distro}-ros-base"


def _write_lf_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def _write_yaml(path: Path, payload: dict[str, Any]) -> None:
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        yaml.dump(payload, handle)


def _write_deterministic_tar_gz(
    archive_path: Path,
    files: list[Path],
    *,
    base_dir: Path,
) -> None:
    def _normalize_member(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = 0
        info.gid = 0
        info.uname = "root"
        info.gname = "root"
        info.mtime = 0
        return info

    def _arcname(file_path: Path) -> str:
        return file_path.relative_to(base_dir).as_posix()

    with (
        archive_path.open("wb") as raw_handle,
        gzip.GzipFile(fileobj=raw_handle, mode="wb", mtime=0) as gz_handle,
        tarfile.open(fileobj=gz_handle, mode="w") as tar,
    ):
        for file_path in sorted(files, key=_arcname):
            tar.add(file_path, arcname=_arcname(file_path), filter=_normalize_member)


def _copy_package_tree(src_pkg_dir: Path, dest_pkg_dir: Path) -> list[Path]:
    copied: list[Path] = []
    skip_dirs = {"__pycache__", ".pytest_cache", ".git", "build", "install", "log"}
    for item in sorted(src_pkg_dir.rglob("*")):
        if not item.is_file():
            continue
        rel = item.relative_to(src_pkg_dir)
        if any(part in skip_dirs for part in rel.parts) or item.suffix == ".pyc":
            continue
        dest = dest_pkg_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dest)
        copied.append(dest)
    return copied


def _render_start_script(
    robot_id: str,
    config: MarionetteConfig,
    robot: RobotConfig,
    *,
    dds_env: dict[str, str],
) -> str:
    ros_distro = config.target.ros_distro
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"',
        f"export ROS_DISTRO={ros_distro}",
        f"export MARIONETTE_ROBOT_ID={robot_id}",
        f"export MARIONETTE_AGENT_PORT={robot.agent_port}",
    ]
    for key, val in sorted(dds_env.items()):
        lines.append(f'export {key}="{val}"')
    lines.extend(
        [
            f"source /opt/ros/{ros_distro}/setup.bash",
            'if [ -f "${SCRIPT_DIR}/install/setup.bash" ]; then source "${SCRIPT_DIR}/install/setup.bash"; fi',
        ]
    )
    if robot.hw_launch_cmd:
        lines.extend(
            [
                f"({robot.hw_launch_cmd}) &",
                "HW_PID=$!",
                "trap 'kill \"${HW_PID}\" 2>/dev/null || true' EXIT INT TERM",
            ]
        )
    lines.append(f"exec romarionette agent --profile hw --port {robot.agent_port}")
    return "\n".join(lines) + "\n"


def _render_systemd_unit(robot_id: str, config: MarionetteConfig, robot: RobotConfig) -> str:
    ros_distro = config.target.ros_distro
    current_link = f"{_systemd_path(robot.remote_root)}/current"
    lines = [
        "[Unit]",
        f"Description=Marionette hardware runtime for {robot_id} ({config.project})",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={current_link}",
        f"Environment=ROS_DISTRO={ros_distro}",
        f"Environment=MARIONETTE_ROBOT_ID={robot_id}",
        f"Environment=MARIONETTE_AGENT_PORT={robot.agent_port}",
        f"ExecStart={current_link}/start-robot.sh",
        "Restart=on-failure",
        "RestartSec=5",
        "",
        "[Install]",
        "WantedBy=default.target",
    ]
    return "\n".join(lines) + "\n"


def _render_dockerfile_hw(
    robot_id: str,
    config: MarionetteConfig,
    robot: RobotConfig,
    packages: list[str],
    *,
    has_models: bool,
    has_calibration: bool,
    has_dds: bool,
) -> str:
    ros_distro = config.target.ros_distro
    base_image = _resolve_ros_base_image(robot.ros_base, ros_distro)
    build_cmd = (
        f"source /opt/ros/{ros_distro}/setup.bash && "
        "colcon build --install-base /opt/marionette/install"
    )
    if packages:
        build_cmd += f" --packages-select {' '.join(packages)}"

    lines = [
        f"ARG ROS_BASE={base_image}",
        f"# Target ros_base: {robot.ros_base}",
        "",
        "FROM ${ROS_BASE} AS builder",
        'SHELL ["/bin/bash", "-lc"]',
        (
            "RUN apt-get update && apt-get install -y --no-install-recommends "
            "python3-colcon-common-extensions && rm -rf /var/lib/apt/lists/*"
        ),
        "WORKDIR /opt/marionette/ws",
        "COPY src /opt/marionette/ws/src",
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
        "COPY generated /opt/marionette/generated",
        "COPY marionette-manifest.json /opt/marionette/marionette-manifest.json",
        f"COPY 99-marionette-{robot_id}.rules /etc/udev/rules.d/99-marionette-{robot_id}.rules",
        "COPY start-robot.sh /opt/marionette/start-robot.sh",
    ]
    if has_models:
        lines.append("COPY models /opt/marionette/models")
    if has_calibration:
        lines.append(
            f"COPY calibrations/{robot_id}.yaml /opt/marionette/calibrations/{robot_id}.yaml"
        )
    if has_dds:
        lines.append("COPY dds /opt/marionette/dds")
    lines.extend(
        [
            "RUN chmod +x /opt/marionette/start-robot.sh",
            f"EXPOSE {robot.agent_port}",
            'ENTRYPOINT ["/opt/marionette/start-robot.sh"]',
        ]
    )
    return "\n".join(lines) + "\n"


def _build_compose_service(
    robot_id: str,
    config: MarionetteConfig,
    robot: RobotConfig,
    *,
    build_context: str = ".",
    dds_env: dict[str, str],
) -> dict[str, Any]:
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
        **dds_env,
    }
    service: dict[str, Any] = {
        "platform": f"linux/{robot.arch}",
        "build": {
            "context": build_context,
            "dockerfile": "Dockerfile.hw",
        },
        "container_name": f"marionette-{robot_id}",
        "restart": "unless-stopped",
        "environment": environment,
    }
    if robot.dds.mode in {"shared_domain", "unicast_peers"}:
        service["network_mode"] = "host"
    else:
        service["ports"] = [f"{robot.agent_port}:{robot.agent_port}"]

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
    return service


def build_export_manifest(
    robot_id: str,
    config: MarionetteConfig,
    workspace_root: Path,
) -> dict[str, Any]:
    """Build a strict JSON-serializable export manifest for ``robot_id``."""
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    robot = config.robots[robot_id]
    resolved = resolve_robot_packages(robot_id, config, workspace_root)
    config_sha = compute_config_sha256(config)
    remote_dds_dir = f"{_shell_path(robot.remote_root)}/current/dds"
    dds_rendered = render_dds_config(robot_id, config, remote_dds_dir=remote_dds_dir)

    models_meta: dict[str, dict[str, str]] = {}
    for model_name in sorted(robot.models):
        model_cfg = config.models[model_name]
        models_meta[model_name] = {
            "path": model_cfg.path,
            "sha256": model_cfg.sha256.strip().lower(),
        }

    manifest: dict[str, Any] = {
        "robot_id": robot_id,
        "board": robot.board,
        "arch": robot.arch,
        "ros_base": robot.ros_base,
        "remote_root": robot.remote_root,
        "config_sha256": config_sha,
        "hw_launch_cmd": robot.hw_launch_cmd,
        "packages": resolved.packages,
        "isolation": {
            "workspace_bucket": robot.workspace_bucket or robot_id,
            "shared_packages": resolved.shared_packages,
            "excluded_packages": resolved.excluded_packages,
        },
        "models": models_meta,
        "dds": {
            "mode": robot.dds.mode,
            "rmw": robot.dds.rmw,
            "domain_id": robot.dds.domain_id,
            "peers": list(robot.dds.peers),
            "filename": dds_rendered.filename,
        },
        "udev_rules": generate_udev_rules(robot),
        "gpu": robot.gpu,
        "agent_port": robot.agent_port,
        "performance_budgets": config.performance_budgets.model_dump(mode="json"),
    }
    cal_path = resolve_calibration_file(robot_id, config, workspace_root)
    if cal_path is not None:
        manifest["calibration"] = f"calibrations/{robot_id}.yaml"
        manifest["calibration_sha256"] = sha256_file(cal_path)
    return manifest


def write_export_bundle(
    robot_id: str,
    config: MarionetteConfig,
    output_dir: Path,
    *,
    workspace_root: Path,
    fmt: Literal["bundle", "docker"] = "bundle",
    verify_gates: bool = True,
    skip_audit: bool = False,
) -> dict[str, Path]:
    """Export a real, isolated deployable hardware bundle or Docker context for ``robot_id``."""
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    if fmt not in ("bundle", "docker"):
        raise ValueError(f"Unsupported export format {fmt!r}: expected 'bundle' or 'docker'.")

    gate_report = run_export_gates(robot_id, config, workspace_root, skip_audit=skip_audit)
    if verify_gates and not gate_report.passed:
        raise ExportGateError(gate_report)

    robot = config.robots[robot_id]
    resolved = resolve_robot_packages(robot_id, config, workspace_root)
    manifest = build_export_manifest(robot_id, config, workspace_root)
    cal_src = resolve_calibration_file(robot_id, config, workspace_root)

    bundle_dir = output_dir / robot_id
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir(parents=True, exist_ok=True)

    gates_path = bundle_dir / "export_gates.json"
    _write_lf_text(gates_path, json.dumps(gate_report.to_dict(), indent=2) + "\n")

    manifest_path = bundle_dir / "marionette-manifest.json"
    _write_lf_text(manifest_path, json.dumps(manifest, indent=2) + "\n")

    rules_text = generate_udev_rules(robot)
    rules_path = bundle_dir / f"99-marionette-{robot_id}.rules"
    _write_lf_text(rules_path, f"{rules_text}\n" if rules_text else "")

    artifacts: dict[str, Path] = {
        "gates": gates_path,
        "manifest": manifest_path,
        "udev_rules": rules_path,
    }
    archive_files: list[Path] = [gates_path, manifest_path, rules_path]

    # 1. Copy strictly isolated ROS package trees.
    for pkg_name, pkg_src in sorted(resolved.package_paths.items()):
        archive_files.extend(_copy_package_tree(pkg_src, bundle_dir / "src" / pkg_name))

    # 2. Copy generated SSoT files (ROS params, marionette_config.h, marionette_topics.py).
    gen_src = workspace_root / ".marionette" / "generated"
    if gen_src.is_dir():
        for item in sorted(gen_src.rglob("*")):
            if item.is_file():
                dest = bundle_dir / "generated" / item.relative_to(gen_src)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, dest)
                archive_files.append(dest)

    # 3. Copy verified ML models assigned to this robot.
    has_models = False
    for model_name in sorted(robot.models):
        model_cfg = config.models[model_name]
        model_src = workspace_root / model_cfg.path
        if model_src.is_file():
            dest = bundle_dir / model_cfg.path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(model_src, dest)
            archive_files.append(dest)
            has_models = True

    # 4. Copy calibration file if present.
    has_calibration = False
    if cal_src is not None:
        cal_dest = bundle_dir / f"calibrations/{robot_id}.yaml"
        cal_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cal_src, cal_dest)
        artifacts["calibration"] = cal_dest
        archive_files.append(cal_dest)
        has_calibration = True

    # 5. Optional DDS config XML.
    dds_dir = (
        "/opt/marionette/dds"
        if fmt == "docker"
        else f"{_shell_path(robot.remote_root)}/current/dds"
    )
    dds_rendered = render_dds_config(robot_id, config, remote_dds_dir=dds_dir)
    has_dds = False
    if dds_rendered.filename and dds_rendered.xml_content:
        dds_path = bundle_dir / "dds" / dds_rendered.filename
        _write_lf_text(dds_path, dds_rendered.xml_content)
        artifacts["dds"] = dds_path
        archive_files.append(dds_path)
        has_dds = True

    # 6. Launcher script.
    start_path = bundle_dir / "start-robot.sh"
    _write_lf_text(
        start_path,
        _render_start_script(robot_id, config, robot, dds_env=dds_rendered.env_vars),
    )
    start_path.chmod(0o755)
    artifacts["start_script"] = start_path
    archive_files.append(start_path)

    if fmt == "bundle":
        service_path = bundle_dir / f"romarionette-{robot_id}.service"
        _write_lf_text(service_path, _render_systemd_unit(robot_id, config, robot))
        archive_files.append(service_path)
        archive_path = bundle_dir / f"{robot_id}.tar.gz"
        _write_deterministic_tar_gz(archive_path, archive_files, base_dir=bundle_dir)
        artifacts["service"] = service_path
        artifacts["archive"] = archive_path
    else:
        dockerfile_path = bundle_dir / "Dockerfile.hw"
        _write_lf_text(
            dockerfile_path,
            _render_dockerfile_hw(
                robot_id,
                config,
                robot,
                resolved.packages,
                has_models=has_models,
                has_calibration=has_calibration,
                has_dds=has_dds,
            ),
        )
        compose_path = bundle_dir / "docker-compose.hw.yml"
        _write_yaml(
            compose_path,
            {
                "services": {
                    robot_id: _build_compose_service(
                        robot_id, config, robot, build_context=".", dds_env=dds_rendered.env_vars
                    )
                }
            },
        )
        artifacts["dockerfile"] = dockerfile_path
        artifacts["compose"] = compose_path

    return artifacts


def write_hardware_export(
    config: MarionetteConfig,
    output_dir: Path,
    *,
    workspace_root: Path,
    robot_ids: Sequence[str] | None = None,
    fmt: Literal["bundle", "docker"] = "bundle",
    verify_gates: bool = True,
    skip_audit: bool = False,
) -> dict[str, Any]:
    """Export 1-to-n isolated robot targets and emit top-level ``export-manifest.json``."""
    selected = list(robot_ids) if robot_ids is not None else sorted(config.robots)
    if not selected:
        raise ValueError("No robots selected for hardware export.")

    output_dir.mkdir(parents=True, exist_ok=True)
    exported: dict[str, dict[str, str]] = {}
    summary_robots: dict[str, Any] = {}
    compose_services: dict[str, Any] = {}

    for rid in selected:
        artifacts = write_export_bundle(
            rid,
            config,
            output_dir,
            workspace_root=workspace_root,
            fmt=fmt,
            verify_gates=verify_gates,
            skip_audit=skip_audit,
        )
        exported[rid] = {k: str(v) for k, v in artifacts.items()}
        manifest = json.loads(artifacts["manifest"].read_text(encoding="utf-8"))
        summary_robots[rid] = {
            "board": manifest["board"],
            "arch": manifest["arch"],
            "remote_root": manifest["remote_root"],
            "packages": manifest["packages"],
            "shared_packages": manifest["isolation"]["shared_packages"],
            "dds_mode": manifest["dds"]["mode"],
            "agent_port": manifest["agent_port"],
            "manifest_sha256": sha256_file(artifacts["manifest"]),
        }
        if fmt == "docker":
            dds_rendered = render_dds_config(rid, config, remote_dds_dir="/opt/marionette/dds")
            compose_services[rid] = _build_compose_service(
                rid,
                config,
                config.robots[rid],
                build_context=f"./{rid}",
                dds_env=dds_rendered.env_vars,
            )

    manifest_path = output_dir / "export-manifest.json"
    export_manifest = {
        "project": config.project,
        "format": fmt,
        "config_sha256": compute_config_sha256(config),
        "robots": summary_robots,
    }
    _write_lf_text(manifest_path, json.dumps(export_manifest, indent=2) + "\n")

    result: dict[str, Any] = {
        "manifest_path": manifest_path,
        "robots": exported,
    }
    if fmt == "docker":
        compose_path = output_dir / "docker-compose.hw.yml"
        _write_yaml(compose_path, {"services": compose_services})
        result["compose_path"] = compose_path
    return result


__all__ = [
    "build_export_manifest",
    "generate_udev_rules",
    "sha256_file",
    "verify_model_sha256",
    "write_export_bundle",
    "write_hardware_export",
]
