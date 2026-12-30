"""Tests for workspace discovery, managed-block patching, init, doctor, and ready."""

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.workspace.schema import load_client_config, load_workspace_config
from romarionette.core.workspace.skills import (
    CORE_SKILLS_DIR,
    list_bundled_skills,
    sync_agent_skills,
)
from romarionette.core.workspace.workspace import (
    AGENTS_END,
    AGENTS_START,
    GITIGNORE_END,
    GITIGNORE_START,
    DoctorCheck,
    detect_ros_packages,
    init_workspace,
    patch_agents_md,
    patch_claude_md,
    patch_gitignore,
    patch_managed_block,
    ready_workspace,
    run_doctor,
)


def test_patch_managed_block_empty_and_idempotent() -> None:
    first = patch_managed_block("", GITIGNORE_START, GITIGNORE_END, ".marionette/refs/\n")
    assert first == f"{GITIGNORE_START}\n.marionette/refs/\n{GITIGNORE_END}\n"

    second = patch_managed_block(first, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/\n")
    assert second == first


def test_patch_managed_block_preserves_outside_content_and_updates_in_place() -> None:
    existing = (
        "# User header\n"
        "build/\n"
        "\n"
        f"{GITIGNORE_START}\n"
        "old_entry/\n"
        f"{GITIGNORE_END}\n"
        "\n"
        "# User footer\n"
        "*.log\n"
    )

    updated = patch_managed_block(existing, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/")
    expected = (
        "# User header\n"
        "build/\n"
        "\n"
        f"{GITIGNORE_START}\n"
        ".marionette/refs/\n"
        f"{GITIGNORE_END}\n"
        "\n"
        "# User footer\n"
        "*.log\n"
    )
    assert updated == expected
    assert (
        patch_managed_block(updated, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/")
        == expected
    )


def test_patch_managed_block_appends_with_blank_line_when_missing_or_reversed() -> None:
    no_markers = "dist/\n*.pyc"
    appended = patch_managed_block(no_markers, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/")
    assert appended == f"dist/\n*.pyc\n\n{GITIGNORE_START}\n.marionette/refs/\n{GITIGNORE_END}\n"
    assert (
        patch_managed_block(appended, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/")
        == appended
    )

    reversed_markers = f"{GITIGNORE_END}\nuser_line\n{GITIGNORE_START}\n"
    repaired = patch_managed_block(
        reversed_markers, GITIGNORE_START, GITIGNORE_END, ".marionette/refs/"
    )
    assert repaired.startswith(reversed_markers)
    assert f"{GITIGNORE_START}\n.marionette/refs/\n{GITIGNORE_END}\n" in repaired


def test_patch_gitignore_and_agents_md_preserve_user_lines(tmp_path: Path) -> None:
    gitignore = tmp_path / ".gitignore"
    gitignore.write_text("# Custom ignores\nmy_secret.key\n", encoding="utf-8")

    agents_md = tmp_path / "AGENTS.md"
    agents_md.write_text("# Project Rules\n\nNever break prod.\n", encoding="utf-8")

    user_skill = tmp_path / ".agents" / "skills" / "my-skill" / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text(
        "---\nname: my-skill\ndescription: Use when building my robot | with pipes\n---\n\n"
        "# My Skill\n",
        encoding="utf-8",
    )
    sync_agent_skills(tmp_path)
    # Reset .gitignore so this test exercises patch_gitignore preserving user lines.
    gitignore.write_text("# Custom ignores\nmy_secret.key\n", encoding="utf-8")

    gi_path = patch_gitignore(tmp_path)
    ag_path = patch_agents_md(tmp_path, "jazzy-harmonic")

    assert gi_path == gitignore
    assert ag_path == agents_md

    gi_text = gitignore.read_text(encoding="utf-8")
    assert gi_text.startswith("# Custom ignores\nmy_secret.key\n\n")
    assert GITIGNORE_START in gi_text
    assert GITIGNORE_END in gi_text
    for entry in (
        ".marionette/",
        ".marionette/refs/",
        ".marionette/generated/",
        ".marionette/artifacts/",
        ".marionette/client_dist/",
        ".marionette/exports/",
        ".marionette/skills_manifest.json",
        ".agents/skills/marionette-*/",
        ".claude/skills/marionette-*/",
        ".claude/skills/my-skill/",
    ):
        assert entry in gi_text
    assert ".marionette/skills/core/" not in gi_text

    ag_text = agents_md.read_text(encoding="utf-8")
    assert ag_text.startswith("# Project Rules\n\nNever break prod.\n\n")
    assert AGENTS_START in ag_text
    assert AGENTS_END in ag_text
    assert "jazzy-harmonic" in ag_text
    assert ".marionette/refs/INDEX.md" in ag_text
    assert "### Testing & Integrity Rules" in ag_text
    assert "Stop and propose" in ag_text
    for skill in list_bundled_skills():
        assert f"| `{skill.slug}` | {skill.description} |" in ag_text
        assert f"`.agents/skills/{skill.slug}/SKILL.md`" in ag_text
    assert "| `my-skill` | Use when building my robot \\| with pipes |" in ag_text
    assert "`.agents/skills/my-skill/SKILL.md`" in ag_text

    # Re-patching is strictly idempotent.
    patch_gitignore(tmp_path)
    patch_agents_md(tmp_path, "jazzy-harmonic")
    assert gitignore.read_text(encoding="utf-8") == gi_text
    assert agents_md.read_text(encoding="utf-8") == ag_text


def test_patch_claude_md_creates_managed_import_and_preserves_content(tmp_path: Path) -> None:
    claude_md = tmp_path / "CLAUDE.md"
    claude_md.write_text("# Team Notes\n\nKeep this.\n", encoding="utf-8")

    result = patch_claude_md(tmp_path)
    assert result == claude_md
    text = claude_md.read_text(encoding="utf-8")
    assert text.startswith("# Team Notes\n\nKeep this.\n\n")
    assert AGENTS_START in text
    assert AGENTS_END in text
    assert "@AGENTS.md" in text

    patch_claude_md(tmp_path)
    assert claude_md.read_text(encoding="utf-8") == text


def test_detect_ros_packages(tmp_path: Path) -> None:
    assert detect_ros_packages(tmp_path) == []

    src = tmp_path / "src"
    (src / "rover_nav").mkdir(parents=True)
    (src / "rover_nav" / "package.xml").write_text("<package/>", encoding="utf-8")
    (src / "sensors" / "rover_lidar").mkdir(parents=True)
    (src / "sensors" / "rover_lidar" / "package.xml").write_text("<package/>", encoding="utf-8")
    (src / "not_a_pkg").mkdir(parents=True)

    assert detect_ros_packages(tmp_path) == ["rover_lidar", "rover_nav"]


def test_init_workspace_robot_creates_manifest_and_patches_files(tmp_path: Path) -> None:
    ws = tmp_path / "my_rover"
    ws.mkdir()
    (ws / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
    (ws / "AGENTS.md").write_text("# Team Guide\n", encoding="utf-8")

    manifest_path = init_workspace(ws, role="robot", target_profile="humble-fortress")

    assert manifest_path == ws / "marionette.yaml"
    assert manifest_path.is_file()

    cfg = load_workspace_config(manifest_path)
    assert cfg.version == 1
    assert cfg.project == "my_rover"
    assert cfg.target.profile == "humble-fortress"
    assert cfg.target.ubuntu == "22.04"
    assert cfg.target.ros_distro == "humble"
    assert cfg.target.gazebo == "fortress"

    gi_text = (ws / ".gitignore").read_text(encoding="utf-8")
    assert gi_text.startswith("*.tmp\n")
    assert ".marionette/refs/" in gi_text

    ag_text = (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert ag_text.startswith("# Team Guide\n")
    assert "humble-fortress" in ag_text

    # Re-running init_workspace does not overwrite an existing marionette.yaml.
    original_manifest = manifest_path.read_text(encoding="utf-8")
    custom_manifest = original_manifest + "\n# user comment\n"
    manifest_path.write_text(custom_manifest, encoding="utf-8")
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    assert manifest_path.read_text(encoding="utf-8") == custom_manifest


def test_init_workspace_client_creates_client_manifest(tmp_path: Path) -> None:
    ws = tmp_path / "rover_ui"
    ws.mkdir()

    manifest_path = init_workspace(ws, role="client", target_profile="lyrical-jetty")

    assert manifest_path == ws / "marionette-client.yaml"
    assert manifest_path.is_file()

    client_cfg = load_client_config(manifest_path)
    assert client_cfg.version == 1
    assert client_cfg.role == "client"
    assert client_cfg.contract_source == "../marionette.yaml"
    assert client_cfg.generated_dir == "src/generated"
    assert client_cfg.dist_dir == "dist"

    assert "lyrical-jetty" in (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert ".marionette/client_dist/" in (ws / ".gitignore").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("role", "target_profile"),
    [
        ("invalid_role", "humble-fortress"),
        ("", "humble-fortress"),
        ("robot", "galactic-ignition"),
        ("client", "unknown"),
    ],
)
def test_init_workspace_rejects_invalid_role_or_target(
    tmp_path: Path, role: str, target_profile: str
) -> None:
    with pytest.raises(ValueError):
        init_workspace(tmp_path, role=role, target_profile=target_profile)


def test_ready_workspace_hydrates_refs_skills_and_generated(tmp_path: Path) -> None:
    ws = tmp_path / "rover_ws"
    init_workspace(ws, role="robot", target_profile="jazzy-harmonic")

    checks = ready_workspace(ws)

    index_path = ws / ".marionette" / "refs" / "INDEX.md"
    assert index_path.is_file()
    assert "jazzy-harmonic" in index_path.read_text(encoding="utf-8")

    expected_skill_names = [skill.slug for skill in list_bundled_skills()]
    agents_skills_dir = ws / ".agents" / "skills"
    claude_skills_dir = ws / ".claude" / "skills"
    assert sorted(p.name for p in agents_skills_dir.iterdir()) == expected_skill_names
    assert sorted(p.name for p in claude_skills_dir.iterdir()) == expected_skill_names
    assert not (ws / ".marionette" / "skills").exists()
    assert not (ws / ".agents" / "skills.json").exists()
    assert (ws / ".marionette" / "skills_manifest.json").is_file()
    assert "@AGENTS.md" in (ws / "CLAUDE.md").read_text(encoding="utf-8")

    runtime_yaml = ws / ".marionette" / "generated" / "marionette_runtime.yaml"
    assert runtime_yaml.is_file()
    assert "jazzy-harmonic" in runtime_yaml.read_text(encoding="utf-8")

    assert checks
    assert all(check.ok for check in checks)
    check_map = {check.name: check for check in checks}
    assert check_map["claude_md_managed"].ok is True
    assert check_map["skills_agent_freshness"].ok is True


def test_ready_workspace_ci_skips_refs_but_syncs_skills_and_runs_codegen(tmp_path: Path) -> None:
    ws = tmp_path / "ci_ws"
    init_workspace(ws, role="robot", target_profile="humble-fortress")

    checks = ready_workspace(ws, ci=True)

    assert not (ws / ".marionette" / "refs").exists()
    expected_skill_names = [skill.slug for skill in list_bundled_skills()]
    assert sorted(p.name for p in (ws / ".agents" / "skills").iterdir()) == expected_skill_names
    assert sorted(p.name for p in (ws / ".claude" / "skills").iterdir()) == expected_skill_names
    assert (ws / ".marionette" / "generated" / "marionette_runtime.yaml").is_file()
    assert all(check.ok for check in checks)


def test_run_doctor_passes_on_initialized_workspace_and_reports_issues(tmp_path: Path) -> None:
    # Uninitialized workspace fails checks.
    missing_checks = {c.name: c for c in run_doctor(tmp_path)}
    assert missing_checks["manifest_exists"].ok is False
    assert missing_checks["python_version"].ok is True
    assert missing_checks["gitignore_managed"].ok is False
    assert missing_checks["agents_md_managed"].ok is False
    assert "manifest_valid" not in missing_checks

    # Initialized workspace reports stale agent skills until sync runs.
    ws = tmp_path / "bot"
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    checks = run_doctor(ws)
    check_map = {c.name: c for c in checks}

    assert set(check_map) == {
        "manifest_exists",
        "python_version",
        "gitignore_managed",
        "agents_md_managed",
        "claude_md_managed",
        "skills_agent_freshness",
        "manifest_valid",
        "chaos_profiles_valid",
    }
    assert check_map["claude_md_managed"].ok is True
    assert check_map["skills_agent_freshness"].ok is False
    assert "romarionette skills sync" in check_map["skills_agent_freshness"].detail

    sync_agent_skills(ws)
    checks = run_doctor(ws)
    assert all(c.ok for c in checks)

    # DoctorCheck is frozen.
    first = checks[0]
    assert isinstance(first, DoctorCheck)
    with pytest.raises(FrozenInstanceError):
        first.ok = False  # type: ignore[misc]

    # Invalid marionette.yaml causes manifest_valid to fail.
    (ws / "marionette.yaml").write_text("version: 999\n", encoding="utf-8")
    bad_map = {c.name: c for c in run_doctor(ws)}
    assert bad_map["manifest_exists"].ok is True
    assert bad_map["manifest_valid"].ok is False

    # Malformed YAML also causes manifest_valid to fail without raising.
    (ws / "marionette.yaml").write_text(": [unclosed\n", encoding="utf-8")
    malformed_map = {c.name: c for c in run_doctor(ws)}
    assert malformed_map["manifest_valid"].ok is False


def test_dirty_state_legacy_skills_and_tampered_mirror_fail_then_ready_fixes(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "dirty_ws"
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    ready_workspace(ws)

    leftover = ws / ".marionette" / "skills" / "core"
    leftover.mkdir(parents=True)
    (leftover / "testing.md").write_text("# stale legacy skill\n", encoding="utf-8")
    mirror = ws / ".claude" / "skills" / "marionette-testing" / "SKILL.md"
    mirror.write_text("tampered mirror\n", encoding="utf-8")

    dirty_checks = {check.name: check for check in run_doctor(ws)}
    freshness = dirty_checks["skills_agent_freshness"]
    assert freshness.ok is False
    assert "Stale:" in freshness.detail
    assert "romarionette skills sync" in freshness.detail

    fixed_checks = ready_workspace(ws)
    fixed_map = {check.name: check for check in fixed_checks}
    assert all(check.ok for check in fixed_checks), fixed_checks
    assert fixed_map["skills_agent_freshness"].ok is True
    assert not (ws / ".marionette" / "skills").exists()
    original = CORE_SKILLS_DIR / "marionette-testing" / "SKILL.md"
    assert mirror.read_bytes() == original.read_bytes()


def test_doctor_flags_stale_generated_files(tmp_path: Path) -> None:
    from romarionette.core.workspace.codegen import sync_generated
    from romarionette.core.workspace.schema import load_workspace_config
    from romarionette.core.workspace.workspace import init_workspace, run_doctor

    manifest = init_workspace(tmp_path)
    cfg = load_workspace_config(manifest)
    sync_generated(cfg, tmp_path)
    assert all(c.ok for c in run_doctor(tmp_path) if c.name == "generated-ssot-freshness")

    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(tmp_path.name, "renamed_project"),
        encoding="utf-8",
    )
    freshness = [c for c in run_doctor(tmp_path) if c.name == "generated-ssot-freshness"]
    assert len(freshness) == 1
    assert freshness[0].ok is False


def test_ready_with_client_hydrates_client_dist(tmp_path: Path) -> None:
    from romarionette.core.workspace.workspace import init_workspace, ready_workspace

    init_workspace(tmp_path)
    client_dist = tmp_path / "client_build"
    client_dist.mkdir()
    (client_dist / "index.html").write_text("<html>ok</html>", encoding="utf-8")

    ready_workspace(
        tmp_path,
        ci=True,
        with_client=True,
        client_dist_source=client_dist,
    )
    assert (tmp_path / ".marionette" / "client_dist" / "index.html").is_file()


def test_patch_agents_md_includes_full_workflow_and_role(tmp_path: Path) -> None:
    robot_ws = tmp_path / "robot"
    robot_ws.mkdir()
    (robot_ws / "marionette.yaml").write_text("version: 1\nproject: demo\n", encoding="utf-8")
    ag_path = patch_agents_md(robot_ws, "humble-fortress")
    text = ag_path.read_text(encoding="utf-8")

    for expected in (
        "Workspace Role:** `robot`",
        "Active Target Profile:** `humble-fortress`",
        ".marionette/refs/INDEX.md",
        ".marionette/refs/romarionette/CLI_REFERENCE.md",
        ".marionette/refs/romarionette/docker/",
        ".marionette/refs/romarionette/examples/",
        "4-bucket",
        "time.sleep()",
        "marionette_topics",
        "isolation_scope",
        "marionette-update-tests",
        "marionette-audit-diff",
        "romarionette ready",
        "romarionette compare",
        "romarionette export",
        "romarionette skills check",
        "### Skill Routing Table",
    ):
        assert expected in text, f"Missing {expected!r} in patched AGENTS.md"

    client_ws = tmp_path / "client"
    client_ws.mkdir()
    (client_ws / "marionette-client.yaml").write_text(
        "version: 1\nrole: client\ncontract_source: ../marionette.yaml\n", encoding="utf-8"
    )
    client_text = patch_agents_md(client_ws, "humble-fortress").read_text(encoding="utf-8")
    assert "Workspace Role:** `client`" in client_text
