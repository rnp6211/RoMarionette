"""Headless Textual Pilot tests for the interactive 5-tab Marionette cockpit."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("textual")

from textual.widgets import DataTable, Input, Static, TabbedContent

from romarionette.core.workspace import init_workspace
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
                ("5", "dev_refs"),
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


def test_pilot_viewing_testing_md_skill_does_not_raise_markup_error(tmp_path: Path) -> None:
    from romarionette.core.skills import hydrate_core_skills

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    hydrate_core_skills(tmp_path)

    async def _run() -> None:
        app = build_tui_app(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("5")
            await pilot.pause(0.4)
            tbl = app.query_one("#dev-skills-table", DataTable)
            for idx, skill in enumerate(app._skills):
                if skill.name == "testing.md":
                    tbl.move_cursor(row=idx)
                    tbl.focus()
                    await pilot.press("enter")
                    await pilot.pause()
                    break
            rendered = str(app.query_one("#dev-preview", Static).render())
            assert "Deterministic Testing Skill" in rendered

    asyncio.run(_run())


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
