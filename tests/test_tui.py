"""Unit tests for the optional Textual 5-tab TUI cockpit and tab view models."""

from __future__ import annotations

import builtins
import sys
from pathlib import Path
from typing import Any

import pytest

from romarionette.core.workspace import init_workspace
from romarionette.tui import TABS, launch_tui, mirror_command
from romarionette.tui.tabs import artifacts, control, dev_refs, profiler, tests

EXPECTED_TABS: list[tuple[str, str, str]] = [
    ("control", "Control", "romarionette doctor"),
    ("tests", "Tests", "romarionette test --dry-run"),
    ("profiler", "Profiler", "romarionette test --profile deep"),
    ("artifacts", "Artifacts", "romarionette replay <artifact.mcap>"),
    ("dev_refs", "Dev & Refs", "romarionette refs sync"),
]


def test_tabs_exist_in_order_with_unique_metadata() -> None:
    assert TABS == (control, tests, profiler, artifacts, dev_refs)
    assert len(TABS) == 5

    tab_ids = [tab.TAB_ID for tab in TABS]
    tab_titles = [tab.TAB_TITLE for tab in TABS]
    cli_commands = [tab.DEFAULT_CLI_COMMAND for tab in TABS]

    assert len(set(tab_ids)) == 5
    assert len(set(tab_titles)) == 5
    assert len(set(cli_commands)) == 5

    observed = [(tab.TAB_ID, tab.TAB_TITLE, tab.DEFAULT_CLI_COMMAND) for tab in TABS]
    assert observed == EXPECTED_TABS


def test_mirror_command_returns_expected_cli_and_rejects_unknown() -> None:
    for tab_id, _title, expected_cmd in EXPECTED_TABS:
        assert mirror_command(tab_id) == expected_cmd

    with pytest.raises(KeyError):
        mirror_command("unknown-tab")


def test_each_tab_build_summary_returns_non_empty_string_on_empty_workspace(tmp_path: Path) -> None:
    for tab in TABS:
        summary = tab.build_summary(tmp_path)
        assert isinstance(summary, str)
        assert summary.strip() != ""


def test_tab_summaries_reflect_workspace_state(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        """version: 1
project: test-bot
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
subsystems:
  nav:
    contracts:
      - id: nav.goal_reached
        required_tier: 1
        priority: P1
performance_budgets:
  min_rtf: 0.85
  nodes:
    planner:
      max_rss_mb: 256.0
""",
        encoding="utf-8",
    )

    artifacts_dir = tmp_path / ".marionette" / "artifacts" / "run_01"
    artifacts_dir.mkdir(parents=True)
    (artifacts_dir / "summary.json").write_text('{"passed": true}\n', encoding="utf-8")

    local_skills = tmp_path / ".marionette" / "skills" / "local"
    local_skills.mkdir(parents=True)
    (local_skills / "custom.md").write_text("# Custom\n", encoding="utf-8")

    control_summary = control.build_summary(tmp_path)
    assert "manifest_exists" in control_summary
    assert "manifest_valid" in control_summary

    tests_summary = tests.build_summary(tmp_path)
    assert "test-bot" in tests_summary
    assert "readonly-parallel" in tests_summary

    profiler_summary = profiler.build_summary(tmp_path)
    assert "0.85" in profiler_summary
    assert "planner" in profiler_summary

    artifacts_summary = artifacts.build_summary(tmp_path)
    assert "summary.json" in artifacts_summary

    dev_refs_summary = dev_refs.build_summary(tmp_path)
    assert "custom.md" in dev_refs_summary


def test_importing_tui_does_not_require_textual() -> None:
    assert "textual" not in sys.modules


def test_launch_tui_raises_clear_runtime_error_when_textual_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def _block_textual(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        if name == "textual" or name.startswith("textual."):
            raise ModuleNotFoundError("No module named 'textual'", name="textual")
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _block_textual)

    with pytest.raises(RuntimeError, match=r"romarionette\[tui\]"):
        launch_tui(tmp_path)
