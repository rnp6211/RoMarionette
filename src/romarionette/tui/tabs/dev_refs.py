"""Dev & Refs tab view-model delegating to skill, refs, and audit resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from romarionette.core.audit import audit_workspace
from romarionette.core.refs import INDEX_FILENAME, sync_refs
from romarionette.core.skills import resolve_skills
from romarionette.tui.tabs._shared import load_optional_config
from romarionette.tui.tabs.control import ActionResult

TAB_ID = "dev_refs"
TAB_TITLE = "Dev & Refs"
DEFAULT_CLI_COMMAND = "romarionette refs sync"


@dataclass(frozen=True, slots=True)
class SkillItem:
    """Resolved core or local skill entry."""

    name: str
    source: str
    path: Path


@dataclass(frozen=True, slots=True)
class AuditRow:
    """Table row describing a single static audit violation."""

    location: str
    rule: str
    message: str


@dataclass(frozen=True, slots=True)
class DevRefsSnapshot:
    """Structured snapshot for the Dev & Refs tab."""

    target_profile: str
    refs_index_text: str
    skills: list[SkillItem]
    violations: list[AuditRow]
    error: str | None = None


def read_skill_preview(skill_path: Path, max_lines: int = 80) -> str:
    """Read the leading lines of a skill Markdown file for preview."""
    if not skill_path.is_file():
        return f"Skill file not found: {skill_path}"
    try:
        lines = skill_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return f"Error reading {skill_path}: {exc}"
    return "\n".join(lines[:max_lines])


def run_refs_sync_action(workspace_root: Path) -> ActionResult:
    """Sync reference materials via ``core/refs.py``."""
    cli_cmd = "romarionette refs sync"
    config, error = load_optional_config(workspace_root)
    if config is None:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Refs Sync",
            output=f"Error: {error or 'Missing marionette.yaml'}",
        )
    try:
        refs_dir = sync_refs(workspace_root, config.target.profile)
    except Exception as exc:  # noqa: BLE001
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Refs Sync",
            output=f"Error: {exc}",
        )
    return ActionResult(
        ok=True,
        cli_command=cli_cmd,
        title="Refs Sync",
        output=f"Synced refs to {refs_dir}",
    )


def load_dev_refs_snapshot(
    workspace_root: Path,
    *,
    include_audit: bool = True,
) -> DevRefsSnapshot:
    """Load target profile, refs ``INDEX.md``, skills list, and audit violations."""
    config, error = load_optional_config(workspace_root)
    profile = config.target.profile if config is not None else "unconfigured"

    refs_index = workspace_root / ".marionette" / "refs" / INDEX_FILENAME
    if refs_index.is_file():
        try:
            index_text = refs_index.read_text(encoding="utf-8")
        except OSError as exc:
            index_text = f"Error reading {INDEX_FILENAME}: {exc}"
    else:
        index_text = "No INDEX.md present. Run 'romarionette refs sync' to hydrate references."

    local_dir = workspace_root / ".marionette" / "skills" / "local"
    skills: list[SkillItem] = []
    for name, skill_path in sorted(resolve_skills(workspace_root).items()):
        try:
            is_local = local_dir.resolve() in skill_path.resolve().parents
        except OSError:
            is_local = False
        skills.append(SkillItem(name=name, source="local" if is_local else "core", path=skill_path))

    violations: list[AuditRow] = []
    if include_audit and config is not None:
        try:
            for v in audit_workspace(workspace_root, config):
                violations.append(
                    AuditRow(location=f"{v.file}:{v.line}", rule=v.rule, message=v.message)
                )
        except Exception:  # noqa: BLE001, S110
            pass

    return DevRefsSnapshot(
        target_profile=profile,
        refs_index_text=index_text,
        skills=skills,
        violations=violations,
        error=error,
    )


def build_summary(workspace_root: Path) -> str:
    """Render resolved skills and reference index status for ``workspace_root``."""
    config, error = load_optional_config(workspace_root)
    skills = resolve_skills(workspace_root)
    refs_index = workspace_root / ".marionette" / "refs" / INDEX_FILENAME

    lines = [f"Workspace: {workspace_root}"]
    if config is not None:
        lines.append(f"Target profile: {config.target.profile}")
    elif error is not None:
        lines.append(f"Target profile: unavailable ({error})")
    else:
        lines.append("Target profile: unconfigured (no marionette.yaml)")

    lines.append(f"Refs index present: {'yes' if refs_index.is_file() else 'no'}")
    lines.append(f"Resolved skills ({len(skills)}):")
    for name, skill_path in skills.items():
        lines.append(f"  - {name}: {skill_path}")
    return "\n".join(lines)
