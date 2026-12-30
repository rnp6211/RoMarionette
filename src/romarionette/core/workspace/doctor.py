"""Workspace and hardware environment health checks (``romarionette doctor``)."""

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from ruamel.yaml import YAMLError

from romarionette.core.sim.chaos.profiles import hydrate_chaos_profile
from romarionette.core.workspace.codegen import (
    check_client_generated_freshness,
    check_generated_freshness,
)
from romarionette.core.workspace.patching import (
    AGENTS_END,
    AGENTS_START,
    CLAUDE_END,
    CLAUDE_START,
    GITIGNORE_END,
    GITIGNORE_START,
    _find_marker_span,
)
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    load_client_config,
    load_workspace_config,
)
from romarionette.core.workspace.skills import (
    check_agent_skills_freshness,
    list_bundled_skills,
)


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    """Result of a single workspace or environment health check."""

    name: str
    ok: bool
    detail: str


def _check_managed_file(
    path: Path,
    check_name: str,
    start_marker: str,
    end_marker: str,
) -> DoctorCheck:
    """Verify that ``path`` exists and contains a well-ordered managed block."""
    if not path.is_file():
        return DoctorCheck(name=check_name, ok=False, detail=f"Missing {path.name}.")
    text = path.read_text(encoding="utf-8")
    if _find_marker_span(text, start_marker, end_marker) is None:
        return DoctorCheck(
            name=check_name,
            ok=False,
            detail=f"{path.name} is missing Marionette managed markers.",
        )
    return DoctorCheck(name=check_name, ok=True, detail=f"{path.name} contains managed block.")


def _run_hardware_probes(
    config: Any,
    *,
    workspace_root: Path | None = None,
    robot_id: str | None = None,
    dev_root: Path | None = None,
    sysfs_root: Path | None = None,
    cmd_runner: Any | None = None,
) -> list[DoctorCheck]:
    """Run real hardware probes for ``doctor --profile hw`` with injectable test seams."""
    import hashlib
    import subprocess
    from pathlib import PurePosixPath

    from romarionette.core.hardware.dds import probe_dds_peers

    if robot_id is not None:
        if robot_id not in config.robots:
            raise KeyError(f"Unknown robot_id {robot_id!r} in marionette.yaml.")
        target_robots = [(robot_id, config.robots[robot_id])]
    else:
        target_robots = sorted(config.robots.items())

    devices_dir = dev_root or Path("/dev")
    usb_sysfs = sysfs_root or Path("/sys/bus/usb-serial/devices")
    run_cmd = cmd_runner if callable(cmd_runner) else subprocess.run

    missing_symlinks: list[str] = []
    missing_videos: list[str] = []
    bad_latency: list[str] = []
    bad_models: list[str] = []
    checked_models = 0
    dds_peers_to_probe: list[str] = []

    for rid, robot in target_robots:
        for dev in robot.devices:
            if dev.symlink:
                sym_name = dev.symlink.strip().removeprefix("/dev/").strip("/")
                if sym_name and not (devices_dir / sym_name).exists():
                    missing_symlinks.append(f"{rid}:/dev/{sym_name}")
            kernel = PurePosixPath(dev.path.strip()).name
            if kernel.startswith("video") and not (devices_dir / kernel).exists():
                missing_videos.append(f"{rid}:/dev/{kernel}")
            if dev.latency_ms is not None and kernel:
                timer_path = usb_sysfs / kernel / "latency_timer"
                if timer_path.is_file():
                    try:
                        actual_ms = int(timer_path.read_text(encoding="utf-8").strip())
                    except (OSError, ValueError):
                        bad_latency.append(f"{kernel}:unreadable")
                    else:
                        if actual_ms > dev.latency_ms:
                            bad_latency.append(f"{kernel}:{actual_ms}ms>limit({dev.latency_ms}ms)")
        if workspace_root is not None:
            for model_name in robot.models:
                checked_models += 1
                model_cfg = config.models.get(model_name)
                if model_cfg is None:
                    bad_models.append(f"{rid}:{model_name}:undeclared")
                    continue
                model_path = workspace_root / model_cfg.path
                if not model_path.is_file():
                    bad_models.append(f"{rid}:{model_name}:missing")
                    continue
                digest = hashlib.sha256(model_path.read_bytes()).hexdigest().lower()
                if digest != model_cfg.sha256.strip().lower():
                    bad_models.append(f"{rid}:{model_name}:sha256_mismatch")
        if robot.dds.mode == "unicast_peers" and robot.dds.peers:
            dds_peers_to_probe.extend(robot.dds.peers)

    checks: list[DoctorCheck] = [
        DoctorCheck(
            name="hw_devices",
            ok=not missing_symlinks,
            detail=(
                "All configured /dev/marionette_* symlinks exist."
                if not missing_symlinks
                else (
                    f"Missing symlink(s): {', '.join(missing_symlinks)}. "
                    "Run `udevadm control --reload-rules && udevadm trigger`."
                )
            ),
        ),
        DoctorCheck(
            name="hw_video_devices",
            ok=not missing_videos,
            detail=(
                "All declared /dev/video* devices exist."
                if not missing_videos
                else f"Missing video device(s): {', '.join(missing_videos)}."
            ),
        ),
        DoctorCheck(
            name="hw_latency_timer",
            ok=not bad_latency,
            detail=(
                "All checked USB-serial latency_timer values meet budget."
                if not bad_latency
                else f"High latency_timer: {', '.join(bad_latency)}."
            ),
        ),
    ]

    chrony_ok = False
    chrony_detail = "chronyc/timedatectl not available."
    try:
        proc = run_cmd(["chronyc", "tracking"], capture_output=True, text=True, check=False)
        out = str(getattr(proc, "stdout", "") or "")
        if getattr(proc, "returncode", 1) == 0 and "not synchronised" not in out.lower():
            if "leap status" in out.lower() and "normal" in out.lower():
                chrony_ok = True
                chrony_detail = "Clock synchronized (chronyc tracking: Leap status Normal)."
            else:
                chrony_detail = f"chronyc tracking not synchronized: {out.strip() or 'unknown'}"
        else:
            chrony_detail = f"chronyc tracking not synchronized: {out.strip() or 'rc!=0'}"
    except OSError:
        try:
            proc = run_cmd(
                ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                capture_output=True,
                text=True,
                check=False,
            )
            out = str(getattr(proc, "stdout", "") or "").strip().lower()
            chrony_ok = getattr(proc, "returncode", 1) == 0 and out == "yes"
            chrony_detail = (
                "Clock synchronized (timedatectl NTPSynchronized=yes)."
                if chrony_ok
                else f"Clock not synchronized (NTPSynchronized={out or 'unknown'})."
            )
        except OSError:
            pass
    checks.append(DoctorCheck(name="hw_chrony", ok=chrony_ok, detail=chrony_detail))
    if checked_models > 0:
        checks.append(
            DoctorCheck(
                name="hw_models_sha256",
                ok=not bad_models,
                detail=(
                    f"All {checked_models} model artifact(s) match declared SHA-256."
                    if not bad_models
                    else f"Model integrity issue(s): {', '.join(bad_models)}."
                ),
            )
        )
    if dds_peers_to_probe:
        probe_res = probe_dds_peers(sorted(set(dds_peers_to_probe)))
        unreachable = [addr for addr, ok in sorted(probe_res.items()) if not ok]
        checks.append(
            DoctorCheck(
                name="hw_dds_peers",
                ok=not unreachable,
                detail=(
                    f"All {len(probe_res)} DDS peer(s) reachable."
                    if not unreachable
                    else f"Unreachable DDS peer(s): {', '.join(unreachable)}."
                ),
            )
        )
    return checks


def _is_valid_ros_msg_type(msg_type: str) -> bool:
    """Return True when ``msg_type`` matches ``pkg/msg/Name`` with non-empty segments."""
    parts = msg_type.split("/")
    return (
        len(parts) == 3
        and all(part != "" and part == part.strip() for part in parts)
        and parts[1] == "msg"
    )


def _check_chaos_profiles(config: MarionetteConfig) -> DoctorCheck:
    """Validate declared ``chaos.profiles`` relay topic syntax and runtime hydration."""
    profiles = config.chaos.profiles
    if not profiles:
        return DoctorCheck(
            name="chaos_profiles_valid",
            ok=True,
            detail="no chaos profiles declared",
        )

    issues: list[str] = []
    for name, profile_cfg in profiles.items():
        for idx, relay in enumerate(profile_cfg.relays):
            if not relay.input_topic.startswith("/"):
                issues.append(
                    f"profile {name!r} relay[{idx}]: input_topic {relay.input_topic!r} must start with '/'"
                )
            if not relay.output_topic.startswith("/"):
                issues.append(
                    f"profile {name!r} relay[{idx}]: output_topic {relay.output_topic!r} must start with '/'"
                )
            if relay.input_topic == relay.output_topic:
                issues.append(
                    f"profile {name!r} relay[{idx}]: input_topic and output_topic must differ ({relay.input_topic!r})"
                )
            if not _is_valid_ros_msg_type(relay.msg_type):
                issues.append(
                    f"profile {name!r} relay[{idx}]: msg_type {relay.msg_type!r} must match 'pkg/msg/Name'"
                )
        try:
            hydrate_chaos_profile(name, profile_cfg)
        except Exception as exc:  # noqa: BLE001
            issues.append(f"profile {name!r}: {exc}")

    if issues:
        return DoctorCheck(
            name="chaos_profiles_valid",
            ok=False,
            detail="; ".join(issues),
        )
    return DoctorCheck(
        name="chaos_profiles_valid",
        ok=True,
        detail=f"Validated {len(profiles)} chaos profile(s).",
    )


def run_doctor(
    workspace_root: Path,
    *,
    profile: str = "sim",
    robot_id: str | None = None,
    dev_root: Path | None = None,
    sysfs_root: Path | None = None,
    cmd_runner: Any | None = None,
) -> list[DoctorCheck]:
    """Run workspace manifest, Python, managed-file, and optional hardware health checks."""
    robot_manifest = workspace_root / "marionette.yaml"
    client_manifest = workspace_root / "marionette-client.yaml"

    found_manifests = [path.name for path in (robot_manifest, client_manifest) if path.is_file()]
    checks: list[DoctorCheck] = [
        DoctorCheck(
            name="manifest_exists",
            ok=bool(found_manifests),
            detail=(
                f"Found {', '.join(found_manifests)}."
                if found_manifests
                else "Missing marionette.yaml or marionette-client.yaml."
            ),
        ),
        DoctorCheck(
            name="python_version",
            ok=sys.version_info >= (3, 10),
            detail=(
                f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            ),
        ),
        _check_managed_file(
            workspace_root / ".gitignore",
            "gitignore_managed",
            GITIGNORE_START,
            GITIGNORE_END,
        ),
        _check_managed_file(
            workspace_root / "AGENTS.md",
            "agents_md_managed",
            AGENTS_START,
            AGENTS_END,
        ),
        _check_managed_file(
            workspace_root / "CLAUDE.md",
            "claude_md_managed",
            CLAUDE_START,
            CLAUDE_END,
        ),
    ]

    skills_fresh, skill_issues = check_agent_skills_freshness(workspace_root)
    bundled_count = len(list_bundled_skills())
    checks.append(
        DoctorCheck(
            name="skills_agent_freshness",
            ok=skills_fresh,
            detail=(
                f"All {bundled_count} bundled skills and agent mirrors are fresh."
                if skills_fresh
                else f"{'; '.join(skill_issues)}. Run `romarionette skills sync`."
            ),
        )
    )

    if robot_manifest.is_file():
        try:
            config = load_workspace_config(robot_manifest)
        except (OSError, ValidationError, ValueError, YAMLError) as exc:
            checks.append(DoctorCheck(name="manifest_valid", ok=False, detail=str(exc)))
        else:
            checks.append(
                DoctorCheck(
                    name="manifest_valid",
                    ok=True,
                    detail=f"Valid marionette.yaml for project {config.project!r}.",
                )
            )
            checks.append(_check_chaos_profiles(config))
            generated_dir = workspace_root / ".marionette" / "generated"
            if generated_dir.exists():
                is_fresh = check_generated_freshness(config, workspace_root)
                checks.append(
                    DoctorCheck(
                        name="generated-ssot-freshness",
                        ok=is_fresh,
                        detail=(
                            "Generated SSoT files are up to date."
                            if is_fresh
                            else "Generated SSoT files are stale; run `romarionette sync`."
                        ),
                    )
                )
            if profile == "hw":
                checks.extend(
                    _run_hardware_probes(
                        config,
                        workspace_root=workspace_root,
                        robot_id=robot_id,
                        dev_root=dev_root,
                        sysfs_root=sysfs_root,
                        cmd_runner=cmd_runner,
                    )
                )
    elif client_manifest.is_file():
        try:
            client_cfg = load_client_config(client_manifest)
        except (OSError, ValidationError, ValueError, YAMLError) as exc:
            checks.append(DoctorCheck(name="manifest_valid", ok=False, detail=str(exc)))
        else:
            checks.append(
                DoctorCheck(
                    name="manifest_valid",
                    ok=True,
                    detail=f"Valid marionette-client.yaml (contract_source={client_cfg.contract_source}).",
                )
            )
            try:
                is_fresh = check_client_generated_freshness(client_cfg, workspace_root)
            except (FileNotFoundError, ValueError, OSError) as exc:
                checks.append(DoctorCheck(name="generated-ts-freshness", ok=False, detail=str(exc)))
            else:
                checks.append(
                    DoctorCheck(
                        name="generated-ts-freshness",
                        ok=is_fresh,
                        detail=(
                            "Generated TypeScript bindings are up to date."
                            if is_fresh
                            else "Generated TypeScript bindings are stale; run `romarionette sync`."
                        ),
                    )
                )

    return checks


__all__ = [
    "DoctorCheck",
    "_check_chaos_profiles",
    "_run_hardware_probes",
    "run_doctor",
]
