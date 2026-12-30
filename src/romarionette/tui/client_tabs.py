"""Pure-Python view-models for the 4-tab Marionette Client (PWA) TUI cockpit."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.workspace.codegen import (
    check_client_generated_freshness,
    compute_config_sha256,
    resolve_client_contract,
    sync_client_generated,
)
from romarionette.core.workspace.schema import load_client_config
from romarionette.core.workspace.skills import (
    check_agent_skills_freshness,
    format_skill_sync_report,
    sync_agent_skills,
)
from romarionette.core.workspace.workspace import DoctorCheck, ready_workspace, run_doctor
from romarionette.tui.tabs.control import ActionResult
from romarionette.tui.tabs.dev_refs import SkillItem, list_skill_items

CLIENT_TAB_META: tuple[tuple[str, str, str], ...] = (
    ("client_control", "Control", "romarionette doctor"),
    ("client_endpoints", "Endpoints", "romarionette mock-agent --serve"),
    ("client_generated", "TS & Dist", "romarionette sync"),
    ("client_dev", "Dev & Skills", "romarionette client dev"),
)


@dataclass(frozen=True, slots=True)
class ClientControlSnapshot:
    """Structured health and contract snapshot for a client workspace."""

    workspace: Path
    contract_source: str
    resolved_project: str
    config_sha256: str
    ts_fresh: bool
    checks: list[DoctorCheck]
    error: str | None = None


@dataclass(frozen=True, slots=True)
class EndpointRow:
    """Live or configured endpoint status row."""

    group: str
    url: str
    status: str
    detail: str


def read_text_preview(path: Path, max_lines: int = 80) -> str:
    """Read leading lines of a text file safely for TUI preview."""
    if not path.is_file():
        return f"File not found: {path}"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return f"Error reading {path}: {exc}"
    return "\n".join(lines[:max_lines])


def load_client_control_snapshot(workspace_root: Path) -> ClientControlSnapshot:
    """Load client manifest, resolved contract hash, TS freshness, and doctor checks."""
    manifest = workspace_root / "marionette-client.yaml"
    checks = run_doctor(workspace_root)
    if not manifest.is_file():
        return ClientControlSnapshot(
            workspace=workspace_root,
            contract_source="missing",
            resolved_project="unconfigured",
            config_sha256="",
            ts_fresh=False,
            checks=checks,
            error="Missing marionette-client.yaml",
        )
    try:
        client_cfg = load_client_config(manifest)
    except Exception as exc:  # noqa: BLE001
        return ClientControlSnapshot(
            workspace=workspace_root,
            contract_source="invalid",
            resolved_project="error",
            config_sha256="",
            ts_fresh=False,
            checks=checks,
            error=str(exc),
        )
    try:
        robot_cfg = resolve_client_contract(client_cfg, workspace_root)
        project = robot_cfg.project
        sha = compute_config_sha256(robot_cfg)[:12]
        fresh = check_client_generated_freshness(client_cfg, workspace_root)
        err = None
    except Exception as exc:  # noqa: BLE001
        project = "unresolved"
        sha = ""
        fresh = False
        err = str(exc)

    return ClientControlSnapshot(
        workspace=workspace_root,
        contract_source=client_cfg.contract_source,
        resolved_project=project,
        config_sha256=sha,
        ts_fresh=fresh,
        checks=checks,
        error=err,
    )


def run_client_action(workspace_root: Path, action: str) -> ActionResult:
    """Execute a Client cockpit action delegating strictly to ``romarionette.core``."""
    manifest = workspace_root / "marionette-client.yaml"
    if action == "doctor":
        checks = run_doctor(workspace_root)
        ok = all(c.ok for c in checks)
        return ActionResult(
            ok=ok,
            cli_command="romarionette doctor",
            title="Client Doctor",
            output="\n".join(f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks),
        )
    if action == "ready":
        try:
            checks = ready_workspace(workspace_root)
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette ready",
                title="Client Ready",
                output=f"Error: {exc}",
            )
        ok = all(c.ok for c in checks)
        return ActionResult(
            ok=ok,
            cli_command="romarionette ready",
            title="Client Ready",
            output="\n".join(f"[{'OK' if c.ok else 'FAIL'}] {c.name}: {c.detail}" for c in checks),
        )
    if action == "skills_check":
        fresh, issues = check_agent_skills_freshness(workspace_root)
        return ActionResult(
            ok=fresh,
            cli_command="romarionette skills check",
            title="Skills Check",
            output="Skills are up to date." if fresh else "\n".join(issues),
        )
    if action == "refs_sync":
        from romarionette.core.workspace.refs import resolve_workspace_refs_context, sync_refs

        try:
            profile, ref_sources = resolve_workspace_refs_context(workspace_root)
            refs_dir = sync_refs(workspace_root, profile, ref_sources=ref_sources)
            return ActionResult(
                ok=True,
                cli_command="romarionette refs sync",
                title="Refs Sync",
                output=f"Synced refs to {refs_dir}",
            )
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette refs sync",
                title="Refs Sync",
                output=f"Error: {exc}",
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
    if action == "sync":
        if not manifest.is_file():
            return ActionResult(
                ok=False,
                cli_command="romarionette sync",
                title="Sync TS Bindings",
                output="Error: Missing marionette-client.yaml",
            )
        try:
            client_cfg = load_client_config(manifest)
            written = sync_client_generated(client_cfg, workspace_root)
        except Exception as exc:  # noqa: BLE001
            return ActionResult(
                ok=False,
                cli_command="romarionette sync",
                title="Sync TS Bindings",
                output=f"Error: {exc}",
            )
        return ActionResult(
            ok=True,
            cli_command="romarionette sync",
            title="Sync TS Bindings",
            output="\n".join(f"Wrote {p}" for p in written),
        )
    return ActionResult(
        ok=False,
        cli_command="romarionette doctor",
        title="Unknown Action",
        output=f"Unknown client action: {action!r}",
    )


def list_configured_endpoints(workspace_root: Path) -> list[EndpointRow]:
    """List sim and field endpoints declared in ``marionette-client.yaml``."""
    manifest = workspace_root / "marionette-client.yaml"
    if not manifest.is_file():
        return []
    try:
        cfg = load_client_config(manifest)
    except Exception:  # noqa: BLE001
        return []
    rows = [
        EndpointRow(group="sim", url=url, status="UNCHECKED", detail="Press [p] to probe /health")
        for url in cfg.default_endpoints.sim
    ]
    rows.extend(
        EndpointRow(group="field", url=url, status="UNCHECKED", detail="Press [p] to probe /health")
        for url in cfg.default_endpoints.field
    )
    return rows


def probe_endpoint(url: str, *, timeout_s: float = 1.0) -> tuple[str, str]:
    """Probe ``<url>/health`` using stdlib ``urllib.request``."""
    target = url.rstrip("/") + "/health"
    try:
        with urllib.request.urlopen(target, timeout=timeout_s) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
                state = data.get("state", data.get("status", "ok"))
                return "ONLINE", f"HTTP {resp.status} state={state}"
            except ValueError:
                return "ONLINE", f"HTTP {resp.status}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return "OFFLINE", str(exc)


def probe_all_endpoints(workspace_root: Path, *, timeout_s: float = 1.0) -> list[EndpointRow]:
    """Probe all configured sim and field endpoints and return status rows."""
    rows: list[EndpointRow] = []
    for row in list_configured_endpoints(workspace_root):
        status, detail = probe_endpoint(row.url, timeout_s=timeout_s)
        rows.append(EndpointRow(group=row.group, url=row.url, status=status, detail=detail))
    return rows


def list_client_generated_files(workspace_root: Path) -> list[tuple[str, Path]]:
    """List files in ``generated_dir`` and ``dist_dir``."""
    manifest = workspace_root / "marionette-client.yaml"
    if not manifest.is_file():
        return []
    try:
        cfg = load_client_config(manifest)
    except Exception:  # noqa: BLE001
        return []
    items: list[tuple[str, Path]] = []
    for label, rel_dir in (("generated", cfg.generated_dir), ("dist", cfg.dist_dir)):
        target = workspace_root / rel_dir
        if target.is_dir():
            for file_path in sorted(p for p in target.rglob("*") if p.is_file()):
                items.append((label, file_path))
    return items


def list_client_skills(workspace_root: Path) -> list[SkillItem]:
    """List resolved skills relevant to client development with agent status."""
    return list_skill_items(workspace_root)
