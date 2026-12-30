"""Unit tests for scripts/generate_changelog.py (zero-emoji Conventional Commits changelog)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

_SCRIPT_PATH = Path("scripts/generate_changelog.py")


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_changelog", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    import sys

    sys.modules["generate_changelog"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_parse_commit_categories_and_breaking_changes() -> None:
    mod = _load_module()

    feat = mod.parse_commit("abc1234567", "feat(hardware): add exporter (#42)", "")
    assert feat.category == "Features"
    assert feat.breaking is False
    assert feat.scope == "hardware"
    assert feat.pr_number == "42"

    brk_bang = mod.parse_commit("def1234567", "refactor(sim)!: split harness.py", "")
    assert brk_bang.breaking is True
    assert brk_bang.category == "Breaking Changes"

    brk_footer = mod.parse_commit(
        "9991234567",
        "chore(cli): remove rmar alias",
        "Some details.\n\nBREAKING CHANGE: rmar binary removed.",
    )
    assert brk_footer.breaking is True
    assert brk_footer.category == "Breaking Changes"
    assert "rmar binary removed." in (brk_footer.breaking_note or "")

    fallback = mod.parse_commit("1112223334", "misc cleanup commit", "")
    assert fallback.category == "Build, CI & Chores"

    skipped = mod.parse_commit("5556667778", "chore(release): update CHANGELOG.md for v0.1.0", "")
    assert skipped.skip is True


def test_render_release_section_omits_empty_and_no_emojis() -> None:
    mod = _load_module()
    commits = [
        mod.parse_commit("aaaa1111", "feat(core): add widget (#10)", ""),
        mod.parse_commit("bbbb2222", "fix(cli): handle missing file", ""),
    ]
    md = mod.render_release_section(
        "v0.1.0",
        "2026-12-30",
        commits,
        repo_url="https://github.com/rnp6211/RoMarionette",
        prev_tag=None,
    )
    assert (
        "## [v0.1.0](https://github.com/rnp6211/RoMarionette/releases/tag/v0.1.0) - 2026-12-30"
        in md
    )
    assert "### Features" in md
    assert "### Bug Fixes" in md
    assert "### Breaking Changes" not in md
    assert "### Tests" not in md
    assert "[#10](https://github.com/rnp6211/RoMarionette/pull/10)" in md
    assert "Full Changelog:" not in md

    md_with_prev = mod.render_release_section(
        "v0.1.1",
        "2026-12-31",
        commits,
        repo_url="https://github.com/rnp6211/RoMarionette",
        prev_tag="v0.1.0",
    )
    assert "compare/v0.1.0...v0.1.1" in md_with_prev


def test_prepend_changelog_puts_latest_on_top_and_is_idempotent() -> None:
    mod = _load_module()
    base = "# Changelog\n\n<!-- CHANGELOG:TOP -->\n"
    s1 = "## [v0.1.0](https://example.com/v0.1.0) - 2026-12-30\n\n### Features\n- first\n"
    s2 = "## [v0.1.1](https://example.com/v0.1.1) - 2026-12-31\n\n### Bug Fixes\n- second\n"

    after_v1 = mod.prepend_changelog(base, "v0.1.0", s1)
    assert "v0.1.0" in after_v1

    after_v2 = mod.prepend_changelog(after_v1, "v0.1.1", s2)
    assert after_v2.index("v0.1.1") < after_v2.index("v0.1.0")

    # Re-running for v0.1.1 replaces it instead of duplicating.
    s2_updated = (
        "## [v0.1.1](https://example.com/v0.1.1) - 2026-12-31\n\n### Bug Fixes\n- updated\n"
    )
    after_v2_again = mod.prepend_changelog(after_v2, "v0.1.1", s2_updated)
    assert after_v2_again.count("## [v0.1.1]") == 1
    assert "- updated" in after_v2_again
    assert "- second" not in after_v2_again
