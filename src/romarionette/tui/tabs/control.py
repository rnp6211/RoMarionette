"""Control tab view-model delegating to workspace doctor and core actions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from romarionette.core.workspace.audit import audit_workspace
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.skills import (
    check_agent_skills_freshness,
    format_skill_sync_report,
    sync_agent_skills,
)
from romarionette.core.workspace.workspace import DoctorCheck, ready_workspace, run_doctor
from romarionette.tui.tabs._shared import load_optional_config

TAB_ID = "control"
TAB_TITLE = "Control"
DEFAULT_CLI_COMMAND = "romarionette doctor"


@dataclass(frozen=True, slots=True)
class ActionResult:
    """Structured result returned by a TUI action runner."""

    ok: bool
    cli_command: str
    title: str
    output: str


@dataclass(frozen=True, slots=True)
class ControlSnapshot:
    """Structured workspace health snapshot for the Control tab."""

    workspace: Path
    project: str
    target_profile: str
    checks: list[DoctorCheck]


def load_control_snapshot(workspace_root: Path) -> ControlSnapshot:
    """Load workspace metadata and doctor checks."""
    config, _error = load_optional_config(workspace_root)
    project = config.project if config is not None else workspace_root.name
    profile = config.target.profile if config is not None else "unconfigured"
    checks = run_doctor(workspace_root)
    return ControlSnapshot(
        workspace=workspace_root,
        project=project,
        target_profile=profile,
        checks=checks,
    )


def run_control_action(
    workspace_root: Path,
    action: str,
    *,
    ci: bool = False,
    changed: bool = False,
    agent_url: str | None = None,
) -> ActionResult:
    """Execute a Control tab action by delegating strictly to ``romarionette.core``."""
    if action == "doctor":
        checks = run_doctor(workspace_root)
        ok = all(c.ok for c in checks)
        lines = [f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks]
        return ActionResult(
            ok=ok,
            cli_command="romarionette doctor",
            title="Doctor Check",
            output="\n".join(lines),
        )
    if action == "ready":
        cmd = "romarionette ready --ci" if ci else "romarionette ready"
        try:
            checks = ready_workspace(workspace_root, ci=ci)
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command=cmd,
                title="Ready",
                output=f"Error: {exc}",
            )
        ok = all(c.ok for c in checks)
        lines = [f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks]
        return ActionResult(
            ok=ok,
            cli_command=cmd,
            title="Ready",
            output="\n".join(lines),
        )
    if action == "skills_check":
        fresh, issues = check_agent_skills_freshness(workspace_root)
        return ActionResult(
            ok=fresh,
            cli_command="romarionette skills check",
            title="Skills Check",
            output="Skills are up to date." if fresh else "\n".join(issues),
        )
    if action == "sync":
        config, error = load_optional_config(workspace_root)
        if config is None:
            return ActionResult(
                ok=False,
                cli_command="romarionette sync",
                title="Sync Generated",
                output=f"Error: {error or 'Missing marionette.yaml'}",
            )
        try:
            written = sync_generated(config, workspace_root)
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette sync",
                title="Sync Generated",
                output=f"Error: {exc}",
            )
        return ActionResult(
            ok=True,
            cli_command="romarionette sync",
            title="Sync Generated",
            output=f"Synced {len(written)} generated file(s).",
        )
    if action == "skills_sync":
        try:
            skill_report = sync_agent_skills(workspace_root)
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette skills sync",
                title="Sync Skills",
                output=f"Error: {exc}",
            )
        return ActionResult(
            ok=not skill_report.conflicts,
            cli_command="romarionette skills sync",
            title="Sync Skills",
            output=format_skill_sync_report(skill_report),
        )
    if action == "export_hw":
        config, error = load_optional_config(workspace_root)
        if config is None:
            return ActionResult(
                ok=False,
                cli_command="romarionette export --all --verify",
                title="Export Hardware",
                output=f"Error: {error or 'Missing marionette.yaml'}",
            )
        from romarionette.core.hardware import write_hardware_export

        try:
            res = write_hardware_export(
                config,
                workspace_root / ".marionette" / "exports",
                workspace_root=workspace_root,
                fmt="bundle",
                verify_gates=True,
            )
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette export --all --verify",
                title="Export Hardware",
                output=f"Error: {exc}",
            )
        robot_count = len(res.get("robots", {}))
        return ActionResult(
            ok=True,
            cli_command="romarionette export --all --verify",
            title="Export Hardware",
            output=f"Exported {robot_count} isolated robot bundle(s): {res['manifest_path']}",
        )
    if action == "hw_pipeline":
        from romarionette.core.hardware import run_hardware_pipeline

        try:
            report = run_hardware_pipeline(
                workspace_root,
                stages=("preflight", "hil", "export", "deploy"),
                execute_deploy=False,
            )
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette pipeline --stages preflight,hil,export,deploy",
                title="HW Pipeline",
                output=f"Error: {exc}",
            )
        lines = [f"[{s.status.upper()}] {s.stage}: {s.detail}" for s in report.stages]
        return ActionResult(
            ok=report.passed,
            cli_command="romarionette pipeline --stages preflight,hil,export,deploy",
            title="HW Pipeline",
            output="\n".join(lines),
        )
    if action == "audit":
        cmd = "romarionette audit --changed" if changed else "romarionette audit"
        config, error = load_optional_config(workspace_root)
        if config is None:
            return ActionResult(
                ok=False,
                cli_command=cmd,
                title="Audit",
                output=f"Error: {error or 'Missing marionette.yaml'}",
            )
        violations = audit_workspace(workspace_root, config, changed_only=changed)
        if not violations:
            return ActionResult(
                ok=True,
                cli_command=cmd,
                title="Audit",
                output="Audit passed: 0 violations.",
            )
        return ActionResult(
            ok=False,
            cli_command=cmd,
            title="Audit",
            output="\n".join(v.format() for v in violations),
        )
    if action == "estop":
        if agent_url:
            import urllib.request

            target = agent_url.rstrip("/") + "/estop"
            try:
                req = urllib.request.Request(target, data=b"{}", method="POST")
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    return ActionResult(
                        ok=200 <= resp.status < 300,
                        cli_command=f"POST {target}",
                        title="Soft E-Stop",
                        output=f"SOFT E-STOP sent to {target} (HTTP {resp.status}).",
                    )
            except OSError as exc:
                return ActionResult(
                    ok=False,
                    cli_command=f"POST {target}",
                    title="Soft E-Stop",
                    output=f"Failed to send SOFT E-STOP to {target}: {exc}",
                )
        return ActionResult(
            ok=True,
            cli_command="romarionette agent --profile sim",
            title="Soft E-Stop",
            output="SOFT E-STOP requested (no live agent connected in local TUI session).",
        )
    return ActionResult(
        ok=False,
        cli_command="romarionette doctor",
        title="Unknown Action",
        output=f"Unknown control action: {action!r}",
    )


def build_summary(workspace_root: Path) -> str:
    """Render workspace health and readiness summary from ``run_doctor``."""
    snapshot = load_control_snapshot(workspace_root)
    lines = [f"Workspace: {snapshot.workspace}"]
    for check in snapshot.checks:
        status = "OK" if check.ok else "FAIL"
        lines.append(f"[{status}] {check.name}: {check.detail}")
    return "\n".join(lines)
