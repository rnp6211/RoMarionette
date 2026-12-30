"""Tests tab view-model delegating to deterministic wave planning and coverage."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from romarionette.core.testing.coverage import scan_covers_decorators, verify_coverage
from romarionette.core.testing.orchestrator import (
    TestRunConfig,
    format_trend_report,
    run_test_session,
)
from romarionette.core.testing.runner import (
    WAVE_ORDER,
    TestCaseSpec,
    allocate_domain_id,
    schedule_waves,
)
from romarionette.tui.tabs._shared import load_optional_config
from romarionette.tui.tabs.control import ActionResult

TAB_ID = "tests"
TAB_TITLE = "Tests"
DEFAULT_CLI_COMMAND = "romarionette test --dry-run"


@dataclass(frozen=True, slots=True)
class ContractRow:
    """Table row describing one contract and its static coverage badge."""

    subsystem: str
    contract: str
    tier: str
    priority: int
    wave: str
    coverage_status: str


@dataclass(frozen=True, slots=True)
class TestsSnapshot:
    """Structured snapshot for the Tests tab."""

    project: str
    domain_id: int | None
    suites: list[str]
    rows: list[ContractRow]
    chaos_profiles: list[str] = field(default_factory=list)
    error: str | None = None


def load_tests_snapshot(workspace_root: Path) -> TestsSnapshot:
    """Load wave schedule and contract coverage badges for ``workspace_root``."""
    config, error = load_optional_config(workspace_root)
    if error is not None:
        return TestsSnapshot(
            project=workspace_root.name,
            domain_id=None,
            suites=[],
            rows=[],
            error=error,
        )
    if config is None:
        return TestsSnapshot(
            project=workspace_root.name,
            domain_id=None,
            suites=[],
            rows=[],
            error=None,
        )

    domain_id = allocate_domain_id(config.project)
    tests_dir = workspace_root / "tests"
    gap_map: dict[tuple[str, str], str] = {}
    if tests_dir.is_dir():
        try:
            entries = scan_covers_decorators(tests_dir)
            for gap in verify_coverage(config, entries):
                gap_map[(gap.subsystem, gap.contract)] = (
                    "OVER-TIERED" if gap.reason == "over_tiered" else "MISSING"
                )
        except Exception:  # noqa: BLE001, S110
            pass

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
    scheduled = schedule_waves(cases)
    wave_by_id: dict[str, str] = {}
    for wave_name, wave_cases in scheduled.items():
        for case in wave_cases:
            wave_by_id[case.id] = wave_name

    rows: list[ContractRow] = []
    for subsystem_name, subsystem in sorted(config.subsystems.items()):
        for contract in subsystem.contracts:
            cid = f"{subsystem_name}.{contract.id}"
            status = gap_map.get((subsystem_name, contract.id), "COVERED")
            rows.append(
                ContractRow(
                    subsystem=subsystem_name,
                    contract=contract.id,
                    tier=str(contract.required_tier),
                    priority=contract.priority,
                    wave=wave_by_id.get(cid, "readonly-parallel"),
                    coverage_status=status,
                )
            )

    return TestsSnapshot(
        project=config.project,
        domain_id=domain_id,
        suites=sorted(config.test_suites),
        rows=rows,
        chaos_profiles=sorted(config.chaos.profiles),
    )


def load_chaos_profiles(workspace_root: Path) -> list[str]:
    """Return sorted chaos profile names declared in ``marionette.yaml``."""
    config, _error = load_optional_config(workspace_root)
    if config is None:
        return []
    return sorted(config.chaos.profiles)


def cycle_chaos_profile(current: str | None, profiles: Sequence[str]) -> str | None:
    """Cycle ``None -> profiles[0] -> ... -> profiles[-1] -> None``."""
    if not profiles:
        return None
    if current is None or current not in profiles:
        return profiles[0]
    idx = list(profiles).index(current)
    if idx + 1 < len(profiles):
        return profiles[idx + 1]
    return None


def format_chaos_button_label(chaos_profile: str | None) -> str:
    """Format the compact Tests toolbar chaos selector button label with key badge."""
    return f"[z] Chaos: {chaos_profile or 'none'}"


def build_tests_cli_command(
    *,
    tier: str | None = None,
    stage: str | None = None,
    changed: bool = False,
    attach: bool = False,
    fail_fast: bool = False,
    retries: int = 0,
    dry_run: bool = False,
    render_media: bool = False,
    profile: str | None = None,
    backend: str | None = None,
    require_expectations: str | None = None,
    suite: str | None = None,
    chaos_profile: str | None = None,
    chaos_seed: int | None = None,
) -> str:
    """Build the canonical ``romarionette test`` CLI command string."""
    parts = ["romarionette", "test"]
    if tier:
        parts.extend(["--tier", tier])
    if suite:
        parts.extend(["--suite", suite])
    if stage:
        parts.extend(["--stage", stage])
    if backend:
        parts.extend(["--backend", backend])
    if changed:
        parts.append("--changed")
    if attach:
        parts.append("--attach")
    if fail_fast:
        parts.append("--fail-fast")
    if retries > 0:
        parts.extend(["--retries", str(retries)])
    if dry_run:
        parts.append("--dry-run")
    if render_media:
        parts.append("--render-media")
    if profile:
        parts.extend(["--profile", profile])
    if require_expectations:
        parts.extend(["--require-expectations", require_expectations])
    if chaos_profile:
        parts.extend(["--chaos", chaos_profile])
    if chaos_seed is not None:
        parts.extend(["--chaos-seed", str(chaos_seed)])
    return " ".join(parts)


def run_trend_action(workspace_root: Path) -> ActionResult:
    """Render recent benchmark ledger trends via ``core/orchestrator.py``."""
    return ActionResult(
        ok=True,
        cli_command="romarionette test --trend",
        title="Benchmark Trend",
        output=format_trend_report(workspace_root),
    )


def run_tests_action(
    workspace_root: Path,
    *,
    tier: str | None = None,
    stage: str | None = None,
    changed: bool = False,
    attach: bool = False,
    fail_fast: bool = False,
    retries: int = 0,
    dry_run: bool = False,
    render_media: bool = False,
    profile: str | None = None,
    backend: str | None = None,
    require_expectations: str | None = None,
    suite: str | None = None,
    chaos_profile: str | None = None,
    chaos_seed: int | None = None,
) -> ActionResult:
    """Execute or dry-run tests via ``core/orchestrator.py``."""
    cli_cmd = build_tests_cli_command(
        tier=tier,
        stage=stage,
        changed=changed,
        attach=attach,
        fail_fast=fail_fast,
        retries=retries,
        dry_run=dry_run,
        render_media=render_media,
        profile=profile,
        backend=backend,
        require_expectations=require_expectations,
        suite=suite,
        chaos_profile=chaos_profile,
        chaos_seed=chaos_seed,
    )

    config, error = load_optional_config(workspace_root)
    if config is None:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Test Run",
            output=f"Error: {error or 'Missing marionette.yaml'}",
        )
    parsed_tier: int | str | None = None
    if tier is not None:
        parsed_tier = int(tier) if tier in {"1", "2", "3"} else tier
    try:
        outcome = run_test_session(
            workspace_root,
            config,
            TestRunConfig(
                suite=suite,
                tier=parsed_tier,
                stage=stage,
                changed=changed,
                attach=attach,
                fail_fast=fail_fast,
                retries=retries,
                profile=profile,
                backend=backend,
                render_media=render_media,
                require_expectations=require_expectations,
                dry_run=dry_run,
                chaos_profile=chaos_profile or None,
                chaos_seed=chaos_seed,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        return ActionResult(ok=False, cli_command=cli_cmd, title="Test Run", output=f"Error: {exc}")

    lines = [
        f"ROS_DOMAIN_ID={outcome.domain_id} suites={len(outcome.cases)} exit={outcome.exit_code}"
    ]
    for case in outcome.cases:
        lines.append(f"  [{case.status.upper()}] {case.full_name} ({case.wall_time_s:.2f}s)")
    if outcome.root_cause_card:
        lines.append(outcome.root_cause_card)
    return ActionResult(
        ok=outcome.exit_code == 0,
        cli_command=cli_cmd,
        title="Test Run",
        output="\n".join(lines),
    )


def run_coverage_action(workspace_root: Path) -> ActionResult:
    """Verify static ``@covers`` contract coverage via ``core/coverage.py``."""
    cli_cmd = "romarionette coverage"
    config, error = load_optional_config(workspace_root)
    if config is None:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Coverage",
            output=f"Error: {error or 'Missing marionette.yaml'}",
        )
    try:
        entries = scan_covers_decorators(workspace_root / "tests")
        gaps = verify_coverage(config, entries)
    except Exception as exc:  # noqa: BLE001
        return ActionResult(ok=False, cli_command=cli_cmd, title="Coverage", output=f"Error: {exc}")
    if not gaps:
        return ActionResult(
            ok=True,
            cli_command=cli_cmd,
            title="Coverage",
            output=f"Coverage passed: {len(entries)} test marker(s) checked.",
        )
    lines = [
        f"[GAP] {g.subsystem}.{g.contract}: {g.reason} (required={g.required_tier}, found={g.found_tiers})"
        for g in gaps
    ]
    return ActionResult(ok=False, cli_command=cli_cmd, title="Coverage", output="\n".join(lines))


def build_summary(workspace_root: Path) -> str:
    """Render deterministic wave plan and test-suite overview for ``workspace_root``."""
    config, error = load_optional_config(workspace_root)
    if error is not None:
        return f"Workspace: {workspace_root}\nInvalid marionette.yaml: {error}"
    if config is None:
        return (
            f"Workspace: {workspace_root}\n"
            "No marionette.yaml found. Run 'romarionette init' to configure tests.\n"
            f"Waves: {', '.join(WAVE_ORDER)}"
        )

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
    scheduled = schedule_waves(cases)

    lines = [
        f"Project: {config.project}",
        f"ROS_DOMAIN_ID: {domain_id}",
        f"Configured suites: {len(config.test_suites)}",
    ]
    for wave in WAVE_ORDER:
        lines.append(f"  {wave}: {len(scheduled[wave])} case(s)")
    return "\n".join(lines)
