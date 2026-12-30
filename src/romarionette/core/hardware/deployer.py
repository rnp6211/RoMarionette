"""Real SSH/SCP hardware deployer with rootless-default paths, atomic swap, and rollback."""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from romarionette.core.hardware.packager import build_export_manifest
from romarionette.core.workspace.schema import MarionetteConfig


@dataclass(frozen=True, slots=True)
class DeployResult:
    """Outcome of deploying one robot target (dry-run or live SSH execution)."""

    robot_id: str
    host: str
    remote_root: str
    release_dir: str
    dry_run: bool
    passed: bool
    rolled_back: bool
    previous_release: str | None
    commands: list[str]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class HardwareDeployReport:
    """Aggregated deployment result across 1-to-n robots."""

    robots: dict[str, DeployResult]
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "robots": {rid: res.to_dict() for rid, res in sorted(self.robots.items())},
        }


def _shell_root(remote_root: str) -> str:
    cleaned = remote_root.rstrip("/")
    if cleaned == "~":
        return "$HOME"
    if cleaned.startswith("~/"):
        return f"$HOME/{cleaned[2:]}"
    return cleaned


def _resolve_release_info(
    robot_id: str,
    host: str,
    config: MarionetteConfig,
    workspace_root: Path,
) -> tuple[str, str, str, str, str, str]:
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    target_host = host.strip()
    if not target_host:
        raise ValueError("Deploy target host must be a non-empty string.")

    robot = config.robots[robot_id]
    manifest = build_export_manifest(robot_id, config, workspace_root)
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    release_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    root = _shell_root(robot.remote_root)
    release_dir = f"{root}/releases/{robot_id}-{release_hash}"
    current_link = f"{root}/current"
    next_link = f"{root}/.current.next"
    archive_name = f"{robot_id}.tar.gz"
    return target_host, root, release_dir, current_link, next_link, archive_name


def build_deploy_plan(
    robot_id: str,
    host: str,
    config: MarionetteConfig,
    workspace_root: Path,
    *,
    bundle_dir: Path | None = None,
) -> list[str]:
    """Build deterministic atomic SSH symlink-swap deploy and robot-scoped doctor steps."""
    target_host, _root, release_dir, current_link, next_link, archive_name = (
        _resolve_release_info(robot_id, host, config, workspace_root)
    )
    quoted_host = shlex.quote(target_host)
    local_archive = (
        (bundle_dir / robot_id / archive_name).as_posix()
        if bundle_dir is not None
        else f"{robot_id}/{archive_name}"
    )

    return [
        f"ssh {quoted_host} mkdir -p {release_dir}",
        f"scp {local_archive} {quoted_host}:{release_dir}/{archive_name}",
        f"ssh {quoted_host} tar -xzf {release_dir}/{archive_name} -C {release_dir}",
        (
            f"ssh {quoted_host} "
            f"'ln -sfn {release_dir} {next_link} && mv -Tf {next_link} {current_link}'"
        ),
        (
            f"ssh {quoted_host} "
            f"'cd {current_link} && romarionette doctor --profile hw --robot {robot_id}'"
        ),
    ]


def execute_deploy(
    robot_id: str,
    host: str,
    bundle_dir: Path,
    config: MarionetteConfig,
    workspace_root: Path,
    *,
    dry_run: bool = True,
    rollback_on_failure: bool = True,
    cmd_runner: Callable[..., Any] | None = None,
) -> DeployResult:
    """Execute (or dry-run) an atomic SSH deploy with automatic symlink rollback on failure."""
    target_host, root, release_dir, current_link, next_link, archive_name = (
        _resolve_release_info(robot_id, host, config, workspace_root)
    )
    quoted_host = shlex.quote(target_host)
    local_archive = (bundle_dir / robot_id / archive_name).as_posix()

    plan_argv: list[list[str]] = [
        ["ssh", target_host, f"mkdir -p {release_dir}"],
        ["scp", local_archive, f"{target_host}:{release_dir}/{archive_name}"],
        ["ssh", target_host, f"tar -xzf {release_dir}/{archive_name} -C {release_dir}"],
        [
            "ssh",
            target_host,
            f"ln -sfn {release_dir} {next_link} && mv -Tf {next_link} {current_link}",
        ],
        [
            "ssh",
            target_host,
            f"cd {current_link} && romarionette doctor --profile hw --robot {robot_id}",
        ],
    ]
    commands = build_deploy_plan(
        robot_id, target_host, config, workspace_root, bundle_dir=bundle_dir
    )

    if dry_run:
        return DeployResult(
            robot_id=robot_id,
            host=target_host,
            remote_root=config.robots[robot_id].remote_root,
            release_dir=release_dir,
            dry_run=True,
            passed=True,
            rolled_back=False,
            previous_release=None,
            commands=commands,
        )

    runner = cmd_runner if callable(cmd_runner) else subprocess.run
    previous_release: str | None = None
    prev_proc = runner(
        ["ssh", target_host, f"readlink -f {current_link} || true"],
        capture_output=True,
        text=True,
        check=False,
    )
    if getattr(prev_proc, "returncode", 1) == 0:
        prev_out = str(getattr(prev_proc, "stdout", "") or "").strip()
        if prev_out:
            previous_release = prev_out

    swapped = False
    for idx, argv in enumerate(plan_argv):
        proc = runner(argv, capture_output=True, text=True, check=False)
        if idx == 3 and getattr(proc, "returncode", 1) == 0:
            swapped = True
        if getattr(proc, "returncode", 1) != 0:
            err_text = (
                str(getattr(proc, "stderr", "") or "").strip()
                or str(getattr(proc, "stdout", "") or "").strip()
                or f"Command failed with exit code {getattr(proc, 'returncode', 1)}"
            )
            rolled_back = False
            if swapped and rollback_on_failure and previous_release:
                rb_argv = [
                    "ssh",
                    target_host,
                    (
                        f"ln -sfn {shlex.quote(previous_release)} {next_link} && "
                        f"mv -Tf {next_link} {current_link}"
                    ),
                ]
                rb_proc = runner(rb_argv, capture_output=True, text=True, check=False)
                rolled_back = getattr(rb_proc, "returncode", 1) == 0
                commands.append(f"ssh {quoted_host} '{rb_argv[2]}'")
            return DeployResult(
                robot_id=robot_id,
                host=target_host,
                remote_root=config.robots[robot_id].remote_root,
                release_dir=release_dir,
                dry_run=False,
                passed=False,
                rolled_back=rolled_back,
                previous_release=previous_release,
                commands=commands,
                error=err_text,
            )

    _ = root
    return DeployResult(
        robot_id=robot_id,
        host=target_host,
        remote_root=config.robots[robot_id].remote_root,
        release_dir=release_dir,
        dry_run=False,
        passed=True,
        rolled_back=False,
        previous_release=previous_release,
        commands=commands,
    )


def deploy_robots(
    config: MarionetteConfig,
    export_dir: Path,
    workspace_root: Path,
    *,
    robot_ids: Sequence[str] | None = None,
    host_overrides: dict[str, str] | None = None,
    dry_run: bool = True,
    rollback_on_failure: bool = True,
    cmd_runner: Callable[..., Any] | None = None,
) -> HardwareDeployReport:
    """Deploy 1-to-n robots using configured ``robot.host`` values (or overrides)."""
    selected = list(robot_ids) if robot_ids is not None else sorted(config.robots)
    if not selected:
        raise ValueError("No robots selected for deployment.")

    overrides = host_overrides or {}
    results: dict[str, DeployResult] = {}
    for rid in selected:
        if rid not in config.robots:
            raise KeyError(f"Unknown robot_id {rid!r}.")
        host = overrides.get(rid) or config.robots[rid].host
        if not host:
            raise ValueError(
                f"Robot {rid!r} has no configured 'host' in marionette.yaml; pass --host."
            )
        results[rid] = execute_deploy(
            rid,
            host,
            export_dir,
            config,
            workspace_root,
            dry_run=dry_run,
            rollback_on_failure=rollback_on_failure,
            cmd_runner=cmd_runner,
        )
    return HardwareDeployReport(
        robots=results,
        passed=all(res.passed for res in results.values()),
    )


__all__ = [
    "DeployResult",
    "HardwareDeployReport",
    "build_deploy_plan",
    "deploy_robots",
    "execute_deploy",
]
