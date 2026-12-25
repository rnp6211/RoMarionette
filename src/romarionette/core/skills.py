"""Core and local skill discovery, hydration, and resolution for Marionette."""

import shutil
from pathlib import Path

CORE_SKILLS_DIR: Path = Path(__file__).resolve().parent.parent / "assets" / "skills_core"


def _list_markdown_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.iterdir() if path.is_file() and path.suffix == ".md"),
        key=lambda path: path.name,
    )


def list_core_skills() -> list[Path]:
    """Return sorted ``.md`` skill paths bundled in :data:`CORE_SKILLS_DIR`."""
    return _list_markdown_files(CORE_SKILLS_DIR)


def list_local_skills(workspace_root: Path) -> list[Path]:
    """Return sorted ``.md`` skill paths from ``.marionette/skills/local`` if present."""
    local_dir = workspace_root / ".marionette" / "skills" / "local"
    return _list_markdown_files(local_dir)


def hydrate_core_skills(workspace_root: Path) -> list[Path]:
    """Idempotently copy bundled core skills into ``.marionette/skills/core``."""
    dest_dir = workspace_root / ".marionette" / "skills" / "core"
    dest_dir.mkdir(parents=True, exist_ok=True)

    hydrated: list[Path] = []
    for src_path in list_core_skills():
        dest_path = dest_dir / src_path.name
        # Skip copying when destination bytes already match so repeated runs are no-ops.
        if not dest_path.exists() or dest_path.read_bytes() != src_path.read_bytes():
            shutil.copy2(src_path, dest_path)
        hydrated.append(dest_path)
    return hydrated


def resolve_skills(workspace_root: Path) -> dict[str, Path]:
    """Map skill filenames to resolved paths, with local skills overriding core skills."""
    resolved: dict[str, Path] = {path.name: path for path in list_core_skills()}
    for local_path in list_local_skills(workspace_root):
        resolved[local_path.name] = local_path
    return dict(sorted(resolved.items()))
