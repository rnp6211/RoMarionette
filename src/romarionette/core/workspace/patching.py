"""Idempotent managed-block patching for .gitignore, AGENTS.md, and CLAUDE.md."""

from pathlib import Path

from romarionette.core.workspace.skills import (
    MANAGED_PREFIX,
    manifest_claude_slugs,
    resolve_skills,
)

GITIGNORE_START = "# >>> marionette >>>"
GITIGNORE_END = "# <<< marionette <<<"
AGENTS_START = "<!-- MARIONETTE:START -->"
AGENTS_END = "<!-- MARIONETTE:END -->"
CLAUDE_START = "<!-- MARIONETTE:START -->"
CLAUDE_END = "<!-- MARIONETTE:END -->"

_GITIGNORE_ENTRIES: tuple[str, ...] = (
    ".marionette/",
    ".marionette/refs/",
    ".marionette/generated/",
    ".marionette/artifacts/",
    ".marionette/client_dist/",
    ".marionette/exports/",
    ".marionette/skills_manifest.json",
    ".agents/skills/marionette-*/",
    ".claude/skills/marionette-*/",
)


def _find_marker_span(text: str, start_marker: str, end_marker: str) -> tuple[int, int] | None:
    """Return ``(start_idx, end_idx)`` if both markers appear with start before end."""
    start_idx = text.find(start_marker)
    if start_idx == -1:
        return None
    end_idx = text.find(end_marker, start_idx + len(start_marker))
    if end_idx == -1:
        return None
    return start_idx, end_idx


def patch_managed_block(
    existing: str,
    start_marker: str,
    end_marker: str,
    block_body: str,
) -> str:
    """Insert or replace a marker-delimited block while preserving all outside content."""
    body = block_body.strip("\r\n")
    managed_block = (
        f"{start_marker}\n{body}\n{end_marker}" if body else f"{start_marker}\n{end_marker}"
    )

    span = _find_marker_span(existing, start_marker, end_marker)
    if span is not None:
        start_idx, end_idx = span
        return f"{existing[:start_idx]}{managed_block}{existing[end_idx + len(end_marker) :]}"

    if not existing:
        return f"{managed_block}\n"
    if existing.endswith("\n\n"):
        separator = ""
    elif existing.endswith("\n"):
        separator = "\n"
    else:
        separator = "\n\n"
    return f"{existing}{separator}{managed_block}\n"


def _patch_file(path: Path, start_marker: str, end_marker: str, block_body: str) -> Path:
    """Read, patch a managed block, and write ``path`` back if changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    updated = patch_managed_block(existing, start_marker, end_marker, block_body)
    if updated != existing or not path.exists():
        path.write_text(updated, encoding="utf-8")
    return path


def expected_gitignore_text(workspace_root: Path) -> str:
    """Return the ``.gitignore`` content a sync would produce for ``workspace_root``."""
    entries = list(_GITIGNORE_ENTRIES)
    for slug in manifest_claude_slugs(workspace_root):
        if slug.startswith(MANAGED_PREFIX):
            continue
        mirror_entry = f".claude/skills/{slug}/"
        if mirror_entry not in entries:
            entries.append(mirror_entry)
    path = workspace_root / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    return patch_managed_block(existing, GITIGNORE_START, GITIGNORE_END, "\n".join(entries))


def patch_gitignore(workspace_root: Path) -> Path:
    """Write or update the Marionette managed block in ``.gitignore``."""
    path = workspace_root / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.is_file() else None
    updated = expected_gitignore_text(workspace_root)
    if updated != existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return path


def patch_agents_md(workspace_root: Path, profile: str) -> Path:
    """Write or update the Marionette managed block in ``AGENTS.md``."""
    is_client = (workspace_root / "marionette-client.yaml").is_file() and not (
        workspace_root / "marionette.yaml"
    ).is_file()
    role = "client" if is_client else "robot"

    lines = [
        "## Marionette Workspace Context",
        "",
        f"- **Workspace Role:** `{role}`",
        f"- **Active Target Profile:** `{profile}`",
        "- **Reference Index:** `.marionette/refs/INDEX.md`",
        "- **CLI Reference:** `.marionette/refs/romarionette/CLI_REFERENCE.md`",
        "- **Docker Blueprints:** `.marionette/refs/romarionette/docker/`",
        "- **Example Workspaces:** `.marionette/refs/romarionette/examples/`",
        "",
        "### Architecture & Engineering Guardrails",
        "",
        "- **Control Plane vs. Data Plane:** Never `import romarionette` inside robot runtime nodes; integrate via `marionette.yaml` / `marionette-client.yaml`.",
        "- **4-Bucket Layout:** Place ROS 2 packages under `src/shared/`, `src/sim/`, or per-robot buckets (`src/robot_1/`, `src/robot_2/`). Only `src/sim/` may depend on Gazebo (`ros_gz_*`, `gazebo_*`).",
        "- **Sim-Time Only:** Never use `time.sleep()`, `datetime.now()`, or `create_wall_timer()` in sim/test harnesses or robot nodes; bind to `/clock` sim-time (`use_sim_time:=true`).",
        "- **Single Source of Truth (SSoT):** Declare topics in `marionette.yaml` under `topics:`; consume `marionette_topics` or `.marionette/generated/marionette_topics.py` instead of hardcoding strings.",
        "- **Step-by-Step Adoption:** Start with `.agents/skills/marionette-guide/SKILL.md` for full migration, Docker, and hardware export workflows.",
        "",
        "### Testing & Integrity Rules",
        "",
        "- **Strict phase separation:** Never modify test files and production code in the same task unless explicitly told to do so (`marionette-update-tests` for Phase A Red; `marionette-audit-diff` before merge).",
        "- **Stop and propose:** If an existing test appears outdated or contradicts the spec during an implementation task, STOP immediately without editing the test. Explain the conflict and wait for approval.",
        "- **No implementation shortcuts:** Never hardcode test fixture values, branch on test/CI env vars (`PYTEST`, `CI`, `MOCK`), reference `chaos` topics in robot nodes, or swallow errors with silent `except: pass`.",
        "- **No cheating test tiers:** Unit + Tier 1 are the fast zero-Gazebo CI gate; Tier 2 and Tier 3 MUST be black-box via `marionette_sim` (`isolation_scope`, `step()`, `expect.*`). Never import robot nodes directly or call manual `.step()` loops in Tier 2/3 tests.",
        "- **Required verification:** Run `romarionette audit`, `romarionette coverage`, and the full test suite before claiming completion. Do not cherry-pick subsets.",
        "- **Honest reporting:** List exact files changed and any failing, skipped, or offline/mocked tests.",
        "",
        "### Quick CLI Reference",
        "",
        "| Command | Purpose |",
        "| --- | --- |",
        "| `romarionette` / `romarionette ui` | Launch Textual cockpit (6-tab Robot or 4-tab Client) |",
        "| `romarionette ready [--ci]` | Hydrate refs, sync skills, run codegen, and run `doctor` |",
        "| `romarionette doctor [--profile sim\\|hw]` | Verify manifest, managed blocks, skills, SSoT, or hardware |",
        "| `romarionette sync` | Compile SSoT manifests into ROS/MCU/JSON/TS bindings |",
        "| `romarionette audit [--changed]` | Run static AST, QoS, SDF, 4-bucket, and anti-cheat checks |",
        "| `romarionette coverage` | Verify `@marionette_covers` covers every contract |",
        "| `romarionette test [--tier ...] [--chaos ...]` | Run wave-scheduled tests with profiling & artifacts |",
        "| `romarionette compare --chaos-a ... --chaos-b ...` | Interleaved A/B comparison with Student-t 95% CI |",
        "| `romarionette render <bundle_dir>` | Offline render `evidence_sheet.png` and `evidence.mp4` |",
        "| `romarionette export --all --format bundle\\|docker` | Export isolated hardware bundle or Docker context |",
        "| `romarionette deploy --all --execute` | Rootless SSH atomic deploy with rollback |",
        "| `romarionette pipeline --stages ...` | Continuous Sim -> HIL -> Export -> Deploy pipeline |",
        "| `romarionette refs sync` | Sync ROS/Gazebo, `deps/`, CLI ref, Docker & example blueprints |",
        "| `romarionette skills check` | Verify `.agents/skills` and `.claude/skills` freshness |",
        "",
        "### Skill Routing Table",
        "",
        "| Skill | Scope | Path |",
        "| --- | --- | --- |",
    ]
    for slug, skill in resolve_skills(workspace_root).items():
        description = skill.description.replace("|", "\\|")
        lines.append(f"| `{slug}` | {description} | `.agents/skills/{slug}/SKILL.md` |")
    return _patch_file(
        workspace_root / "AGENTS.md",
        AGENTS_START,
        AGENTS_END,
        "\n".join(lines),
    )


def patch_claude_md(workspace_root: Path) -> Path:
    """Write or update the Claude Code managed block importing ``@AGENTS.md``."""
    return _patch_file(
        workspace_root / "CLAUDE.md",
        CLAUDE_START,
        CLAUDE_END,
        "@AGENTS.md",
    )


__all__ = [
    "AGENTS_END",
    "AGENTS_START",
    "CLAUDE_END",
    "CLAUDE_START",
    "GITIGNORE_END",
    "GITIGNORE_START",
    "_find_marker_span",
    "expected_gitignore_text",
    "patch_agents_md",
    "patch_claude_md",
    "patch_gitignore",
    "patch_managed_block",
]
