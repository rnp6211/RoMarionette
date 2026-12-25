"""Tests tab view-model delegating to deterministic wave planning."""

from __future__ import annotations

from pathlib import Path

from romarionette.core.runner import (
    WAVE_ORDER,
    TestCaseSpec,
    allocate_domain_id,
    schedule_waves,
)
from romarionette.tui.tabs._shared import load_optional_config

TAB_ID = "tests"
TAB_TITLE = "Tests"
DEFAULT_CLI_COMMAND = "romarionette test --dry-run"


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
