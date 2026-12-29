"""Tests tab view-model delegating to deterministic wave planning and coverage."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from romarionette.core.testing.coverage import scan_covers_decorators, verify_coverage
from romarionette.core.testing.orchestrator import TestRunConfig, run_test_session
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
    )


def run_tests_action(
    workspace_root: Path,
    *,
    changed: bool = False,
    dry_run: bool = False,
    suite: str | None = None,
) -> ActionResult:
    """Execute or dry-run tests via ``core/orchestrator.py``."""
    parts = ["romarionette", "test"]
    if suite:
        parts.extend(["--suite", suite])
    if changed:
        parts.append("--changed")
    if dry_run:
        parts.append("--dry-run")
    cli_cmd = " ".join(parts)

    config, error = load_optional_config(workspace_root)
    if config is None:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Test Run",
            output=f"Error: {error or 'Missing marionette.yaml'}",
        )
    try:
        outcome = run_test_session(
            workspace_root,
            config,
            TestRunConfig(suite=suite, changed=changed, dry_run=dry_run),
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
