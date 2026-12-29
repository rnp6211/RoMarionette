"""Bundled and user skill discovery plus cross-agent sync for Marionette."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from ruamel.yaml import YAML, YAMLError

CORE_SKILLS_DIR: Path = Path(__file__).resolve().parents[2] / "assets" / "skills_core"
MANAGED_PREFIX = "marionette-"
AGENTS_SKILLS_REL: Path = Path(".agents") / "skills"
CLAUDE_SKILLS_REL: Path = Path(".claude") / "skills"
MANIFEST_REL: Path = Path(".marionette") / "skills_manifest.json"
_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _is_safe_slug(slug: str) -> bool:
    return ".." not in slug and _SAFE_SLUG_RE.match(slug) is not None


@dataclass(frozen=True, slots=True)
class SkillInfo:
    """Metadata for a bundled or workspace-owned skill folder."""

    slug: str
    description: str
    path: Path
    source: Literal["core", "user"]


@dataclass(frozen=True, slots=True)
class SkillSyncReport:
    """Outcome of one :func:`sync_agent_skills` run."""

    written: list[Path] = field(default_factory=list)
    pruned: list[Path] = field(default_factory=list)
    mirrored: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    conflicts: list[Path] = field(default_factory=list)


def parse_skill_frontmatter(skill_md: Path) -> tuple[str, str]:
    """Parse ``name`` and ``description`` from a ``SKILL.md`` frontmatter block."""
    try:
        text = skill_md.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Unable to read skill file {skill_md}: {exc}") from exc
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"Missing YAML frontmatter in {skill_md}")
    try:
        closing = next(idx for idx, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    except StopIteration as exc:
        raise ValueError(f"Unterminated YAML frontmatter in {skill_md}") from exc

    frontmatter_text = "\n".join(lines[1:closing])
    try:
        data = YAML(typ="safe").load(frontmatter_text)
    except YAMLError as exc:
        raise ValueError(f"Malformed YAML frontmatter in {skill_md}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Frontmatter in {skill_md} must be a mapping")  # noqa: TRY004

    name = data.get("name")
    description = data.get("description")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Frontmatter in {skill_md} is missing a string 'name'")
    if not isinstance(description, str) or not description.strip():
        raise ValueError(f"Frontmatter in {skill_md} is missing a string 'description'")
    normalized_name = name.strip()
    if normalized_name != skill_md.parent.name:
        raise ValueError(
            f"Skill name {normalized_name!r} does not match folder {skill_md.parent.name!r}"
        )
    return normalized_name, " ".join(description.split())


def list_bundled_skills() -> list[SkillInfo]:
    """Return bundled ``marionette-*`` skills sorted by slug."""
    skills: list[SkillInfo] = []
    if not CORE_SKILLS_DIR.is_dir():
        return skills
    for child in sorted(CORE_SKILLS_DIR.iterdir(), key=lambda path: path.name):
        if not child.is_dir():
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            continue
        name, description = parse_skill_frontmatter(skill_md)
        skills.append(SkillInfo(slug=name, description=description, path=skill_md, source="core"))
    return skills


def _scan_user_skills(workspace_root: Path) -> tuple[list[SkillInfo], list[str]]:
    """Return valid workspace skills plus human-readable invalid-skill issues."""
    skills_dir = workspace_root / AGENTS_SKILLS_REL
    valid: list[SkillInfo] = []
    invalid: list[str] = []
    if not skills_dir.is_dir():
        return valid, invalid
    for child in sorted(skills_dir.iterdir(), key=lambda path: path.name):
        if child.name.startswith(MANAGED_PREFIX):
            continue
        if not child.is_dir():
            continue
        skill_md = child / "SKILL.md"
        if not skill_md.is_file():
            invalid.append(f"Invalid: {skill_md} (missing SKILL.md)")
            continue
        try:
            name, description = parse_skill_frontmatter(skill_md)
        except ValueError as exc:
            invalid.append(f"Invalid: {skill_md} ({exc})")
            continue
        valid.append(SkillInfo(slug=name, description=description, path=skill_md, source="user"))
    return valid, invalid


def list_user_skills(workspace_root: Path) -> list[SkillInfo]:
    """Return valid user skills under ``.agents/skills/`` (excluding ``marionette-*``)."""
    valid, _invalid = _scan_user_skills(workspace_root)
    return valid


def resolve_skills(workspace_root: Path) -> dict[str, SkillInfo]:
    """Map every resolved skill slug to its :class:`SkillInfo`, sorted by slug."""
    resolved: dict[str, SkillInfo] = {skill.slug: skill for skill in list_bundled_skills()}
    for skill in list_user_skills(workspace_root):
        resolved[skill.slug] = skill
    return dict(sorted(resolved.items()))


def _read_manifest(workspace_root: Path) -> list[str]:
    manifest_path = workspace_root / MANIFEST_REL
    if not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        entries = data.get("claude_skills", [])
    elif isinstance(data, list):
        entries = data
    else:
        entries = []
    if not isinstance(entries, list):
        return []
    return sorted({entry for entry in entries if isinstance(entry, str) and _is_safe_slug(entry)})


def manifest_claude_slugs(workspace_root: Path) -> list[str]:
    """Return safe mirror slugs recorded in ``.marionette/skills_manifest.json``."""
    return _read_manifest(workspace_root)


def _write_if_changed(path: Path, content: bytes) -> bool:
    if path.is_file() and path.read_bytes() == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return True


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def sync_agent_skills(workspace_root: Path) -> SkillSyncReport:
    """Write bundled skills to ``.agents/skills`` and mirror all skills to ``.claude/skills``."""
    report = SkillSyncReport()

    legacy_dir = workspace_root / ".marionette" / "skills"
    if legacy_dir.exists():
        _remove_path(legacy_dir)
        report.pruned.append(legacy_dir)

    bundled = {skill.slug: skill for skill in list_bundled_skills()}
    agents_dir = workspace_root / AGENTS_SKILLS_REL

    # Managed .agents/skills folders belong to Marionette: overwrite and prune stale ones.
    if agents_dir.is_dir():
        for child in sorted(agents_dir.iterdir(), key=lambda path: path.name):
            if not child.name.startswith(MANAGED_PREFIX):
                continue
            if child.name not in bundled:
                _remove_path(child)
                report.pruned.append(child)
            elif not child.is_dir():
                _remove_path(child)

    for slug, skill in sorted(bundled.items()):
        dest = agents_dir / slug / "SKILL.md"
        if dest.parent.exists() and not dest.parent.is_dir():
            _remove_path(dest.parent)
        if _write_if_changed(dest, skill.path.read_bytes()):
            report.written.append(dest)

    user_skills, invalid_skills = _scan_user_skills(workspace_root)
    report.skipped.extend(invalid_skills)

    resolved: dict[str, SkillInfo] = {**bundled, **{skill.slug: skill for skill in user_skills}}
    old_manifest = _read_manifest(workspace_root)
    old_manifest_set = set(old_manifest)
    claude_dir = workspace_root / CLAUDE_SKILLS_REL
    new_manifest: list[str] = []

    for slug, info in sorted(resolved.items()):
        mirror_dir = claude_dir / slug
        mirror = mirror_dir / "SKILL.md"
        is_core = slug.startswith(MANAGED_PREFIX)
        if not is_core and mirror_dir.exists() and slug not in old_manifest_set:
            report.conflicts.append(mirror)
            continue
        if mirror_dir.exists() and not mirror_dir.is_dir():
            _remove_path(mirror_dir)
        if _write_if_changed(mirror, info.path.read_bytes()):
            report.mirrored.append(mirror)
        new_manifest.append(slug)

    new_manifest_set = set(new_manifest)
    for slug in old_manifest:
        if slug in new_manifest_set:
            continue
        target = claude_dir / slug
        if target.exists() or target.is_symlink():
            _remove_path(target)
            report.pruned.append(target)

    manifest_path = workspace_root / MANIFEST_REL
    payload = json.dumps({"version": 1, "claude_skills": sorted(new_manifest)}, indent=2) + "\n"
    _write_if_changed(manifest_path, payload.encode("utf-8"))

    from romarionette.core.workspace.workspace import patch_gitignore

    patch_gitignore(workspace_root)
    return report


def check_agent_skills_freshness(workspace_root: Path) -> tuple[bool, list[str]]:
    """Compare disk against what a sync would write, returning ``(ok, issues)``."""
    issues: list[str] = []

    legacy_dir = workspace_root / ".marionette" / "skills"
    if legacy_dir.exists():
        issues.append(f"Stale: {legacy_dir} (legacy skills folder)")

    bundled = {skill.slug: skill for skill in list_bundled_skills()}
    agents_dir = workspace_root / AGENTS_SKILLS_REL
    for slug, skill in sorted(bundled.items()):
        dest = agents_dir / slug / "SKILL.md"
        if not dest.is_file():
            issues.append(f"Missing: {dest}")
        elif dest.read_bytes() != skill.path.read_bytes():
            issues.append(f"Stale: {dest}")
    if agents_dir.is_dir():
        for child in sorted(agents_dir.iterdir(), key=lambda path: path.name):
            if child.name.startswith(MANAGED_PREFIX) and (
                child.name not in bundled or not child.is_dir()
            ):
                issues.append(f"Stale: {child} (not bundled)")

    user_skills, invalid_skills = _scan_user_skills(workspace_root)
    issues.extend(invalid_skills)
    resolved: dict[str, SkillInfo] = {**bundled, **{skill.slug: skill for skill in user_skills}}
    manifest = set(_read_manifest(workspace_root))
    claude_dir = workspace_root / CLAUDE_SKILLS_REL

    for slug, info in sorted(resolved.items()):
        mirror_dir = claude_dir / slug
        mirror = mirror_dir / "SKILL.md"
        is_core = slug.startswith(MANAGED_PREFIX)
        if not is_core and mirror_dir.exists() and slug not in manifest:
            issues.append(f"Conflict: {mirror}")
            continue
        if not mirror.is_file():
            issues.append(f"Missing: {mirror}")
        elif mirror.read_bytes() != info.path.read_bytes():
            issues.append(f"Stale: {mirror}")

    for slug in sorted(manifest):
        if slug not in resolved:
            target = claude_dir / slug
            if target.exists() or target.is_symlink():
                issues.append(f"Stale: {target} (prunable manifest entry)")

    from romarionette.core.workspace.workspace import expected_gitignore_text

    gitignore_path = workspace_root / ".gitignore"
    if not gitignore_path.is_file():
        issues.append(f"Missing: {gitignore_path}")
    elif gitignore_path.read_text(encoding="utf-8") != expected_gitignore_text(workspace_root):
        issues.append(f"Stale: {gitignore_path}")

    return (not issues, issues)


def format_skill_sync_report(report: SkillSyncReport) -> str:
    """Render a :class:`SkillSyncReport` into CLI/TUI-friendly lines."""
    lines: list[str] = []
    lines.extend(f"Wrote: {path}" for path in report.written)
    lines.extend(f"Mirrored: {path}" for path in report.mirrored)
    lines.extend(f"Pruned: {path}" for path in report.pruned)
    lines.extend(f"Skipped: {entry}" for entry in report.skipped)
    lines.extend(f"Conflict: {path}" for path in report.conflicts)
    lines.append(
        f"Skills synced: {len(report.written)} written, {len(report.mirrored)} mirrored, "
        f"{len(report.pruned)} pruned, {len(report.skipped)} skipped, "
        f"{len(report.conflicts)} conflict(s)."
    )
    return "\n".join(lines)


__all__ = [
    "AGENTS_SKILLS_REL",
    "CLAUDE_SKILLS_REL",
    "CORE_SKILLS_DIR",
    "MANAGED_PREFIX",
    "MANIFEST_REL",
    "SkillInfo",
    "SkillSyncReport",
    "check_agent_skills_freshness",
    "format_skill_sync_report",
    "list_bundled_skills",
    "list_user_skills",
    "manifest_claude_slugs",
    "parse_skill_frontmatter",
    "resolve_skills",
    "sync_agent_skills",
]
