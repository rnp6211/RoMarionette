"""Testing, A/B compare, render, coverage, replay, and harvest CLI commands."""

import json
from pathlib import Path
from typing import Annotated

import typer

from romarionette.cli.common import _DEFAULT_WORKSPACE, _parse_cli_tier
from romarionette.core import (
    WAVE_ORDER,
    TestCaseSpec,
    filter_by_tier,
    load_workspace_config,
    scan_covers_decorators,
    schedule_waves,
    verify_coverage,
)
from romarionette.core.artifacts.evidence import render_bundle_media
from romarionette.core.artifacts.recorder import load_mcap_events
from romarionette.core.artifacts.reporter import harvest_anomalies
from romarionette.core.testing.compare import compare_artifact_bundles, run_ab_comparison
from romarionette.core.testing.orchestrator import (
    TestRunConfig,
    compare_baseline_only,
    format_trend_report,
    run_test_session,
    validate_chaos_profile,
)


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


def register_testing_commands(app: typer.Typer) -> None:
    app.command("test")(test)
    app.command("compare")(compare)
    app.command("render")(render)
    app.command("coverage")(coverage)
    app.command("replay")(replay)
    app.command("harvest")(harvest)
