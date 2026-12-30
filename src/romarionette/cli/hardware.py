"""Hardware export, SSH deploy, and continuous CI/CD pipeline CLI commands."""

from pathlib import Path
from typing import Annotated, Literal

import typer

from romarionette.cli.common import _DEFAULT_WORKSPACE
from romarionette.core import load_workspace_config
from romarionette.core.hardware import (
    ExportGateError,
    build_deploy_plan,
    deploy_robots,
    execute_deploy,
    merge_robot_bundles,
    run_hardware_pipeline,
    verify_arch_parity,
    write_export_bundle,
    write_hardware_export,
)


def export(
    robot: Annotated[
        str | None, typer.Option("--robot", help="Robot ID in marionette.yaml.")
    ] = None,
    all_robots: Annotated[
        bool, typer.Option("--all", help="Export all robots declared in marionette.yaml.")
    ] = False,
    fmt: Annotated[
        str, typer.Option("--format", help="Export format ('bundle' or 'docker').")
    ] = "bundle",
    verify: Annotated[
        bool, typer.Option("--verify/--no-verify", help="Enforce blocking pre-export gates.")
    ] = True,
    verify_arch: Annotated[
        bool,
        typer.Option(
            "--verify-arch",
            help="Build exported Dockerfile.hw via docker buildx for target arch and emit parity report.",
        ),
    ] = False,
    output: Annotated[
        Path, typer.Option("--output", help="Output directory for exported artifacts.")
    ] = Path(".marionette/exports"),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Export strictly isolated hardware deployment bundles or Docker contexts."""
    try:
        if fmt not in ("bundle", "docker"):
            raise ValueError(f"Unsupported export format {fmt!r}: expected 'bundle' or 'docker'.")
        if not all_robots and not robot:
            raise ValueError("Pass --robot <id> or --all.")
        export_fmt: Literal["bundle", "docker"] = "docker" if fmt == "docker" else "bundle"
        config = load_workspace_config(path / "marionette.yaml")
        if all_robots:
            result = write_hardware_export(
                config,
                output,
                workspace_root=path,
                fmt=export_fmt,
                verify_gates=verify,
            )
            typer.echo(str(result["manifest_path"]))
            if "compose_path" in result:
                typer.echo(str(result["compose_path"]))
            for robot_artifacts in result["robots"].values():
                for artifact_path in robot_artifacts.values():
                    typer.echo(str(artifact_path))
        else:
            assert robot is not None
            artifacts = write_export_bundle(
                robot,
                config,
                output,
                workspace_root=path,
                fmt=export_fmt,
                verify_gates=verify,
            )
            for artifact_path in artifacts.values():
                typer.echo(str(artifact_path))
        if verify_arch:
            if export_fmt != "docker":
                raise ValueError("--verify-arch requires --format docker.")
            selected_ids = None if all_robots else [str(robot)]
            parity = verify_arch_parity(config, output, robot_ids=selected_ids)
            for rid, res in sorted(parity.robots.items()):
                status = "PASSED" if res.passed else "FAILED"
                size = f"{res.image_size_mb:.1f}MB" if res.image_size_mb is not None else "-"
                typer.echo(
                    f"[PARITY {status}] {rid} ({res.board}, {res.platform}, "
                    f"uname={res.uname_m}, size={size}): {res.error or 'ok'}"
                )
            typer.echo(str(output / "arch_parity_report.json"))
            typer.echo(str(output / "arch_parity_report.html"))
            if not parity.passed:
                raise typer.Exit(code=1)
    except (ExportGateError, FileNotFoundError, KeyError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def deploy(
    robot: Annotated[
        str | None, typer.Option("--robot", help="Robot ID in marionette.yaml.")
    ] = None,
    all_robots: Annotated[
        bool, typer.Option("--all", help="Deploy all robots declared in marionette.yaml.")
    ] = False,
    host: Annotated[
        str | None, typer.Option("--host", help="SSH target host override (user@host).")
    ] = None,
    bundle_dir: Annotated[
        Path, typer.Option("--bundle-dir", help="Directory containing exported robot bundles.")
    ] = Path(".marionette/exports"),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run/--execute", help="Print planned steps or execute live SSH deploy."),
    ] = True,
    rollback: Annotated[
        bool,
        typer.Option("--rollback/--no-rollback", help="Auto-rollback symlink on doctor failure."),
    ] = True,
) -> None:
    """Deploy exported artifacts to target robots with atomic swap and rollback."""
    try:
        if not all_robots and not robot:
            raise ValueError("Pass --robot <id> or --all.")
        config = load_workspace_config(path / "marionette.yaml")
        if all_robots:
            report = deploy_robots(
                config,
                bundle_dir,
                path,
                dry_run=dry_run,
                rollback_on_failure=rollback,
            )
            for rid, res in sorted(report.robots.items()):
                status = "DRY-RUN" if res.dry_run else ("OK" if res.passed else "FAILED")
                typer.echo(f"[{status}] {rid} -> {res.host} ({res.release_dir})")
                if res.dry_run:
                    for cmd in res.commands:
                        typer.echo(cmd)
                elif res.error:
                    typer.echo(f"  error: {res.error} (rolled_back={res.rolled_back})", err=True)
            if not report.passed:
                raise typer.Exit(code=1)
            return

        assert robot is not None
        target_host = host or config.robots[robot].host
        if not target_host:
            raise ValueError(
                f"Robot {robot!r} has no configured 'host' in marionette.yaml; pass --host."
            )
        if dry_run:
            steps = build_deploy_plan(robot, target_host, config, path, bundle_dir=bundle_dir)
            for step in steps:
                typer.echo(step)
        else:
            res = execute_deploy(
                robot,
                target_host,
                bundle_dir,
                config,
                path,
                dry_run=False,
                rollback_on_failure=rollback,
            )
            status = "OK" if res.passed else "FAILED"
            typer.echo(f"[{status}] {robot} -> {res.host} ({res.release_dir})")
            if res.error:
                typer.echo(f"  error: {res.error} (rolled_back={res.rolled_back})", err=True)
            if not res.passed:
                raise typer.Exit(code=1)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def pipeline(
    stages: Annotated[
        str,
        typer.Option(
            "--stages",
            help="Comma-separated stages (preflight,sim,hil,export,deploy).",
        ),
    ] = "preflight,sim,hil,export,deploy",
    robot: Annotated[
        list[str] | None, typer.Option("--robot", help="Filter to specific robot ID(s).")
    ] = None,
    all_robots: Annotated[
        bool, typer.Option("--all", help="Include all robots declared in marionette.yaml.")
    ] = True,
    fmt: Annotated[
        str, typer.Option("--format", help="Export format ('bundle' or 'docker').")
    ] = "bundle",
    chaos: Annotated[
        str | None, typer.Option("--chaos", help="Optional chaos profile for the sim stage.")
    ] = None,
    backend: Annotated[
        str | None, typer.Option("--backend", help="Sim backend override (fake or ros2).")
    ] = None,
    execute: Annotated[
        bool, typer.Option("--execute/--dry-run", help="Execute SSH deploy or dry-run.")
    ] = False,
    merge_bundles: Annotated[
        list[Path] | None,
        typer.Option("--merge-bundles", help="Merge offline per-robot artifact bundles."),
    ] = None,
    arena_sdf: Annotated[
        Path | None,
        typer.Option("--arena-sdf", help="Optional SDF arena reference for physical evidence SVG."),
    ] = None,
    output: Annotated[
        Path | None, typer.Option("--output", help="Output directory for pipeline reports.")
    ] = None,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Run the continuous Sim -> HIL -> Export -> Deploy pipeline or merge offline bundles."""
    _ = all_robots
    try:
        if merge_bundles:
            out_dir = output or (path / ".marionette" / "artifacts" / "hw_debug_merged")
            project = path.name
            manifest_path = path / "marionette.yaml"
            if manifest_path.is_file():
                project = load_workspace_config(manifest_path).project
            merged = merge_robot_bundles(
                merge_bundles,
                out_dir,
                project=project,
                arena_sdf=arena_sdf,
            )
            typer.echo(merged.summary)
            typer.echo(str(out_dir / "hw_debug_report.json"))
            typer.echo(str(out_dir / "hw_debug_report.html"))
            if merged.evidence_svg:
                typer.echo(str(out_dir / merged.evidence_svg))
            if not merged.passed:
                raise typer.Exit(code=1)
            return

        if fmt not in ("bundle", "docker"):
            raise ValueError(f"Unsupported export format {fmt!r}: expected 'bundle' or 'docker'.")
        export_fmt: Literal["bundle", "docker"] = "docker" if fmt == "docker" else "bundle"
        stage_list = [s.strip() for s in stages.split(",") if s.strip()]
        robot_ids = robot if robot else None
        report = run_hardware_pipeline(
            path,
            stages=stage_list,
            robot_ids=robot_ids,
            export_fmt=export_fmt,
            execute_deploy=execute,
            chaos_profile=chaos,
            backend=backend,
            output_dir=output,
        )
        for st in report.stages:
            typer.echo(f"[{st.status.upper()}] {st.stage} ({st.duration_s:.2f}s): {st.detail}")
        if not report.passed:
            raise typer.Exit(code=1)
    except (FileNotFoundError, KeyError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def register_hardware_commands(app: typer.Typer) -> None:
    app.command("export")(export)
    app.command("deploy")(deploy)
    app.command("pipeline")(pipeline)
