"""Dev & Refs tab view-model delegating to skill, refs, and audit resolution."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from romarionette.core.audit import audit_workspace
from romarionette.core.refs import INDEX_FILENAME, sync_refs
from romarionette.core.skills import (
    format_skill_sync_report,
    resolve_skills,
    sync_agent_skills,
)
from romarionette.tui.tabs._shared import load_optional_config
from romarionette.tui.tabs.control import ActionResult

TAB_ID = "dev_refs"
TAB_TITLE = "Dev & Refs"
DEFAULT_CLI_COMMAND = "romarionette refs sync"


@dataclass(frozen=True, slots=True)
class SkillItem:
    """Resolved core or user skill entry with agent mirror status."""

    slug: str
    source: str
    path: Path
    description: str
    agents_present: bool
    claude_present: bool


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


def list_skill_items(workspace_root: Path) -> list[SkillItem]:
    """Build skill rows with ``.agents`` and ``.claude`` presence checks."""
    items: list[SkillItem] = []
    for slug, skill in resolve_skills(workspace_root).items():
        agents_present = (workspace_root / ".agents" / "skills" / slug / "SKILL.md").is_file()
        claude_present = (workspace_root / ".claude" / "skills" / slug / "SKILL.md").is_file()
        items.append(
            SkillItem(
                slug=slug,
                source=skill.source,
                path=skill.path,
                description=skill.description,
                agents_present=agents_present,
                claude_present=claude_present,
            )
        )
    return items


def run_skills_sync_action(workspace_root: Path) -> ActionResult:
    """Sync cross-agent skills through ``core/skills.py``."""
    cli_cmd = "romarionette skills sync"
    try:
        report = sync_agent_skills(workspace_root)
    except Exception as exc:  # noqa: BLE001
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Sync Skills",
            output=f"Error: {exc}",
        )
    return ActionResult(
        ok=not report.conflicts,
        cli_command=cli_cmd,
        title="Sync Skills",
        output=format_skill_sync_report(report),
    )


def run_refs_sync_action(workspace_root: Path) -> ActionResult:
    """Sync reference materials (ROS + ``refs.sources`` + self-refs) via ``core/refs.py``."""
    from romarionette.core.refs import resolve_workspace_refs_context

    cli_cmd = "romarionette refs sync"
    try:
        profile, ref_sources = resolve_workspace_refs_context(workspace_root)
        refs_dir = sync_refs(workspace_root, profile, ref_sources=ref_sources)
        index_path = refs_dir / INDEX_FILENAME
        index_text = index_path.read_text(encoding="utf-8") if index_path.is_file() else ""
        notes: list[str] = [f"Synced refs to {refs_dir}"]
        if ref_sources:
            notes.append(f"Declared deps: {', '.join(s.name for s in ref_sources)}")
        if "FAILED (" in index_text:
            notes.append("Warning: one or more refs.sources failed — see INDEX.md")
        elif "NOT SYNCED" in index_text and not ref_sources:
            notes.append("Warning: ROS 2/Gazebo refs NOT SYNCED on this host (no /opt/ros).")
        return ActionResult(
            ok=True,
            cli_command=cli_cmd,
            title="Refs Sync",
            output="\n".join(notes),
        )
    except Exception as exc:  # noqa: BLE001
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Refs Sync",
            output=f"Error: {exc}",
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

    skills = list_skill_items(workspace_root)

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


def build_editor_jump_command(location: str, *, editor: str | None = None) -> list[str]:
    """Build an editor argv list to jump directly to a ``file:line`` audit violation."""
    import os

    chosen = (editor or os.environ.get("EDITOR") or "code").strip()
    if ":" in location:
        file_part, line_part = location.rsplit(":", 1)
        if line_part.isdigit():
            if chosen in {"code", "code-insiders", "codium"}:
                return [chosen, "--goto", f"{file_part}:{line_part}"]
            return [chosen, f"+{line_part}", file_part]
    return [chosen, location]


def open_audit_location(
    workspace_root: Path,
    location: str,
    *,
    editor: str | None = None,
    launcher: object | None = None,
) -> ActionResult:
    """Resolve an audit ``file:line`` location and invoke the configured editor command."""
    import shlex
    import subprocess

    target = location
    if ":" in location:
        file_part, line_part = location.rsplit(":", 1)
        candidate = Path(file_part)
        resolved = candidate if candidate.is_absolute() else (workspace_root / candidate)
        target = f"{resolved}:{line_part}" if line_part.isdigit() else str(resolved)
    else:
        candidate = Path(location)
        target = str(candidate if candidate.is_absolute() else (workspace_root / candidate))

    cmd = build_editor_jump_command(target, editor=editor)
    cli_cmd = " ".join(shlex.quote(part) for part in cmd)
    try:
        if callable(launcher):
            launcher(cmd)
        else:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        return ActionResult(
            ok=False,
            cli_command=cli_cmd,
            title="Open Violation",
            output=f"Could not launch editor ({cli_cmd}): {exc}",
        )
    return ActionResult(
        ok=True,
        cli_command=cli_cmd,
        title="Open Violation",
        output=f"Launched: {cli_cmd}",
    )


def build_summary(workspace_root: Path) -> str:
    """Render resolved skills and reference index status for ``workspace_root``."""
    config, error = load_optional_config(workspace_root)
    refs_index = workspace_root / ".marionette" / "refs" / INDEX_FILENAME

    lines = [f"Workspace: {workspace_root}"]
    if config is not None:
        lines.append(f"Target profile: {config.target.profile}")
    elif error is not None:
        lines.append(f"Target profile: unavailable ({error})")
    else:
        lines.append("Target profile: unconfigured (no marionette.yaml)")

    lines.append(f"Refs index present: {'yes' if refs_index.is_file() else 'no'}")
    skill_items = list_skill_items(workspace_root)
    lines.append(f"Resolved skills ({len(skill_items)}):")
    for skill in skill_items:
        lines.append(
            f"  - {skill.slug} [{skill.source}] "
            f".agents={'✓' if skill.agents_present else '✗'} "
            f".claude={'✓' if skill.claude_present else '✗'} — {skill.description}"
        )
    return "\n".join(lines)
