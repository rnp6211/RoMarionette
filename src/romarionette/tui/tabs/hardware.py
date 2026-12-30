"""Hardware tab view-model for isolated 1-to-n robot export, deploy, pipeline, and merge."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from romarionette.core.hardware import (
    deploy_robots,
    execute_deploy,
    merge_robot_bundles,
    run_hardware_pipeline,
    verify_arch_parity,
    write_export_bundle,
    write_hardware_export,
)
from romarionette.core.workspace.doctor import run_doctor
from romarionette.tui.tabs._shared import load_optional_config
from romarionette.tui.tabs.control import ActionResult

TAB_ID = "hardware"
TAB_TITLE = "Hardware"
DEFAULT_CLI_COMMAND = "romarionette export --all --verify"


@dataclass(frozen=True, slots=True)
class RobotRow:
    """Table row summarizing one robot declaration from ``marionette.yaml``."""

    robot_id: str
    board: str
    arch: str
    bucket: str
    host: str
    dds_mode: str
    hil_transport: str
    models: str


@dataclass(frozen=True, slots=True)
class HardwareSnapshot:
    """Structured snapshot for the Hardware tab."""

    project: str
    robots: list[RobotRow] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class HardwareOptions:
    """Configurable CLI options shared by Hardware tab actions and modal."""

    robot_id: str | None = None  # None means --all
    fmt: Literal["bundle", "docker"] = "bundle"
    verify: bool = True
    verify_arch: bool = False
    execute_deploy: bool = False
    rollback: bool = True
    stages: str = "preflight,hil,export,deploy"
    chaos_profile: str | None = None
    backend: str | None = None
    output_dir: str = ".marionette/exports"


def build_hardware_cli_command(action: str, opts: HardwareOptions) -> str:
    """Build the canonical ``romarionette`` CLI command matching ``action`` and ``opts``."""
    target = f"--robot {opts.robot_id}" if opts.robot_id else "--all"
    if action == "doctor_hw":
        return (
            f"romarionette doctor --profile hw --robot {opts.robot_id}"
            if opts.robot_id
            else "romarionette doctor --profile hw"
        )
    if action == "export":
        parts = ["romarionette", "export", target, "--format", opts.fmt]
        parts.append("--verify" if opts.verify else "--no-verify")
        if opts.verify_arch and opts.fmt == "docker":
            parts.append("--verify-arch")
        if opts.output_dir and opts.output_dir != ".marionette/exports":
            parts.extend(["--output", opts.output_dir])
        return " ".join(parts)
    if action == "deploy":
        parts = ["romarionette", "deploy", target]
        parts.append("--execute" if opts.execute_deploy else "--dry-run")
        parts.append("--rollback" if opts.rollback else "--no-rollback")
        return " ".join(parts)
    if action == "pipeline":
        parts = ["romarionette", "pipeline", "--stages", opts.stages, "--format", opts.fmt]
        if opts.robot_id:
            parts.extend(["--robot", opts.robot_id])
        if opts.chaos_profile:
            parts.extend(["--chaos", opts.chaos_profile])
        if opts.backend:
            parts.extend(["--backend", opts.backend])
        parts.append("--execute" if opts.execute_deploy else "--dry-run")
        return " ".join(parts)
    return DEFAULT_CLI_COMMAND


def load_hardware_snapshot(workspace_root: Path) -> HardwareSnapshot:
    """Load robot hardware declarations from ``marionette.yaml``."""
    config, error = load_optional_config(workspace_root)
    if error is not None or config is None:
        return HardwareSnapshot(project=workspace_root.name, robots=[], error=error)
    rows: list[RobotRow] = []
    for rid, robot in sorted(config.robots.items()):
        rows.append(
            RobotRow(
                robot_id=rid,
                board=robot.board,
                arch=robot.arch,
                bucket=robot.workspace_bucket or rid,
                host=robot.host or "-",
                dds_mode=robot.dds.mode,
                hil_transport=robot.hil.transport if robot.hil is not None else "none",
                models=", ".join(robot.models) if robot.models else "-",
            )
        )
    return HardwareSnapshot(project=config.project, robots=rows)


def run_hardware_action(
    workspace_root: Path,
    action: str,
    opts: HardwareOptions | None = None,
) -> ActionResult:
    """Execute a Hardware tab action delegating strictly to ``romarionette.core``."""
    options = opts or HardwareOptions()
    cli_cmd = build_hardware_cli_command(action, options)
    config, error = load_optional_config(workspace_root)
    if config is None:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title=f"Hardware {action}",
            output=f"Error: {error or 'Missing marionette.yaml'}",
        )

    out_path = Path(options.output_dir)
    if not out_path.is_absolute():
        out_path = workspace_root / out_path

    try:
        if action == "doctor_hw":
            checks = run_doctor(workspace_root, profile="hw", robot_id=options.robot_id)
            ok = all(c.ok for c in checks)
            return ActionResult(
                ok=ok,
                cli_command=cli_cmd,
                title="Doctor (hw)",
                output="\n".join(
                    f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks
                ),
            )
        if action == "export":
            if options.robot_id:
                artifacts = write_export_bundle(
                    options.robot_id,
                    config,
                    out_path,
                    workspace_root=workspace_root,
                    fmt=options.fmt,
                    verify_gates=options.verify,
                )
                lines = [f"Exported {options.robot_id}: {len(artifacts)} artifact(s)"]
                lines.extend(str(p) for p in artifacts.values())
            else:
                res = write_hardware_export(
                    config,
                    out_path,
                    workspace_root=workspace_root,
                    fmt=options.fmt,
                    verify_gates=options.verify,
                )
                lines = [f"Exported {len(res.get('robots', {}))} robot(s): {res['manifest_path']}"]
            if options.verify_arch and options.fmt == "docker":
                selected = [options.robot_id] if options.robot_id else None
                parity = verify_arch_parity(config, out_path, robot_ids=selected)
                for rid, r in sorted(parity.robots.items()):
                    lines.append(
                        f"[PARITY {'PASSED' if r.passed else 'FAILED'}] {rid} ({r.platform}): {r.error or 'ok'}"
                    )
                return ActionResult(
                    ok=parity.passed,
                    cli_command=cli_cmd,
                    title="Export Hardware",
                    output="\n".join(lines),
                )
            return ActionResult(
                ok=True,
                cli_command=cli_cmd,
                title="Export Hardware",
                output="\n".join(lines),
            )
        if action == "deploy":
            if options.robot_id:
                res = execute_deploy(
                    options.robot_id,
                    config.robots[options.robot_id].host or "",
                    out_path,
                    config,
                    workspace_root,
                    dry_run=not options.execute_deploy,
                    rollback_on_failure=options.rollback,
                )
                status = "DRY-RUN" if res.dry_run else ("OK" if res.passed else "FAILED")
                return ActionResult(
                    ok=res.passed,
                    cli_command=cli_cmd,
                    title="Deploy Hardware",
                    output=f"[{status}] {options.robot_id} -> {res.host}: {res.error or res.release_dir}",
                )
            report = deploy_robots(
                config,
                out_path,
                workspace_root,
                dry_run=not options.execute_deploy,
                rollback_on_failure=options.rollback,
            )
            lines = [
                f"[{'DRY-RUN' if r.dry_run else ('OK' if r.passed else 'FAILED')}] {rid} -> {r.host}"
                for rid, r in sorted(report.robots.items())
            ]
            return ActionResult(
                ok=report.passed,
                cli_command=cli_cmd,
                title="Deploy Hardware",
                output="\n".join(lines),
            )
        if action == "pipeline":
            stage_list = [s.strip() for s in options.stages.split(",") if s.strip()]
            robot_ids = [options.robot_id] if options.robot_id else None
            report = run_hardware_pipeline(
                workspace_root,
                stages=stage_list,
                robot_ids=robot_ids,
                export_fmt=options.fmt,
                execute_deploy=options.execute_deploy,
                chaos_profile=options.chaos_profile,
                backend=options.backend,
            )
            lines = [
                f"[{s.status.upper()}] {s.stage} ({s.duration_s:.2f}s): {s.detail}"
                for s in report.stages
            ]
            return ActionResult(
                ok=report.passed,
                cli_command=cli_cmd,
                title="HW Pipeline",
                output="\n".join(lines),
            )
        if action == "merge_bundles":
            bundle_dirs = (
                sorted(
                    p
                    for p in (workspace_root / ".marionette" / "artifacts").iterdir()
                    if p.is_dir()
                )
                if (workspace_root / ".marionette" / "artifacts").is_dir()
                else []
            )
            if len(bundle_dirs) < 2:
                return ActionResult(
                    ok=False,
                    cli_command="romarionette pipeline --merge-bundles <dir1> <dir2>",
                    title="Merge Bundles",
                    output="Need at least 2 artifact bundle directories under .marionette/artifacts/.",
                )
            merged_out = workspace_root / ".marionette" / "artifacts" / "hw_debug_merged"
            merged = merge_robot_bundles(bundle_dirs[-2:], merged_out, project=config.project)
            return ActionResult(
                ok=merged.passed,
                cli_command=f"romarionette pipeline --merge-bundles {bundle_dirs[-2].name} {bundle_dirs[-1].name}",
                title="Merge Bundles",
                output=f"{merged.summary}\nSaved: {merged_out / 'hw_debug_report.json'}",
            )
    except Exception as exc:  # noqa: BLE001
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title=f"Hardware {action}",
            output=f"Error: {exc}",
        )

    return ActionResult(
        ok=False,
        cli_command=cli_cmd,
        title="Unknown Hardware Action",
        output=f"Unknown hardware action: {action!r}",
    )


def build_summary(workspace_root: Path) -> str:
    """Render concise robot fleet hardware overview."""
    snap = load_hardware_snapshot(workspace_root)
    if not snap.robots:
        return f"Project: {snap.project}\nNo robots declared in marionette.yaml."
    lines = [f"Project: {snap.project}", f"Robots ({len(snap.robots)}):"]
    for row in snap.robots:
        lines.append(
            f"  - {row.robot_id} ({row.board}/{row.arch}) dds={row.dds_mode} host={row.host}"
        )
    return "\n".join(lines)
