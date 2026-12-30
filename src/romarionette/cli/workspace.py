"""Workspace lifecycle, refs, skills, audit, and guard-hook CLI commands."""

from pathlib import Path
from typing import Annotated

import typer

from romarionette.cli.common import (
    _DEFAULT_WORKSPACE,
    _echo_console_safe,
    _encode_console_safe,
    _print_checks,
)
from romarionette.core import (
    audit_workspace,
    check_agent_skills_freshness,
    format_skill_sync_report,
    init_workspace,
    load_workspace_config,
    ready_workspace,
    resolve_skills,
    run_doctor,
    sync_agent_skills,
    sync_refs,
)
from romarionette.core.workspace.codegen import sync_workspace

refs_app = typer.Typer(help="Manage external reference repositories.", no_args_is_help=True)
skills_app = typer.Typer(help="Manage cross-agent Marionette skills.", no_args_is_help=True)


def init(
    role: str = typer.Option("robot", "--role", help="Workspace role (robot or client)."),
    target: str = typer.Option("humble-fortress", "--target", help="Target LTS profile."),
    lang: str = typer.Option(
        "python", "--lang", help="Client language (python, typescript, or generic)."
    ),
    ready: bool = typer.Option(
        False,
        "--ready/--no-ready",
        help="Run `romarionette ready` immediately after initialization (default: --no-ready).",
    ),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Initialize marionette.yaml and workspace scaffolding."""
    try:
        manifest_path = init_workspace(path, role=role, target_profile=target, language=lang)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Initialized {manifest_path}")
    if ready:
        try:
            checks = ready_workspace(path)
        except (FileNotFoundError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        _print_checks(checks)


def ready(
    ci: bool = typer.Option(False, "--ci", help="Skip network/ref hydration for CI checks."),
    with_client: bool = typer.Option(False, "--with-client", help="Include client checks."),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Check workspace and simulation readiness."""
    try:
        checks = ready_workspace(path, ci=ci, with_client=with_client)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _print_checks(checks)


def doctor(
    profile: str = typer.Option("sim", "--profile", help="Execution profile to diagnose."),
    robot: Annotated[
        str | None, typer.Option("--robot", help="Scope --profile hw checks to a single robot ID.")
    ] = None,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Diagnose environment, manifest, and toolchain health."""
    try:
        checks = run_doctor(path, profile=profile, robot_id=robot)
    except KeyError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _print_checks(checks)


def sync(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Synchronize role-scoped generated files for the active robot or client workspace."""
    try:
        generated = sync_workspace(path)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for generated_path in generated:
        typer.echo(str(generated_path))


@skills_app.command("list")
def skills_list(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """List resolved skills with agent sync status and description."""
    present_mark = "✓" if _encode_console_safe("✓") == "✓" else "yes"
    missing_mark = "✗" if _encode_console_safe("✗") == "✗" else "no"
    rows: list[tuple[str, str, str, str, str]] = []
    for slug, skill in resolve_skills(path).items():
        agents_ok = (path / ".agents" / "skills" / slug / "SKILL.md").is_file()
        claude_ok = (path / ".claude" / "skills" / slug / "SKILL.md").is_file()
        rows.append(
            (
                slug,
                skill.source,
                present_mark if agents_ok else missing_mark,
                present_mark if claude_ok else missing_mark,
                skill.description,
            )
        )
    headers = ("Skill", "Source", ".agents", ".claude", "Description")
    widths = [
        max(len(headers[idx]), *(len(row[idx]) for row in rows)) if rows else len(headers[idx])
        for idx in range(len(headers))
    ]
    _echo_console_safe(
        "  ".join(headers[idx].ljust(widths[idx]) for idx in range(len(headers))).rstrip()
    )
    for row in rows:
        _echo_console_safe(
            "  ".join(row[idx].ljust(widths[idx]) for idx in range(len(headers))).rstrip()
        )


@skills_app.command("sync")
def skills_sync(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Write bundled skills to .agents/skills and mirror all skills to .claude/skills."""
    try:
        report = sync_agent_skills(path)
    except (OSError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _echo_console_safe(format_skill_sync_report(report))
    if report.conflicts:
        raise typer.Exit(code=1)


@skills_app.command("check")
def skills_check(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Exit 1 when agent skills or Claude mirrors drift from the bundled assets."""
    fresh, issues = check_agent_skills_freshness(path)
    if fresh:
        typer.echo("Skills are up to date.")
        return
    for issue in issues:
        _echo_console_safe(issue)
    raise typer.Exit(code=1)


@refs_app.command("sync")
def refs_sync(
    target: str | None = typer.Option(None, "--target", help="Target LTS profile override."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print target refs directory only."),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Synchronize external reference repositories."""
    from romarionette.core.workspace.refs import resolve_workspace_refs_context

    try:
        profile, ref_sources = resolve_workspace_refs_context(path, target_override=target)
        refs_dir = sync_refs(path, profile, dry_run=dry_run, ref_sources=ref_sources)
        if not dry_run:
            index_text = (refs_dir / "INDEX.md").read_text(encoding="utf-8")
            if "NOT SYNCED" in index_text and not ref_sources:
                typer.echo(
                    "Warning: ROS 2/Gazebo refs were NOT SYNCED (no /opt/ros install or "
                    "refs.sources configured). Only romarionette self-refs were hydrated.",
                    err=True,
                )
            elif "FAILED (" in index_text:
                typer.echo(
                    "Warning: One or more refs.sources failed to sync. Check "
                    f"{refs_dir / 'INDEX.md'} for details.",
                    err=True,
                )
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(str(refs_dir))


def audit(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    changed: Annotated[
        bool, typer.Option("--changed", help="Audit only packages modified in git diff.")
    ] = False,
) -> None:
    """Audit workspace contracts, dependencies, and harness configuration."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
        violations = audit_workspace(path, config, changed_only=changed)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if violations:
        for violation in violations:
            typer.echo(violation.format())
        raise typer.Exit(code=1)
    typer.echo("Audit passed: 0 violations.")


def guard_hook(
    fmt: Annotated[
        str,
        typer.Option(
            "--format",
            help="Agent hook JSON format (auto|antigravity|claude|codex|copilot|cursor|hermes).",
        ),
    ] = "auto",
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Evaluate a cross-agent PreToolUse anti-cheat hook payload from stdin."""
    import json as _json
    import sys as _sys

    from romarionette.core.workspace.integrity_hook import evaluate_guard_hook

    raw = _sys.stdin.read().strip()
    try:
        payload = _json.loads(raw) if raw else {}
    except _json.JSONDecodeError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    decision, exit_code = evaluate_guard_hook(payload, workspace_root=path.resolve(), fmt=fmt)
    typer.echo(_json.dumps(decision))
    if exit_code != 0:
        raise typer.Exit(code=exit_code)


def register_workspace_commands(app: typer.Typer) -> None:
    app.add_typer(refs_app, name="refs")
    app.add_typer(skills_app, name="skills")
    app.command("init")(init)
    app.command("ready")(ready)
    app.command("doctor")(doctor)
    app.command("sync")(sync)
    app.command("audit")(audit)
    app.command("guard-hook")(guard_hook)
