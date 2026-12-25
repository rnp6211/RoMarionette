"""Control tab view-model delegating to workspace doctor checks."""

from __future__ import annotations

from pathlib import Path

from romarionette.core.workspace import run_doctor

TAB_ID = "control"
TAB_TITLE = "Control"
DEFAULT_CLI_COMMAND = "romarionette doctor"


def build_summary(workspace_root: Path) -> str:
    """Render workspace health and readiness summary from ``run_doctor``."""
    checks = run_doctor(workspace_root)
    lines = [f"Workspace: {workspace_root}"]
    for check in checks:
        status = "OK" if check.ok else "FAIL"
        lines.append(f"[{status}] {check.name}: {check.detail}")
    return "\n".join(lines)
