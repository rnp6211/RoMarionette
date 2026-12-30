"""Unit tests for the optional Textual 5-tab TUI cockpit and tab view models."""

from __future__ import annotations

import builtins
import sys
from pathlib import Path
from typing import Any

import pytest

from romarionette.core.workspace.workspace import init_workspace
from romarionette.tui import TABS, launch_tui, mirror_command
from romarionette.tui.tabs import artifacts, control, dev_refs, hardware, profiler, tests

EXPECTED_TABS: list[tuple[str, str, str]] = [
    ("control", "Control", "romarionette doctor"),
    ("tests", "Tests", "romarionette test --dry-run"),
    ("profiler", "Profiler", "romarionette test --profile deep"),
    ("artifacts", "Artifacts", "romarionette replay <artifact.mcap>"),
    ("hardware", "Hardware", "romarionette export --all --verify"),
    ("dev_refs", "Dev & Refs", "romarionette refs sync"),
]


def test_tabs_exist_in_order_with_unique_metadata() -> None:
    assert TABS == (control, tests, profiler, artifacts, hardware, dev_refs)
    assert len(TABS) == 6

    tab_ids = [tab.TAB_ID for tab in TABS]
    tab_titles = [tab.TAB_TITLE for tab in TABS]
    cli_commands = [tab.DEFAULT_CLI_COMMAND for tab in TABS]

    assert len(set(tab_ids)) == 6
    assert len(set(tab_titles)) == 6
    assert len(set(cli_commands)) == 6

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

    custom_skill = tmp_path / ".agents" / "skills" / "custom-skill" / "SKILL.md"
    custom_skill.parent.mkdir(parents=True)
    custom_skill.write_text(
        "---\nname: custom-skill\ndescription: Use when testing the TUI\n---\n\n# Custom\n",
        encoding="utf-8",
    )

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
    assert "custom-skill" in dev_refs_summary


def test_importing_tui_does_not_require_textual() -> None:
    import subprocess

    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, romarionette.tui; assert 'textual' not in sys.modules",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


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


def test_control_snapshot_and_actions(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    snap = control.load_control_snapshot(tmp_path)
    assert snap.project == tmp_path.name
    assert snap.target_profile == "humble-fortress"
    assert any(c.name == "manifest_exists" and c.ok for c in snap.checks)

    assert control.run_control_action(tmp_path, "sync").cli_command == "romarionette sync"
    assert control.run_control_action(tmp_path, "audit").cli_command == "romarionette audit"
    assert control.run_control_action(tmp_path, "doctor").cli_command == "romarionette doctor"
    assert control.run_control_action(tmp_path, "estop").ok is True


def test_control_actions_handle_missing_manifest_gracefully(tmp_path: Path) -> None:
    assert control.run_control_action(tmp_path, "sync").ok is False
    assert control.run_control_action(tmp_path, "audit").ok is False


def test_tests_snapshot_computes_coverage_badges(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    (tmp_path / "marionette.yaml").write_text(
        """version: 1
project: cov_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
subsystems:
  vision:
    contracts:
      - id: detect_target
        required_tier: 1
      - id: occlusion_recovery
        required_tier: 1
""",
        encoding="utf-8",
    )
    tdir = tmp_path / "tests"
    tdir.mkdir()
    (tdir / "test_v.py").write_text(
        '@marionette_covers("vision", "detect_target", 1)\ndef test_d(): pass\n',
        encoding="utf-8",
    )
    snap = tests.load_tests_snapshot(tmp_path)
    status_by_id = {r.contract: r.coverage_status for r in snap.rows}
    assert status_by_id["detect_target"] == "COVERED"
    assert status_by_id["occlusion_recovery"] == "MISSING"
    assert (
        tests.run_tests_action(tmp_path, dry_run=True).cli_command == "romarionette test --dry-run"
    )


def test_profiler_snapshot_reads_budgets_and_sparklines(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    prof_dir = tmp_path / ".marionette" / "artifacts" / "run1" / "profiles"
    prof_dir.mkdir(parents=True)
    (prof_dir / "metrics.csv").write_text("rtf,rss_mb\n0.5,100\n0.9,120\n", encoding="utf-8")
    snap = profiler.load_profiler_snapshot(tmp_path)
    assert len(snap.rtf_sparkline) == 2
    assert len(snap.rss_sparkline) == 2


def test_artifacts_list_detail_and_timeline_filter(tmp_path: Path) -> None:
    run_dir = tmp_path / ".marionette" / "artifacts" / "20260101_demo"
    run_dir.mkdir(parents=True)
    (run_dir / "summary.json").write_text('{"passed": false, "suite": "demo"}', encoding="utf-8")
    (run_dir / "timeline.jsonl").write_text(
        '{"sim_time": 1.0, "topic": "/marionette/marker", "payload": {"label": "start"}}\n'
        '{"sim_time": 2.0, "topic": "/marionette/estop", "payload": {"reason": "manual"}}\n',
        encoding="utf-8",
    )
    (run_dir / "failure_clip.jsonl").write_text("", encoding="utf-8")

    runs = artifacts.list_artifact_runs(tmp_path)
    assert len(runs) == 1
    detail = artifacts.load_artifact_detail(run_dir)
    assert detail.run.passed is False
    assert len(artifacts.filter_timeline_events(detail.timeline, query="estop")) == 1
    assert "failure_clip.jsonl" in detail.replay_command


def test_dev_refs_snapshot_loads_index_skills_and_audit(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    refs_dir = tmp_path / ".marionette" / "refs"
    refs_dir.mkdir(parents=True)
    (refs_dir / "INDEX.md").write_text("# Index\n", encoding="utf-8")
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "bad.py").write_text("import time\ntime.sleep(1)\n", encoding="utf-8")

    snap = dev_refs.load_dev_refs_snapshot(tmp_path, include_audit=True)
    assert "# Index" in snap.refs_index_text
    assert any(v.rule == "wall-clock/sleep" for v in snap.violations)
    skills_by_slug = {skill.slug: skill for skill in snap.skills}
    assert "marionette-testing" in skills_by_slug
    assert skills_by_slug["marionette-testing"].source == "core"
    assert skills_by_slug["marionette-testing"].agents_present is False
    assert skills_by_slug["marionette-testing"].claude_present is False

    from romarionette.core.workspace.skills import sync_agent_skills

    sync_agent_skills(tmp_path)
    refreshed = {
        skill.slug: skill
        for skill in dev_refs.load_dev_refs_snapshot(tmp_path, include_audit=False).skills
    }
    assert refreshed["marionette-testing"].agents_present is True
    assert refreshed["marionette-testing"].claude_present is True
    assert dev_refs.build_summary(tmp_path).count("marionette-testing") >= 1


def test_client_skills_and_sync_action(tmp_path: Path) -> None:
    from romarionette.tui import client_tabs

    init_workspace(tmp_path, role="client", target_profile="humble-fortress")
    skills = client_tabs.list_client_skills(tmp_path)
    testing = next(skill for skill in skills if skill.slug == "marionette-testing")
    assert testing.source == "core"
    assert testing.agents_present is False

    result = client_tabs.run_client_action(tmp_path, "skills_sync")
    assert result.ok is True
    assert result.cli_command == "romarionette skills sync"
    assert result.title == "Sync Skills"
    refreshed = {skill.slug: skill for skill in client_tabs.list_client_skills(tmp_path)}
    assert refreshed["marionette-testing"].agents_present is True
    assert refreshed["marionette-testing"].claude_present is True


def test_control_skills_sync_action(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    result = control.run_control_action(tmp_path, "skills_sync")
    assert result.ok is True
    assert result.cli_command == "romarionette skills sync"
    assert result.title == "Sync Skills"
    assert (tmp_path / ".agents" / "skills" / "marionette-testing" / "SKILL.md").is_file()


def test_theme_uses_distinct_role_accents() -> None:
    from romarionette.tui.theme import build_cockpit_css

    robot_css = build_cockpit_css("robot")
    client_css = build_cockpit_css("client")
    assert "#38bdf8" in robot_css
    assert "#a78bfa" in client_css
    assert "cmd-btn" in robot_css
    assert "cmd-btn-danger" in robot_css


def test_agent_manager_command_and_lifecycle(tmp_path: Path) -> None:
    from romarionette.tui.agent_manager import (
        AgentOptions,
        AgentProcessManager,
        build_agent_cli_command,
    )

    opts = AgentOptions(
        mode="agent",
        profile="sim",
        host="127.0.0.1",
        port=8099,
        chaos_profile="comms_blackout",
        chaos_seed=7,
    )
    cmd = build_agent_cli_command(opts, tmp_path)
    assert "agent" in cmd
    assert "--profile" in cmd and "sim" in cmd
    assert "--port" in cmd and "8099" in cmd
    assert "--chaos" in cmd and "comms_blackout" in cmd
    assert "--chaos-seed" in cmd and "7" in cmd

    mock_opts = AgentOptions(mode="mock-agent", host="0.0.0.0", port=8085)
    mock_cmd = build_agent_cli_command(mock_opts, tmp_path)
    assert "mock-agent" in mock_cmd
    assert "--serve" in mock_cmd
    assert "--port" in mock_cmd and "8085" in mock_cmd

    class _FakeProc:
        def __init__(self, args: list[str], **_kwargs: Any) -> None:
            self.args = args
            self.terminated = False
            self.killed = False
            self._alive = True

        def poll(self) -> int | None:
            return None if self._alive else 0

        def terminate(self) -> None:
            self.terminated = True
            self._alive = False

        def wait(self, timeout: float | None = None) -> int:
            _ = timeout
            return 0

        def kill(self) -> None:
            self.killed = True
            self._alive = False

    spawned: list[_FakeProc] = []

    def _factory(args: list[str], **kwargs: Any) -> _FakeProc:
        proc = _FakeProc(args, **kwargs)
        spawned.append(proc)
        return proc

    mgr = AgentProcessManager(tmp_path, popen_factory=_factory)
    assert mgr.is_running is False
    assert mgr.base_url is None

    start_res = mgr.start(opts)
    assert start_res.ok is True
    assert mgr.is_running is True
    assert mgr.base_url == "http://127.0.0.1:8099"
    assert len(spawned) == 1

    # Double-start is rejected safely without spawning a second process.
    second = mgr.start(opts)
    assert second.ok is False
    assert len(spawned) == 1

    stop_res = mgr.stop()
    assert stop_res.ok is True
    assert mgr.is_running is False
    assert mgr.base_url is None
    assert spawned[0].terminated is True
