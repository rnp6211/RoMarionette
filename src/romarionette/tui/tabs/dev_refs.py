"""Dev & Refs tab view-model delegating to skill and reference resolution."""

from __future__ import annotations

from pathlib import Path

from romarionette.core.refs import INDEX_FILENAME
from romarionette.core.skills import resolve_skills
from romarionette.tui.tabs._shared import load_optional_config

TAB_ID = "dev_refs"
TAB_TITLE = "Dev & Refs"
DEFAULT_CLI_COMMAND = "romarionette refs sync"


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
