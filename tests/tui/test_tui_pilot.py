"""Headless Textual Pilot tests for the interactive 5-tab Marionette cockpit."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("textual")

from textual.widgets import DataTable, Input, RichLog, Static, TabbedContent

from romarionette.core.workspace.workspace import init_workspace
from romarionette.tui import build_tui_app


def test_pilot_composes_all_5_tabs_and_switches_with_keys_1_to_5(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            tabs = app.query_one(TabbedContent)
            assert tabs.active == "control"

            for key, tab_id in [
                ("2", "tests"),
                ("3", "profiler"),
                ("4", "artifacts"),
                ("5", "hardware"),
                ("6", "dev_refs"),
                ("1", "control"),
            ]:
                await pilot.press(key)
                await pilot.pause()
                assert tabs.active == tab_id
                mirror = str(app.query_one("#cli-mirror-bar", Static).render())
                assert mirror.startswith("$ ")

    asyncio.run(_run())


def test_pilot_empty_workspace_does_not_crash(tmp_path: Path) -> None:
    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(100, 30)) as pilot:
            for key in ("2", "3", "4", "5", "1"):
                await pilot.press(key)
                await pilot.pause()

    asyncio.run(_run())


def test_pilot_artifacts_timeline_filter_updates_table(tmp_path: Path) -> None:
    run_dir = tmp_path / ".marionette" / "artifacts" / "20260101_demo"
    run_dir.mkdir(parents=True)
    (run_dir / "summary.json").write_text('{"passed": true, "suite": "demo"}', encoding="utf-8")
    (run_dir / "timeline.jsonl").write_text(
        '{"sim_time": 1.0, "topic": "/odom", "payload": {"x": 0}}\n'
        '{"sim_time": 2.0, "topic": "/estop", "payload": {"manual": true}}\n',
        encoding="utf-8",
    )

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("4")
            await pilot.pause()
            table = app.query_one("#artifacts-timeline-table", DataTable)
            assert table.row_count == 2
            flt = app.query_one("#timeline-filter", Input)
            flt.value = "estop"
            await pilot.pause()
            assert table.row_count == 1

    asyncio.run(_run())


def test_pilot_robot_toolbar_keyboard_navigation_and_panel_cycling(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("b")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "btn-ready"

            await pilot.press("l")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "btn-sync"

            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "control-table"

            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "control-log"

    asyncio.run(_run())


def test_pilot_help_modal_opens_and_closes_with_keyboard(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("?")
            await pilot.pause()
            assert len(app.screen_stack) == 2

            await pilot.press("escape")
            await pilot.pause()
            assert len(app.screen_stack) == 1

    asyncio.run(_run())


def test_pilot_buttons_preserve_key_badges_without_markup_corruption(tmp_path: Path) -> None:
    from textual.widgets import Button

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            for btn in app.query(Button):
                plain = btn.label.plain
                assert not plain.startswith(" "), (
                    f"{btn.id} has eaten tag / leading space: {plain!r}"
                )
                assert "[" in plain and "]" in plain, f"{btn.id} lost key badge brackets: {plain!r}"

    asyncio.run(_run())


def test_pilot_viewing_marionette_testing_skill_does_not_raise_markup_error(
    tmp_path: Path,
) -> None:
    from romarionette.core.workspace.skills import sync_agent_skills

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    sync_agent_skills(tmp_path)

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("6")
            await pilot.pause(0.4)
            tbl = app.query_one("#dev-skills-table", DataTable)
            for idx, skill in enumerate(app._skills):
                if skill.slug == "marionette-testing":
                    tbl.move_cursor(row=idx)
                    tbl.focus()
                    await pilot.press("enter")
                    await pilot.pause()
                    break
            rendered = str(app.query_one("#dev-preview", Static).render())
            assert "Deterministic Testing Skill" in rendered

    asyncio.run(_run())


def test_pilot_pressing_k_syncs_skills_with_feedback_on_both_cockpits(tmp_path: Path) -> None:
    robot_ws = tmp_path / "robot"
    client_ws = tmp_path / "client"
    init_workspace(robot_ws, role="robot", target_profile="humble-fortress")
    init_workspace(client_ws, role="client", target_profile="humble-fortress")

    async def _run_robot() -> None:
        app = build_tui_app(robot_ws, role="robot")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            log = app.query_one("#control-log", RichLog)
            before = len(log.lines)
            await pilot.press("k")
            await pilot.pause(0.5)
            assert (robot_ws / ".agents" / "skills" / "marionette-testing" / "SKILL.md").is_file()
            status = str(app.query_one("#worker-status", Static).render())
            assert status.strip() != ""
            assert len(log.lines) > before
            joined = "\n".join(str(line) for line in log.lines)
            assert "Sync Skills" in joined

    async def _run_client() -> None:
        app = build_tui_app(client_ws, role="client")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            log = app.query_one("#c-control-log", RichLog)
            before = len(log.lines)
            await pilot.press("k")
            await pilot.pause(0.5)
            assert (client_ws / ".agents" / "skills" / "marionette-testing" / "SKILL.md").is_file()
            status = str(app.query_one("#worker-status", Static).render())
            assert "Sync Skills" in status
            assert len(log.lines) > before
            joined = "\n".join(str(line) for line in log.lines)
            assert "Sync Skills" in joined

    asyncio.run(_run_robot())
    asyncio.run(_run_client())


def test_pilot_client_cockpit_focus_and_tab_cycling(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="client", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path, role="client")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "c-control-table"

            await pilot.press("3")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "c-gen-table"
            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "c-gen-preview-scroll"

            await pilot.press("4")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "c-skills-table"
            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "c-skill-preview-scroll"

    asyncio.run(_run())


def test_pilot_profiler_auto_refresh_preserves_badge_and_pauses_off_tab(tmp_path: Path) -> None:
    from textual.widgets import Button

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("3")
            await pilot.pause(0.2)
            btn = app.query_one("#btn-prof-auto", Button)
            assert "[g]" in btn.label.plain
            assert app._auto_timer is None

            await pilot.press("g")
            await pilot.pause(0.1)
            assert btn.label.plain == "[g] Auto: ON"
            assert app._auto_enabled is True
            assert app._auto_timer is not None

            # Auto-pauses when leaving Profiler tab
            await pilot.press("1")
            await pilot.pause(0.1)
            assert app._auto_timer is None

            # Resumes when returning to Profiler tab
            await pilot.press("3")
            await pilot.pause(0.1)
            assert app._auto_timer is not None

            # Turns cleanly off
            await pilot.press("g")
            await pilot.pause(0.1)
            assert btn.label.plain == "[g] Auto: OFF"
            assert app._auto_enabled is False
            assert app._auto_timer is None

    asyncio.run(_run())


def test_pilot_dev_refs_buttons_and_audit_jump_to_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from romarionette.tui.tabs import dev_refs as dev_refs_mod
    from romarionette.tui.tabs.control import ActionResult

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    bad_file = tmp_path / "src" / "demo_pkg" / "node.py"
    bad_file.parent.mkdir(parents=True)
    bad_file.write_text("import time\n\ntime.sleep(0.1)\n", encoding="utf-8")

    launched: list[str] = []

    def fake_open(root: Path, location: str, **_kwargs: object) -> ActionResult:
        launched.append(location)
        return ActionResult(
            ok=True,
            cli_command=f"code --goto {location}",
            title="Open Violation",
            output=f"Launched: code --goto {location}",
        )

    monkeypatch.setattr(dev_refs_mod, "open_audit_location", fake_open)

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("6")
            await pilot.pause(0.5)
            tbl = app.query_one("#dev-audit-table", DataTable)
            assert tbl.row_count >= 1
            tbl.focus()
            await pilot.press("o")
            await pilot.pause(0.1)
            assert launched
            activity = str(app.query_one("#dev-activity", Static).render())
            assert "Launched:" in activity
            mirror = str(app.query_one("#cli-mirror-bar", Static).render())
            assert "code --goto" in mirror

            # Refs Sync writes feedback directly on Dev & Refs tab (not hidden on Tab 1)
            await pilot.press("f")
            await pilot.pause(0.5)
            dev_preview = str(app.query_one("#dev-preview", Static).render())
            assert "INDEX" in dev_preview or "Synced refs" in dev_preview or "Refs" in dev_preview

    asyncio.run(_run())


def test_pilot_all_robot_and_client_control_buttons_show_feedback(tmp_path: Path) -> None:
    robot_ws = tmp_path / "robot"
    client_ws = tmp_path / "client"
    init_workspace(robot_ws, role="robot", target_profile="humble-fortress")
    init_workspace(client_ws, role="client", target_profile="humble-fortress")

    async def _run_robot() -> None:
        app = build_tui_app(robot_ws, role="robot")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.3)
            for key in ("d", "s", "a", "c", "t"):
                await pilot.press(key)
                await pilot.pause(0.35)
                status = str(app.query_one("#worker-status", Static).render())
                assert status.strip() != ""

    async def _run_client() -> None:
        app = build_tui_app(client_ws, role="client")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            for key in ("d", "p"):
                await pilot.press(key)
                await pilot.pause(0.35)
                status = str(app.query_one("#worker-status", Static).render())
                assert status.strip() != ""
            await pilot.press("2")
            await pilot.pause(0.2)
            ep_activity = str(app.query_one("#c-endpoints-activity", Static).render())
            assert ep_activity.strip() != ""

    asyncio.run(_run_robot())
    asyncio.run(_run_client())


def test_pilot_artifacts_toolbar_keyboard_focus_and_shortcuts(tmp_path: Path) -> None:
    import json

    artifacts_dir = tmp_path / ".marionette" / "artifacts"
    run_a = artifacts_dir / "20260101_010000_base"
    run_b = artifacts_dir / "20260102_010000_cand"
    for run_dir, suite in ((run_a, "base"), (run_b, "cand")):
        run_dir.mkdir(parents=True)
        (run_dir / "summary.json").write_text(
            json.dumps({"passed": True, "suite": suite}), encoding="utf-8"
        )
        (run_dir / "expectations.json").write_text(
            json.dumps(
                {
                    "summary": {"total": 1, "passed": 1, "failed": 0, "invariants_failed": 0},
                    "expectations": [
                        {
                            "name": "dock_pose",
                            "passed": True,
                            "expected": "0.0",
                            "actual": "0.01",
                            "delta": 0.01,
                            "unit": "m",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    # Nested child suite bundle inside run_b (matching ros-e2e_* layout)
    child_meta = run_b / "tier2_control" / "raw_frames" / "frames_meta.json"
    child_meta.parent.mkdir(parents=True)
    child_meta.write_text(json.dumps({"frames": []}), encoding="utf-8")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("4")
            await pilot.pause(0.3)

            # Keyboard toolbar focus & cycling
            await pilot.press("b")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "btn-artifact-render"

            await pilot.press("l")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "btn-artifact-compare"

            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None
            assert app.focused.id == "artifacts-runs-table"

            # [v] renders selected run (descending into child suite bundles)
            await pilot.press("v")
            await pilot.pause(0.5)
            preview = str(app.query_one("#artifact-preview", Static).render())
            assert "Render [" in preview
            assert "tier2_control" in preview
            mirror = str(app.query_one("#cli-mirror-bar", Static).render())
            assert "romarionette render" in mirror

            # [p] compares latest 2 runs in background worker
            await pilot.press("p")
            await pilot.pause(0.5)
            preview = str(app.query_one("#artifact-preview", Static).render())
            assert "A/B Compare [" in preview
            assert (artifacts_dir / "compare_latest" / "comparison.json").is_file()
            mirror = str(app.query_one("#cli-mirror-bar", Static).render())
            assert "romarionette compare" in mirror

            # Direct mouse click also activates buttons
            await pilot.click("#btn-artifact-render")
            await pilot.pause(0.4)
            assert "Render [" in str(app.query_one("#artifact-preview", Static).render())

            await pilot.click("#btn-artifact-compare")
            await pilot.pause(0.4)
            assert "A/B Compare [" in str(app.query_one("#artifact-preview", Static).render())

    asyncio.run(_run())


def test_pilot_artifacts_render_uses_selected_row(tmp_path: Path) -> None:
    artifacts_dir = tmp_path / ".marionette" / "artifacts"
    run_old = artifacts_dir / "20260101_old"
    run_new = artifacts_dir / "20260102_new"
    for run_dir in (run_old, run_new):
        run_dir.mkdir(parents=True)
        (run_dir / "summary.json").write_text('{"passed": true}', encoding="utf-8")

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("4")
            await pilot.pause(0.3)
            tbl = app.query_one("#artifacts-runs-table", DataTable)
            assert tbl.row_count == 2
            # Row 0 is newest (20260102_new); row 1 is older (20260101_old)
            tbl.move_cursor(row=1)
            await pilot.pause()
            await pilot.press("v")
            await pilot.pause(0.5)
            preview = str(app.query_one("#artifact-preview", Static).render())
            assert "20260101_old" in preview

    asyncio.run(_run())


def test_tui_test_tab_chaos_profile_selector(tmp_path: Path) -> None:
    from textual.widgets import Button

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    (tmp_path / "marionette.yaml").write_text(
        """version: 1
project: chaos_tui_bot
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
chaos:
  profiles:
    zeta_blur:
      seed: 9
    alpha_storm:
      seed: 3
""",
        encoding="utf-8",
    )

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("2")
            await pilot.pause(0.35)

            btn = app.query_one("#btn-cycle-chaos", Button)
            assert app._selected_chaos_profile is None
            assert "Chaos: none" in btn.label.plain
            assert "[" in btn.label.plain and "]" in btn.label.plain
            assert (
                str(app.query_one("#cli-mirror-bar", Static).render())
                == "$ romarionette test --dry-run"
            )

            # Click cycles: none -> alpha_storm -> zeta_blur -> none
            await pilot.click("#btn-cycle-chaos")
            await pilot.pause(0.1)
            assert app._selected_chaos_profile == "alpha_storm"
            assert "Chaos: alpha_storm" in btn.label.plain
            assert (
                str(app.query_one("#cli-mirror-bar", Static).render())
                == "$ romarionette test --dry-run --chaos alpha_storm"
            )

            await pilot.click("#btn-cycle-chaos")
            await pilot.pause(0.1)
            assert app._selected_chaos_profile == "zeta_blur"
            assert "Chaos: zeta_blur" in btn.label.plain
            assert (
                str(app.query_one("#cli-mirror-bar", Static).render())
                == "$ romarionette test --dry-run --chaos zeta_blur"
            )

            # Dry-run test button carries --chaos zeta_blur in CLI mirror and log
            await pilot.click("#btn-test-dry")
            await pilot.pause(0.4)
            assert (
                str(app.query_one("#cli-mirror-bar", Static).render())
                == "$ romarionette test --dry-run --chaos zeta_blur"
            )
            log_text = "\n".join(str(line) for line in app.query_one("#tests-log", RichLog).lines)
            assert "--chaos zeta_blur" in log_text

            # Cycle back to none via click
            await pilot.click("#btn-cycle-chaos")
            await pilot.pause(0.1)
            assert app._selected_chaos_profile is None
            assert "Chaos: none" in btn.label.plain
            assert (
                str(app.query_one("#cli-mirror-bar", Static).render())
                == "$ romarionette test --dry-run"
            )

            # Remaining Test tab buttons all execute cleanly
            await pilot.click("#btn-coverage")
            await pilot.pause(0.3)
            await pilot.click("#btn-test-changed")
            await pilot.pause(0.3)
            await pilot.click("#btn-test-all")
            await pilot.pause(0.3)
            assert str(app.query_one("#worker-status", Static).render()).strip() != ""

    asyncio.run(_run())


def test_pilot_six_tabs_hardware_and_options_modals(tmp_path: Path) -> None:
    """Verify 6th Hardware tab, TestOptionsModal, HardwareOptionsModal, and Client additions."""
    fleet = Path("examples/warehouse_fleet_sample")

    async def _run() -> None:
        app = build_tui_app(fleet)
        async with app.run_test(size=(130, 44)) as pilot:
            tabs = app.query_one(TabbedContent)
            await pilot.press("5")
            await pilot.pause()
            assert tabs.active == "hardware"
            hw_table = app.query_one("#hardware-table", DataTable)
            assert hw_table.row_count >= 2

            # Open Hardware Options modal and close with Esc.
            await pilot.press("ctrl+o")
            await pilot.pause()
            assert len(app.screen_stack) == 2
            await pilot.press("escape")
            await pilot.pause()
            assert len(app.screen_stack) == 1

            # Switch to Tests tab, open TestOptionsModal, verify live invalid seed error guard.
            await pilot.press("2")
            await pilot.pause()
            await pilot.press("ctrl+o")
            await pilot.pause()
            assert len(app.screen_stack) == 2
            seed_input = app.screen.query_one("#opt-seed", Input)
            seed_input.value = "not-an-int"
            await pilot.pause()
            err_text = str(app.screen.query_one("#modal-error", Static).render())
            assert "integer" in err_text.lower()
            await pilot.press("escape")
            await pilot.pause()
            assert len(app.screen_stack) == 1

            # Switch to Dev & Refs via key 6.
            await pilot.press("6")
            await pilot.pause()
            assert tabs.active == "dev_refs"

    asyncio.run(_run())


def test_pilot_agent_modal_compare_modal_and_estop_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify AgentOptionsModal, CompareOptionsModal, invalid input guards, and exit cleanup."""
    from romarionette.tui.tabs import control as control_mod

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    estop_urls: list[str | None] = []
    orig_run_control = control_mod.run_control_action

    def _spy_control(ws: Path, action: str, **kwargs: object) -> object:
        if action == "estop":
            estop_urls.append(kwargs.get("agent_url"))  # type: ignore[arg-type]
        return orig_run_control(ws, action, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(control_mod, "run_control_action", _spy_control)

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            # 1. Control tab: open AgentOptionsModal via Ctrl+O, test invalid port guard.
            await pilot.press("ctrl+o")
            await pilot.pause()
            assert len(app.screen_stack) == 2
            port_input = app.screen.query_one("#ag-port", Input)
            port_input.value = "99999"
            await pilot.pause()
            err = str(app.screen.query_one("#modal-error", Static).render())
            assert "port" in err.lower()
            await pilot.press("escape")
            await pilot.pause()
            assert len(app.screen_stack) == 1

            # 2. Artifacts tab (empty workspace): open CompareOptionsModal, test invalid rounds.
            await pilot.press("4")
            await pilot.pause()
            await pilot.press("ctrl+o")
            await pilot.pause()
            assert len(app.screen_stack) == 2
            rounds_input = app.screen.query_one("#cmp-rounds", Input)
            rounds_input.value = "0"
            await pilot.pause()
            err = str(app.screen.query_one("#modal-error", Static).render())
            assert "rounds" in err.lower()
            await pilot.press("escape")
            await pilot.pause()
            assert len(app.screen_stack) == 1

            # 3. Trigger E-Stop with no agent running -> passes agent_url=None cleanly.
            await pilot.press("1")
            await pilot.pause()
            await pilot.press("e")
            await pilot.pause(0.3)
            assert estop_urls == [None]

    asyncio.run(_run())
