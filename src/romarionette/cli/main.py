"""Thin Typer CLI entrypoint for RoMarionette."""

import json
import sys
from pathlib import Path
from typing import Annotated, Literal

import typer

from romarionette import __version__
from romarionette.agent.mock_agent import MockAgent
from romarionette.agent.server import create_agent_app, format_agent_qr, serve_agent
from romarionette.core import (
    WAVE_ORDER,
    DoctorCheck,
    TestCaseSpec,
    audit_workspace,
    check_agent_skills_freshness,
    filter_by_tier,
    format_skill_sync_report,
    init_workspace,
    load_workspace_config,
    ready_workspace,
    resolve_skills,
    run_doctor,
    scan_covers_decorators,
    schedule_waves,
    sync_agent_skills,
    sync_refs,
    verify_coverage,
)
from romarionette.core.artifacts.evidence import render_bundle_media
from romarionette.core.artifacts.recorder import load_mcap_events
from romarionette.core.artifacts.reporter import harvest_anomalies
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
from romarionette.core.sim.chaos import resolve_agent_chaos_config
from romarionette.core.testing.compare import compare_artifact_bundles, run_ab_comparison
from romarionette.core.testing.orchestrator import (
    TestRunConfig,
    compare_baseline_only,
    format_trend_report,
    run_test_session,
    validate_chaos_profile,
)
from romarionette.core.workspace.codegen import sync_workspace
from romarionette.tui import launch_tui

_DEFAULT_WORKSPACE = Path(".")

app = typer.Typer(
    name="romarionette",
    help="Control plane, deterministic test harness, profiler, and hardware exporter for ROS 2 robotics.",
    no_args_is_help=False,
)

refs_app = typer.Typer(
    help="Manage external reference repositories.",
    no_args_is_help=True,
)
client_app = typer.Typer(
    help="Manage client-side runtime helpers.",
    no_args_is_help=True,
)
skills_app = typer.Typer(
    help="Manage cross-agent Marionette skills.",
    no_args_is_help=True,
)
app.add_typer(refs_app, name="refs")
app.add_typer(client_app, name="client")
app.add_typer(skills_app, name="skills")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"romarionette {__version__}")
        raise typer.Exit()


def _encode_console_safe(text: str, encoding: str | None = None) -> str:
    """Replace characters unencodable on the active console stream instead of crashing."""
    chosen = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return text.encode(chosen, errors="replace").decode(chosen, errors="replace")
    except LookupError:
        return text


def _echo_console_safe(text: str) -> None:
    typer.echo(_encode_console_safe(text))


def _print_checks(checks: list[DoctorCheck]) -> None:
    """Render doctor checks and exit non-zero if any check failed."""
    for check in checks:
        status = "OK" if check.ok else "FAIL"
        typer.echo(f"[{status}] {check.name}: {check.detail}")
    if any(not check.ok for check in checks):
        raise typer.Exit(code=1)


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the romarionette version and exit.",
    ),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory for default UI launch.")
    ] = _DEFAULT_WORKSPACE,
    role: Annotated[
        str | None, typer.Option("--role", help="Optional TUI role override (robot or client).")
    ] = None,
) -> None:
    """RoMarionette control-plane CLI (launches the interactive TUI when invoked with no command)."""
    if ctx.invoked_subcommand is None:
        try:
            if role is not None:
                launch_tui(path, role=role)
            else:
                launch_tui(path)
        except (RuntimeError, ValueError) as exc:
            typer.echo(
                f"Error: {exc}\nTip: run 'romarionette --help' for CLI commands.",
                err=True,
            )
            raise typer.Exit(code=1) from exc


@app.command("ui")
def ui(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    role: Annotated[
        str | None, typer.Option("--role", help="Optional TUI role override (robot or client).")
    ] = None,
) -> None:
    """Launch the interactive terminal UI."""
    try:
        if role is not None:
            launch_tui(path, role=role)
        else:
            launch_tui(path)
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("init")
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


@app.command("sync")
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


@app.command("audit")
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
    suite: Annotated[
        str | None, typer.Option("--suite", help="Run only the named test suite.")
    ] = None,
    changed: Annotated[
        bool, typer.Option("--changed", help="Run only suites impacted by git diff.")
    ] = False,
    attach: Annotated[
        bool, typer.Option("--attach", help="Attach to an already running simulation.")
    ] = False,
    fail_fast: Annotated[
        bool, typer.Option("--fail-fast", help="Stop on the first failing suite.")
    ] = False,
    retries: Annotated[
        int, typer.Option("--retries", help="Number of retries for failed suites.")
    ] = 0,
    profile: Annotated[
        str | None, typer.Option("--profile", help="Profiler mode (e.g. deep).")
    ] = None,
    backend: Annotated[
        str | None, typer.Option("--backend", help="Sim backend override (fake|ros2).")
    ] = None,
    progress: Annotated[
        str, typer.Option("--progress", help="Live progress output mode (auto|on|off).")
    ] = "auto",
    baseline: Annotated[
        Path | None, typer.Option("--baseline", help="Baseline JSON for regression comparison.")
    ] = None,
    save_baseline: Annotated[
        Path | None, typer.Option("--save-baseline", help="Write metrics baseline JSON on pass.")
    ] = None,
    compare_only: Annotated[
        bool, typer.Option("--compare-only", help="Compare --output against --baseline only.")
    ] = False,
    trend: Annotated[
        bool, typer.Option("--trend", help="Print recent benchmark ledger trends and exit.")
    ] = False,
    output: Annotated[
        Path | None, typer.Option("--output", help="Artifact directory or summary JSON path.")
    ] = None,
    render_media: Annotated[
        bool,
        typer.Option(
            "--render-media",
            help="Opt-in to render evidence_sheet.png and evidence.mp4 when [media]/ffmpeg exist.",
        ),
    ] = False,
    require_expectations: Annotated[
        str | None,
        typer.Option(
            "--require-expectations",
            help="Override testing.require_expectations gate (off|warn|error).",
        ),
    ] = None,
    chaos: Annotated[
        str | None,
        typer.Option("--chaos", help="Activate a named chaos profile from marionette.yaml."),
    ] = None,
    chaos_seed: Annotated[
        int | None,
        typer.Option("--chaos-seed", help="Override the deterministic seed for --chaos."),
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
        try:
            validated_chaos = validate_chaos_profile(config, chaos)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--chaos") from exc
        if trend:
            typer.echo(format_trend_report(path))
            return
        if compare_only:
            if baseline is None or output is None:
                raise ValueError("--compare-only requires both --baseline and --output.")
            regressions = compare_baseline_only(output, baseline)
            if regressions:
                for diff in regressions:
                    typer.echo(
                        f"[REGRESSION] {diff.test_name}.{diff.metric}: "
                        f"{diff.baseline} -> {diff.candidate}"
                    )
                raise typer.Exit(code=3)
            typer.echo("Baseline comparison passed: 0 regressions.")
            return

        run_cfg = TestRunConfig(
            suite=suite,
            tier=parsed_tier,
            stage=stage,
            changed=changed,
            attach=attach,
            fail_fast=fail_fast,
            retries=retries,
            profile=profile,
            backend=backend,
            progress=progress,
            baseline_path=baseline,
            save_baseline_path=save_baseline,
            output_dir=output,
            render_media=render_media,
            require_expectations=require_expectations,
            chaos_profile=validated_chaos,
            chaos_seed=chaos_seed,
            dry_run=dry_run,
        )
        outcome = run_test_session(path, config, run_cfg)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    mode = "Planned" if dry_run else "Executed"
    typer.echo(
        f"{mode} test run for {config.project} "
        f"(ROS_DOMAIN_ID={outcome.domain_id}, tier={tier or 'all'}, stage={stage or 'all'}): "
        f"{len(outcome.cases)} suite(s), exit={outcome.exit_code}"
    )
    if dry_run:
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
        for wave in WAVE_ORDER:
            typer.echo(f"  {wave}: {len(scheduled[wave])} case(s)")
    if outcome.root_cause_card:
        typer.echo(outcome.root_cause_card)
    if outcome.exit_code != 0:
        raise typer.Exit(code=outcome.exit_code)


@app.command("compare")
def compare(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    base_ref: Annotated[str | None, typer.Option("--base-ref", help="Baseline git ref.")] = None,
    cand_ref: Annotated[str | None, typer.Option("--cand-ref", help="Candidate git ref.")] = None,
    base_config: Annotated[
        Path | None, typer.Option("--base-config", help="Baseline config override path.")
    ] = None,
    cand_config: Annotated[
        Path | None, typer.Option("--cand-config", help="Candidate config override path.")
    ] = None,
    chaos_a: Annotated[
        str | None,
        typer.Option("--chaos-a", help="Baseline chaos profile ('none' or profile name)."),
    ] = None,
    chaos_b: Annotated[
        str | None,
        typer.Option("--chaos-b", help="Candidate chaos profile ('none' or profile name)."),
    ] = None,
    base_dir: Annotated[
        Path | None, typer.Option("--base-dir", help="Offline baseline artifact bundle dir.")
    ] = None,
    cand_dir: Annotated[
        Path | None, typer.Option("--cand-dir", help="Offline candidate artifact bundle dir.")
    ] = None,
    rounds: Annotated[
        int, typer.Option("--rounds", help="Interleaved A/B rounds (default 3 for Student-t CI).")
    ] = 3,
    suite: Annotated[str | None, typer.Option("--suite", help="Suite name filter.")] = None,
    tier: Annotated[
        str | None, typer.Option("--tier", help="Tier filter (unit, 1, 2, 3, hil).")
    ] = None,
    attach: Annotated[
        bool, typer.Option("--attach", help="Attach to an already-running simulation.")
    ] = False,
    backend: Annotated[
        str | None, typer.Option("--backend", help="Simulation backend override (auto|fake|ros2).")
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Output directory for comparison.json/.html/.mp4."),
    ] = None,
    allow_dual_diff: Annotated[
        bool,
        typer.Option("--allow-dual-diff", help="Allow code and config axes to differ together."),
    ] = False,
    video: Annotated[
        bool,
        typer.Option("--video/--no-video", help="Stitch comparison.mp4 when [media]/ffmpeg exist."),
    ] = False,
    no_slate: Annotated[
        bool,
        typer.Option(
            "--no-slate", help="Skip transition slate between candidate and baseline clips."
        ),
    ] = False,
) -> None:
    """Run interleaved statistical A/B comparison across git refs or saved artifact bundles."""
    try:
        if base_dir is not None or cand_dir is not None:
            if base_dir is None or cand_dir is None:
                raise ValueError("Offline compare requires both --base-dir and --cand-dir.")
            if chaos_a is not None or chaos_b is not None:
                raise ValueError(
                    "--chaos-a/--chaos-b cannot be combined with offline --base-dir/--cand-dir."
                )
            report = compare_artifact_bundles(base_dir, cand_dir, output_dir=output)
        else:
            config = load_workspace_config(path / "marionette.yaml")
            parsed_tier = _parse_cli_tier(tier)
            report = run_ab_comparison(
                path,
                config,
                base_ref=base_ref,
                cand_ref=cand_ref,
                base_config=base_config,
                cand_config=cand_config,
                chaos_a=chaos_a,
                chaos_b=chaos_b,
                rounds=rounds,
                suite=suite,
                tier=parsed_tier,
                attach=attach,
                backend=backend,
                output_dir=output,
                allow_dual_diff=allow_dual_diff,
                render_video=video,
                no_slate=no_slate,
            )
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    except (FileNotFoundError, RuntimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"A/B Compare [{report.verdict}] {report.suite}: "
        f"{report.base_label} ({report.base_passes}/{report.completed_rounds}) vs "
        f"{report.cand_label} ({report.cand_passes}/{report.completed_rounds})"
    )
    for reg in report.regressions:
        typer.echo(f"  [REGRESSION] {reg}")
    for imp in report.improvements:
        typer.echo(f"  [IMPROVED]   {imp}")
    if report.verdict == "REGRESSED":
        raise typer.Exit(code=3)
    if report.verdict == "UNVERIFIED":
        raise typer.Exit(code=2)


@app.command("render")
def render(
    bundle_dir: Annotated[
        Path,
        typer.Argument(help="Artifact bundle directory containing raw_frames/frames_meta.json."),
    ],
    fmt: Annotated[str, typer.Option("--format", help="Output format: png, mp4, or all.")] = "all",
) -> None:
    """Offline render evidence_sheet.png and/or evidence.mp4 from saved raw frames."""
    formats = ("png", "mp4") if fmt == "all" else (fmt,)
    status = render_bundle_media(bundle_dir, formats=formats)
    typer.echo(
        f"Render [{status['status']}]: outputs={status.get('outputs', [])} "
        f"reason={status.get('reason', '')}"
    )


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
def replay(
    recording: Annotated[Path, typer.Argument(help="Path to recorded JSONL event log.")],
    limit: Annotated[
        int, typer.Option("--limit", help="Maximum number of events to display.")
    ] = 20,
) -> None:
    """Replay recorded scenarios and trace runs."""
    try:
        if limit < 0:
            raise ValueError("Limit must be non-negative.")
        events = load_mcap_events(recording)
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    for event in events[:limit]:
        typer.echo(f"[{event.sim_time}] {event.topic} {json.dumps(event.payload)}")


@app.command("harvest")
def harvest(
    artifact_dir: Annotated[Path, typer.Argument(help="Artifact directory containing snapshots.")],
    dest: Annotated[
        Path, typer.Option("--dest", help="Destination directory for harvested snapshots.")
    ] = Path(".marionette/harvest"),
) -> None:
    """Harvest metrics and artifacts into the benchmark ledger."""
    copied = harvest_anomalies(artifact_dir, dest)
    if not copied:
        typer.echo("No new anomaly snapshots.")
        return
    for copied_path in copied:
        typer.echo(str(copied_path))


@app.command("agent")
def agent(
    profile: Annotated[str, typer.Option("--profile", help="Agent execution profile.")] = "sim",
    host: Annotated[str, typer.Option("--host", help="Agent HTTP listen host.")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port", help="Agent HTTP listen port.")] = 8081,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print pairing QR code and exit without launching.")
    ] = False,
    client_dist: Annotated[
        Path | None,
        typer.Option("--client-dist", help="Optional directory containing built PWA assets."),
    ] = None,
    chaos: Annotated[
        str | None,
        typer.Option("--chaos", help="Chaos profile name or JSON AgentLinkChaosConfig."),
    ] = None,
    chaos_seed: Annotated[
        int | None,
        typer.Option("--chaos-seed", help="Override deterministic seed for agent link chaos."),
    ] = None,
) -> None:
    """Run the Marionette target/companion agent."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    try:
        chaos_config = resolve_agent_chaos_config(
            chaos,
            seed=chaos_seed,
            workspace_config=config,
        )
    except (TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--chaos") from exc

    typer.echo(format_agent_qr(f"http://localhost:{port}"))
    if dry_run:
        return

    try:
        agent_kwargs: dict[str, object] = {"profile": profile}
        if client_dist is not None:
            agent_kwargs["client_dist_dir"] = client_dist
        if chaos_config is not None:
            agent_kwargs["chaos_config"] = chaos_config
        asgi_app = create_agent_app(path, **agent_kwargs)
        typer.echo(f"Serving agent for {config.project} on http://{host}:{port} ...")
        serve_agent(asgi_app, host=host, port=port)
    except RuntimeError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command("mock-agent")
def mock_agent(
    deadman_ms: Annotated[
        int, typer.Option("--deadman-ms", help="Deadman lease timeout in milliseconds.")
    ] = 200,
    ticks: Annotated[
        int, typer.Option("--ticks", help="Number of synthetic sim-time steps to emit.")
    ] = 3,
    bag: Annotated[
        Path | None, typer.Option("--bag", help="Optional JSONL recording to replay.")
    ] = None,
    host: Annotated[str, typer.Option("--host", help="Mock server listen host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Mock server listen port.")] = 8081,
    serve: Annotated[
        bool, typer.Option("--serve", help="Run a live HTTP/WebSocket mock server via uvicorn.")
    ] = False,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    client_dist: Annotated[
        Path | None,
        typer.Option("--client-dist", help="Optional directory containing built PWA assets."),
    ] = None,
) -> None:
    """Run a mocked Marionette agent for local verification."""
    if serve:
        typer.echo(format_agent_qr(f"http://{host}:{port}"))
        try:
            asgi_app = create_agent_app(
                path,
                profile="mock",
                deadman_timeout_s=deadman_ms / 1000.0,
                bag_path=bag,
                client_dist_dir=client_dist,
            )
            serve_agent(asgi_app, host=host, port=port)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        return
    try:
        if ticks < 0:
            raise ValueError("Ticks must be non-negative.")
        mock = MockAgent(deadman_timeout_s=deadman_ms / 1000.0)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    for step in range(ticks):
        sim_time = round(step * 0.1, 4)
        typer.echo(json.dumps(mock.telemetry_snapshot(sim_time)))


@client_app.command("dev")
def client_dev(
    target: Annotated[
        str, typer.Option("--target", help="Agent base URL to proxy to.")
    ] = "http://localhost:8081",
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print resolved proxy target and exit.")
    ] = False,
) -> None:
    """Start local client development helpers."""
    _ = dry_run
    typer.echo(f"Client proxy target: {target} (workspace: {path})")


@app.command("export")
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


@app.command("deploy")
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


@app.command("pipeline")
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


@app.command("guard-hook")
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
