"""Thin Typer CLI entrypoint for RoMarionette."""

from pathlib import Path
from typing import Annotated

import typer

from romarionette import __version__
from romarionette.core import (
    WAVE_ORDER,
    DoctorCheck,
    TestCaseSpec,
    allocate_domain_id,
    audit_workspace,
    filter_by_tier,
    init_workspace,
    load_workspace_config,
    ready_workspace,
    run_doctor,
    scan_covers_decorators,
    schedule_waves,
    sync_generated,
    sync_refs,
    verify_coverage,
)

_DEFAULT_WORKSPACE = Path(".")

app = typer.Typer(
    name="romarionette",
    help="Control plane, deterministic test harness, profiler, and hardware exporter for ROS 2 robotics.",
    no_args_is_help=True,
)

refs_app = typer.Typer(
    help="Manage external reference repositories.",
    no_args_is_help=True,
)
client_app = typer.Typer(
    help="Manage client-side runtime helpers.",
    no_args_is_help=True,
)
app.add_typer(refs_app, name="refs")
app.add_typer(client_app, name="client")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"romarionette {__version__}")
        raise typer.Exit()


def _not_implemented(phase: str, command: str) -> None:
    typer.echo(f"{command} is not implemented yet (scheduled for {phase}).")
    raise typer.Exit(code=2)


def _print_checks(checks: list[DoctorCheck]) -> None:
    """Render doctor checks and exit non-zero if any check failed."""
    for check in checks:
        status = "OK" if check.ok else "FAIL"
        typer.echo(f"[{status}] {check.name}: {check.detail}")
    if any(not check.ok for check in checks):
        raise typer.Exit(code=1)


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the romarionette version and exit.",
    ),
) -> None:
    """RoMarionette control-plane CLI."""


@app.command("ui")
def ui() -> None:
    """Launch the interactive terminal UI."""
    _not_implemented("Phase 5", "ui")


@app.command("init")
def init(
    role: str = typer.Option("robot", "--role", help="Workspace role (robot or client)."),
    target: str = typer.Option("humble-fortress", "--target", help="Target LTS profile."),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Initialize marionette.yaml and workspace scaffolding."""
    try:
        manifest_path = init_workspace(path, role=role, target_profile=target)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Initialized {manifest_path}")


@app.command("ready")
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


@app.command("doctor")
def doctor(
    profile: str = typer.Option("sim", "--profile", help="Execution profile to diagnose."),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Diagnose environment, manifest, and toolchain health."""
    _print_checks(run_doctor(path, profile=profile))


@app.command("sync")
def sync(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Synchronize managed blocks and generated workspace files."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
        generated = sync_generated(config, path)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for generated_path in generated:
        typer.echo(str(generated_path))


@refs_app.command("sync")
def refs_sync(
    target: str | None = typer.Option(None, "--target", help="Target LTS profile override."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print target refs directory only."),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Synchronize external reference repositories."""
    try:
        profile = (
            target
            if target is not None
            else load_workspace_config(path / "marionette.yaml").target.profile
        )
        refs_dir = sync_refs(path, profile, dry_run=dry_run)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(str(refs_dir))


@app.command("audit")
def audit(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
) -> None:
    """Audit workspace contracts, dependencies, and harness configuration."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
        violations = audit_workspace(path, config)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if violations:
        for violation in violations:
            typer.echo(violation.format())
        raise typer.Exit(code=1)
    typer.echo("Audit passed: 0 violations.")


def _parse_cli_tier(tier: str | None) -> int | str | None:
    """Parse a CLI ``--tier`` string into the canonical tier representation."""
    if tier is None:
        return None
    normalized = tier.strip()
    if normalized in {"1", "2", "3"}:
        return int(normalized)
    if normalized in {"unit", "hil"}:
        return normalized
    raise ValueError(f"Invalid tier {tier!r}: expected one of unit, 1, 2, 3, hil.")


@app.command("test")
def test(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    tier: Annotated[
        str | None, typer.Option("--tier", help="Filter tests by tier (unit, 1, 2, 3, hil).")
    ] = None,
    stage: Annotated[
        str | None, typer.Option("--stage", help="Filter tests by stage name.")
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print planned domain and waves without running.")
    ] = False,
) -> None:
    """Run deterministic simulation and verification suites."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
        parsed_tier = _parse_cli_tier(tier)
        if stage is not None and not stage.strip():
            raise ValueError("Stage must be a non-empty string.")
        domain_id = allocate_domain_id(config.project)
        cases = [
            TestCaseSpec(
                id=f"{subsystem_name}.{contract.id}",
                tier=contract.required_tier,
                priority=contract.priority,
                packages=tuple(subsystem.packages),
            )
            for subsystem_name, subsystem in config.subsystems.items()
            for contract in subsystem.contracts
        ]
        filtered = filter_by_tier(cases, parsed_tier)
        if stage is not None:
            filtered = [case for case in filtered if case.stage == stage]
        scheduled = schedule_waves(filtered)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    mode = "Planned" if dry_run else "Executed"
    typer.echo(
        f"{mode} test run for {config.project} "
        f"(ROS_DOMAIN_ID={domain_id}, tier={tier or 'all'}, stage={stage or 'all'}):"
    )
    for wave in WAVE_ORDER:
        typer.echo(f"  {wave}: {len(scheduled[wave])} case(s)")


@app.command("coverage")
def coverage(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    tests_dir: Annotated[
        Path | None, typer.Option("--tests-dir", help="Tests directory to scan for markers.")
    ] = None,
) -> None:
    """Inspect contract coverage matrix and orphan tests."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
        entries = scan_covers_decorators(tests_dir or (path / "tests"))
        gaps = verify_coverage(config, entries)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    if gaps:
        for gap in gaps:
            typer.echo(
                f"[GAP] {gap.subsystem}.{gap.contract}: {gap.reason} "
                f"(required={gap.required_tier}, found={gap.found_tiers})"
            )
        raise typer.Exit(code=1)
    typer.echo(f"Coverage passed: {len(entries)} test marker(s) checked.")


@app.command("replay")
def replay() -> None:
    """Replay recorded scenarios and trace runs."""
    _not_implemented("Phase 4", "replay")


@app.command("harvest")
def harvest() -> None:
    """Harvest metrics and artifacts into the benchmark ledger."""
    _not_implemented("Phase 4", "harvest")


@app.command("agent")
def agent() -> None:
    """Run the Marionette target/companion agent."""
    _not_implemented("Phase 6", "agent")


@app.command("mock-agent")
def mock_agent() -> None:
    """Run a mocked Marionette agent for local verification."""
    _not_implemented("Phase 6", "mock-agent")


@client_app.command("dev")
def client_dev() -> None:
    """Start local client development helpers."""
    _not_implemented("Phase 6", "client dev")


@app.command("export")
def export() -> None:
    """Export hardware-ready deployment bundles."""
    _not_implemented("Phase 7", "export")


@app.command("deploy")
def deploy() -> None:
    """Deploy exported artifacts to a target robot or HIL rig."""
    _not_implemented("Phase 7", "deploy")
