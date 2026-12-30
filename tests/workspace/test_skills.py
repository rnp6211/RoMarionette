"""Tests for bundled Marionette skills and cross-agent skill sync."""

import json
from pathlib import Path

import pytest

from romarionette.core.workspace.skills import (
    CORE_SKILLS_DIR,
    MANAGED_PREFIX,
    check_agent_skills_freshness,
    list_bundled_skills,
    list_user_skills,
    parse_skill_frontmatter,
    resolve_skills,
    sync_agent_skills,
)

EXPECTED_CORE_SKILLS = [
    "marionette-artifact-debugging",
    "marionette-audit-diff",
    "marionette-client-web",
    "marionette-control",
    "marionette-dev",
    "marionette-guide",
    "marionette-hardware",
    "marionette-missions",
    "marionette-models-inspo",
    "marionette-movement",
    "marionette-navigation",
    "marionette-refs-lookup",
    "marionette-testing",
    "marionette-testing-chaos",
    "marionette-update-tests",
    "marionette-vision",
]
REQUIRED_HEADINGS = [
    "## Trigger Scope",
    "## Hard Constraints (Do / Don't)",
    "## Reference Boilerplate",
    "## Required Verification Command",
]


def _line_limit(slug: str) -> int:
    if slug in {"marionette-guide", "marionette-testing-chaos", "marionette-testing"}:
        return 420
    return 250


def _write_user_skill(workspace: Path, slug: str, description: str = "Custom skill") -> Path:
    skill_dir = workspace / ".agents" / "skills" / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(
        f"---\nname: {slug}\ndescription: {description}\n---\n\n# {slug}\n\n## Trigger Scope\n",
        encoding="utf-8",
    )
    return skill_md


def test_bundled_skills_are_slug_folders_with_valid_frontmatter_and_sections() -> None:
    skills = list_bundled_skills()

    assert CORE_SKILLS_DIR.is_dir()
    assert [skill.slug for skill in skills] == EXPECTED_CORE_SKILLS
    for skill in skills:
        assert skill.source == "core"
        assert skill.slug.startswith(MANAGED_PREFIX)
        assert skill.description
        assert "\n" not in skill.description
        assert skill.path == CORE_SKILLS_DIR / skill.slug / "SKILL.md"
        assert skill.path.is_file()

        text = skill.path.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert lines[0] == "---"
        assert "---" in lines[1:]
        name, description = parse_skill_frontmatter(skill.path)
        assert name == skill.slug
        assert description == skill.description
        assert len(lines) <= _line_limit(skill.slug), (
            f"{skill.slug} exceeds {_line_limit(skill.slug)} lines ({len(lines)})"
        )
        for heading in REQUIRED_HEADINGS:
            assert heading in lines, f"{skill.slug} missing heading {heading!r}"

    # Legacy flat markdown assets are gone.
    assert not list(CORE_SKILLS_DIR.glob("*.md"))


def test_parse_skill_frontmatter_rejects_invalid_files(tmp_path: Path) -> None:
    def _skill_dir(name: str) -> Path:
        directory = tmp_path / name
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    missing = _skill_dir("missing") / "SKILL.md"
    missing.write_text("# No frontmatter\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_skill_frontmatter(missing)

    mismatch = _skill_dir("mismatch") / "SKILL.md"
    mismatch.write_text("---\nname: other-name\ndescription: hi\n---\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_skill_frontmatter(mismatch)

    no_description = _skill_dir("no-desc") / "SKILL.md"
    no_description.write_text("---\nname: no-desc\n---\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_skill_frontmatter(no_description)

    malformed = _skill_dir("malformed") / "SKILL.md"
    malformed.write_text("---\nname: [unclosed\n---\n", encoding="utf-8")
    with pytest.raises(ValueError):
        parse_skill_frontmatter(malformed)


def test_sync_writes_every_bundled_skill_to_agents_and_claude_mirror(tmp_path: Path) -> None:
    report = sync_agent_skills(tmp_path)

    bundled = {skill.slug: skill for skill in list_bundled_skills()}
    agents_dir = tmp_path / ".agents" / "skills"
    claude_dir = tmp_path / ".claude" / "skills"
    assert sorted(p.name for p in agents_dir.iterdir()) == EXPECTED_CORE_SKILLS
    assert sorted(p.name for p in claude_dir.iterdir()) == EXPECTED_CORE_SKILLS
    for slug, skill in bundled.items():
        agents_bytes = (agents_dir / slug / "SKILL.md").read_bytes()
        claude_bytes = (claude_dir / slug / "SKILL.md").read_bytes()
        assert agents_bytes == skill.path.read_bytes()
        assert claude_bytes == skill.path.read_bytes()

    assert len(report.written) == len(EXPECTED_CORE_SKILLS)
    assert len(report.mirrored) == len(EXPECTED_CORE_SKILLS)
    assert not (tmp_path / ".agents" / "skills.json").exists()
    assert not (tmp_path / ".marionette" / "skills").exists()

    manifest = json.loads(
        (tmp_path / ".marionette" / "skills_manifest.json").read_text(encoding="utf-8")
    )
    assert sorted(manifest["claude_skills"]) == EXPECTED_CORE_SKILLS

    assert check_agent_skills_freshness(tmp_path) == (True, [])


def test_sync_overwrites_hand_edited_managed_skill_in_both_locations(tmp_path: Path) -> None:
    sync_agent_skills(tmp_path)
    agents_md = tmp_path / ".agents" / "skills" / "marionette-testing" / "SKILL.md"
    claude_md = tmp_path / ".claude" / "skills" / "marionette-testing" / "SKILL.md"
    agents_md.write_text("tampered agents\n", encoding="utf-8")
    claude_md.write_text("tampered claude\n", encoding="utf-8")

    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is False
    assert any("marionette-testing" in issue for issue in issues)

    report = sync_agent_skills(tmp_path)
    original = (CORE_SKILLS_DIR / "marionette-testing" / "SKILL.md").read_bytes()
    assert agents_md.read_bytes() == original
    assert claude_md.read_bytes() == original
    assert agents_md in report.written
    assert check_agent_skills_freshness(tmp_path) == (True, [])


def test_sync_prunes_removed_bundled_skill_folder(tmp_path: Path) -> None:
    sync_agent_skills(tmp_path)
    obsolete_dir = tmp_path / ".agents" / "skills" / "marionette-obsolete"
    obsolete_dir.mkdir(parents=True)
    (obsolete_dir / "SKILL.md").write_text("old\n", encoding="utf-8")

    report = sync_agent_skills(tmp_path)

    assert not obsolete_dir.exists()
    assert obsolete_dir in report.pruned
    assert check_agent_skills_freshness(tmp_path) == (True, [])


def test_sync_is_idempotent_and_preserves_mtimes(tmp_path: Path) -> None:
    sync_agent_skills(tmp_path)
    tracked = [
        *(tmp_path / ".agents" / "skills").glob("*/SKILL.md"),
        *(tmp_path / ".claude" / "skills").glob("*/SKILL.md"),
        tmp_path / ".marionette" / "skills_manifest.json",
    ]
    mtimes = {path: path.stat().st_mtime_ns for path in tracked}

    report = sync_agent_skills(tmp_path)

    assert report.written == []
    assert report.mirrored == []
    assert report.pruned == []
    assert {path: path.stat().st_mtime_ns for path in tracked} == mtimes


def test_user_skill_is_mirrored_and_never_deleted(tmp_path: Path) -> None:
    user_skill = _write_user_skill(tmp_path, "my-skill", "Use when testing my robot")
    sync_agent_skills(tmp_path)

    claude_copy = tmp_path / ".claude" / "skills" / "my-skill" / "SKILL.md"
    assert claude_copy.is_file()
    assert claude_copy.read_bytes() == user_skill.read_bytes()

    users = list_user_skills(tmp_path)
    assert [skill.slug for skill in users] == ["my-skill"]
    assert users[0].source == "user"
    assert users[0].description == "Use when testing my robot"

    resolved = resolve_skills(tmp_path)
    assert set(resolved) == {*EXPECTED_CORE_SKILLS, "my-skill"}
    assert resolved["my-skill"].path == user_skill
    assert resolved["marionette-testing"].source == "core"

    sync_agent_skills(tmp_path)
    assert user_skill.is_file()

    # Removing the user skill prunes only its manifest-recorded mirror.
    user_skill.parent.joinpath("SKILL.md").unlink()
    user_skill.parent.rmdir()
    report = sync_agent_skills(tmp_path)
    assert not claude_copy.parent.exists()
    assert claude_copy.parent in report.pruned


def test_handwritten_claude_only_skill_is_never_pruned(tmp_path: Path) -> None:
    claude_only = tmp_path / ".claude" / "skills" / "claude-only" / "SKILL.md"
    claude_only.parent.mkdir(parents=True)
    claude_only.write_text("# handwritten\n", encoding="utf-8")

    sync_agent_skills(tmp_path)
    assert claude_only.is_file()
    assert check_agent_skills_freshness(tmp_path) == (True, [])

    sync_agent_skills(tmp_path)
    assert claude_only.read_text(encoding="utf-8") == "# handwritten\n"


def test_same_name_claude_conflict_is_reported_and_not_overwritten(tmp_path: Path) -> None:
    user_skill = _write_user_skill(tmp_path, "my-skill")
    conflicting = tmp_path / ".claude" / "skills" / "my-skill" / "SKILL.md"
    conflicting.parent.mkdir(parents=True)
    conflicting.write_text("# My hand-written Claude skill\n", encoding="utf-8")

    report = sync_agent_skills(tmp_path)

    assert conflicting.read_text(encoding="utf-8") == "# My hand-written Claude skill\n"
    assert conflicting in report.conflicts
    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is False
    assert any("Conflict" in issue and "my-skill" in issue for issue in issues)

    conflicting.parent.joinpath("SKILL.md").unlink()
    conflicting.parent.rmdir()
    report = sync_agent_skills(tmp_path)
    assert report.conflicts == []
    assert conflicting.read_bytes() == user_skill.read_bytes()
    assert check_agent_skills_freshness(tmp_path) == (True, [])


def test_invalid_user_skill_is_skipped_and_reported(tmp_path: Path) -> None:
    broken_dir = tmp_path / ".agents" / "skills" / "broken"
    broken_dir.mkdir(parents=True)
    broken = broken_dir / "SKILL.md"
    broken.write_text("# Missing frontmatter\n", encoding="utf-8")

    mismatch_dir = tmp_path / ".agents" / "skills" / "mismatch"
    mismatch_dir.mkdir(parents=True)
    mismatch = mismatch_dir / "SKILL.md"
    mismatch.write_text("---\nname: wrong\ndescription: hi\n---\n", encoding="utf-8")

    report = sync_agent_skills(tmp_path)

    assert any("broken" in entry for entry in report.skipped)
    assert any("mismatch" in entry for entry in report.skipped)
    assert not (tmp_path / ".claude" / "skills" / "broken").exists()
    assert not (tmp_path / ".claude" / "skills" / "mismatch").exists()
    assert broken.is_file()
    assert mismatch.is_file()
    assert list_user_skills(tmp_path) == []
    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is False
    assert any("Invalid" in issue and "broken" in issue for issue in issues)
    assert any("Invalid" in issue and "mismatch" in issue for issue in issues)


def test_sync_removes_leftover_marionette_skills_folder(tmp_path: Path) -> None:
    leftover = tmp_path / ".marionette" / "skills" / "core"
    leftover.mkdir(parents=True)
    (leftover / "testing.md").write_text("# old\n", encoding="utf-8")

    report = sync_agent_skills(tmp_path)

    assert not (tmp_path / ".marionette" / "skills").exists()
    assert tmp_path / ".marionette" / "skills" in report.pruned
    assert check_agent_skills_freshness(tmp_path) == (True, [])


def test_freshness_reports_missing_skill_files(tmp_path: Path) -> None:
    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is False
    assert any(issue.startswith("Missing:") for issue in issues)


def test_sync_updates_gitignore_for_managed_user_mirrors_only(tmp_path: Path) -> None:
    sync_agent_skills(tmp_path)
    gi_text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    for entry in (
        ".marionette/skills_manifest.json",
        ".agents/skills/marionette-*/",
        ".claude/skills/marionette-*/",
    ):
        assert entry in gi_text
    assert ".claude/skills/my-skill/" not in gi_text

    _write_user_skill(tmp_path, "my-skill")
    sync_agent_skills(tmp_path)
    gi_text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".claude/skills/my-skill/" in gi_text
    assert check_agent_skills_freshness(tmp_path) == (True, [])

    # A hand-edited .gitignore managed block is detected and repaired by sync.
    tampered = gi_text.replace(".claude/skills/my-skill/\n", "")
    (tmp_path / ".gitignore").write_text(tampered, encoding="utf-8")
    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is False
    assert any(".gitignore" in issue for issue in issues)
    sync_agent_skills(tmp_path)
    assert ".claude/skills/my-skill/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert check_agent_skills_freshness(tmp_path) == (True, [])

    # Removing the user skill removes its exact mirror line.
    user_dir = tmp_path / ".agents" / "skills" / "my-skill"
    (user_dir / "SKILL.md").unlink()
    user_dir.rmdir()
    sync_agent_skills(tmp_path)
    assert ".claude/skills/my-skill/" not in (tmp_path / ".gitignore").read_text(encoding="utf-8")


def test_conflicting_claude_skill_is_not_gitignored(tmp_path: Path) -> None:
    _write_user_skill(tmp_path, "foo")
    conflicting = tmp_path / ".claude" / "skills" / "foo" / "SKILL.md"
    conflicting.parent.mkdir(parents=True)
    conflicting.write_text("# hand-written\n", encoding="utf-8")

    report = sync_agent_skills(tmp_path)

    assert conflicting in report.conflicts
    gi_text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".claude/skills/foo/" not in gi_text


def test_sync_ignores_unsafe_manifest_entries(tmp_path: Path) -> None:
    victim = tmp_path / "victim" / "SKILL.md"
    victim.parent.mkdir(parents=True)
    victim.write_text("keep me\n", encoding="utf-8")
    manifest_path = tmp_path / ".marionette" / "skills_manifest.json"
    manifest_path.parent.mkdir(parents=True)
    manifest_path.write_text(
        json.dumps({"version": 1, "claude_skills": ["../../victim", "../outside", "ok-slug"]}),
        encoding="utf-8",
    )

    sync_agent_skills(tmp_path)

    assert victim.read_text(encoding="utf-8") == "keep me\n"
    fresh, issues = check_agent_skills_freshness(tmp_path)
    assert fresh is True, issues
    saved = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert "../../victim" not in saved["claude_skills"]
    assert "../outside" not in saved["claude_skills"]


def test_bundled_skills_code_imports_and_conventions_resolve() -> None:
    import ast
    import importlib
    import re

    fence_re = re.compile(r"```python\n(.*?)```", re.DOTALL)
    broken: list[str] = []

    for skill in list_bundled_skills():
        text = skill.path.read_text(encoding="utf-8")
        for forbidden in ("@pytest.mark.covers", "# >>> MARIONETTE MANAGED BLOCK >>>"):
            if forbidden in text:
                broken.append(f"{skill.slug}: contains forbidden legacy token {forbidden!r}")
        if re.search(r"\brmar\b", text):
            broken.append(f"{skill.slug}: references removed 'rmar' alias")

        for block in fence_re.findall(text):
            try:
                tree = ast.parse(block)
            except SyntaxError as exc:
                broken.append(f"{skill.slug}: syntax error in python block: {exc}")
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if not node.module.startswith("romarionette"):
                        continue
                    try:
                        mod = importlib.import_module(node.module)
                    except ImportError as exc:
                        broken.append(f"{skill.slug}: cannot import {node.module}: {exc}")
                        continue
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        if not hasattr(mod, alias.name):
                            broken.append(
                                f"{skill.slug}: {node.module} has no attribute {alias.name!r}"
                            )
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if not alias.name.startswith("romarionette"):
                            continue
                        try:
                            importlib.import_module(alias.name)
                        except ImportError as exc:
                            broken.append(f"{skill.slug}: cannot import {alias.name}: {exc}")

    assert not broken, "Broken bundled skill references:\n" + "\n".join(broken)
