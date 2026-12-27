"""Tests for Marionette core skill assets, hydration, and local overrides."""

from pathlib import Path

from romarionette.core.skills import (
    CORE_SKILLS_DIR,
    hydrate_core_skills,
    list_core_skills,
    list_local_skills,
    resolve_skills,
)

EXPECTED_CORE_SKILLS = [
    "artifact_debugging.md",
    "client_web.md",
    "control.md",
    "marionette_dev.md",
    "marionette_guide.md",
    "missions.md",
    "models_inspo.md",
    "movement.md",
    "navigation.md",
    "refs_lookup.md",
    "testing.md",
    "vision.md",
]
REQUIRED_HEADINGS = [
    "## Trigger Scope",
    "## Hard Constraints (Do / Don't)",
    "## Reference Boilerplate",
    "## Required Verification Command",
]


def test_list_core_skills_includes_initial_skills_with_uniform_sections() -> None:
    core_skills = list_core_skills()
    names = [path.name for path in core_skills]

    assert CORE_SKILLS_DIR.is_dir()
    assert names == sorted(names)
    for expected in EXPECTED_CORE_SKILLS:
        assert expected in names

    for skill_path in core_skills:
        text = skill_path.read_text(encoding="utf-8")
        lines = text.splitlines()
        max_lines = (
            350
            if skill_path.name == "marionette_guide.md"
            else 250
            if skill_path.name in {"artifact_debugging.md", "client_web.md"}
            else 80
        )
        assert len(lines) <= max_lines, (
            f"{skill_path.name} exceeds {max_lines} lines ({len(lines)})"
        )
        for heading in REQUIRED_HEADINGS:
            assert heading in lines, f"{skill_path.name} missing heading {heading!r}"


def test_list_local_skills_missing_and_sorted(tmp_path: Path) -> None:
    assert list_local_skills(tmp_path) == []

    local_dir = tmp_path / ".marionette" / "skills" / "local"
    local_dir.mkdir(parents=True)
    (local_dir / "zeta.md").write_text("# zeta\n", encoding="utf-8")
    (local_dir / "alpha.md").write_text("# alpha\n", encoding="utf-8")
    (local_dir / "notes.txt").write_text("ignored\n", encoding="utf-8")
    (local_dir / "subdir.md").mkdir()

    local_skills = list_local_skills(tmp_path)
    assert [path.name for path in local_skills] == ["alpha.md", "zeta.md"]


def test_hydrate_core_skills_copies_idempotently(tmp_path: Path) -> None:
    first_paths = hydrate_core_skills(tmp_path)
    expected_dir = tmp_path / ".marionette" / "skills" / "core"

    assert [path.name for path in first_paths] == EXPECTED_CORE_SKILLS
    for dest_path, src_path in zip(first_paths, list_core_skills(), strict=True):
        assert dest_path == expected_dir / src_path.name
        assert dest_path.is_file()
        assert dest_path.read_text(encoding="utf-8") == src_path.read_text(encoding="utf-8")

    # Local skill files must remain untouched across hydration runs.
    local_dir = tmp_path / ".marionette" / "skills" / "local"
    local_dir.mkdir(parents=True)
    custom_vision = local_dir / "vision.md"
    custom_vision.write_text("# Custom Vision\n", encoding="utf-8")

    first_mtimes = {p.name: p.stat().st_mtime_ns for p in first_paths}
    second_paths = hydrate_core_skills(tmp_path)

    assert second_paths == first_paths
    assert {p.name: p.stat().st_mtime_ns for p in second_paths} == first_mtimes
    assert custom_vision.read_text(encoding="utf-8") == "# Custom Vision\n"


def test_resolve_skills_local_overrides_core(tmp_path: Path) -> None:
    local_dir = tmp_path / ".marionette" / "skills" / "local"
    local_dir.mkdir(parents=True)
    local_vision = local_dir / "vision.md"
    local_vision.write_text("# Local Vision Override\n", encoding="utf-8")
    local_extra = local_dir / "custom_nav.md"
    local_extra.write_text("# Custom Nav\n", encoding="utf-8")

    resolved = resolve_skills(tmp_path)

    assert resolved["vision.md"] == local_vision
    assert resolved["testing.md"] == CORE_SKILLS_DIR / "testing.md"
    assert resolved["marionette_dev.md"] == CORE_SKILLS_DIR / "marionette_dev.md"
    assert resolved["custom_nav.md"] == local_extra
