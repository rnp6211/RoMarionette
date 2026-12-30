"""Client (PWA) 4-tab Textual cockpit application."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from romarionette.tui import client_tabs
from romarionette.tui.app import (
    _CLIENT_CLI_BY_ID,
    CLIENT_TAB_IDS,
    _cmd_button,
    _status_badge,
)
from romarionette.tui.tabs import dev_refs
from romarionette.tui.theme import build_cockpit_css

_CLIENT_ACTION_META: dict[str, tuple[str, str]] = {
    "ready": ("Ready", "romarionette ready"),
    "sync": ("Sync TS", "romarionette sync"),
    "doctor": ("Doctor", "romarionette doctor"),
    "refs_sync": ("Refs Sync", "romarionette refs sync"),
    "skills_sync": ("Sync Skills", "romarionette skills sync"),
    "skills_check": ("Skills Check", "romarionette skills check"),
}

_CLIENT_HELP_TEXT = (
    "Navigation\n"
    "  1-4         Switch tabs (Control, Endpoints, TS & Dist, Dev & Skills)\n"
    "  [ / ]       Previous / next tab\n"
    "  Tab/Sh+Tab  Cycle panels within active tab\n"
    "  b           Focus active tab's toolbar buttons\n"
    "  h/l, <-/->  Move across toolbar buttons\n"
    "  j, Up/Dn    Move table row or scroll preview\n"
    "  Enter       Activate button or preview TS/Skill file\n\n"
    "Actions\n"
    "  r  Ready    s  Sync TS  d  Doctor   p  Probe /health  k  Sync Skills\n"
    "  Ctrl+R      Refresh active tab      ?  Help     q  Quit"
)


def _build_client_app(workspace_root: Path) -> Any:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen
    from textual.widgets import (
        Button,
        DataTable,
        Footer,
        Header,
        RichLog,
        Static,
        TabbedContent,
        TabPane,
    )

    class ClientHelpScreen(ModalScreen[None]):
        BINDINGS: ClassVar[list[Binding]] = [
            Binding("escape", "dismiss", "Close"),
            Binding("?", "dismiss", "Close"),
            Binding("q", "dismiss", "Close"),
        ]

        def compose(self) -> ComposeResult:
            with Vertical(id="help-dialog"):
                yield Static("Marionette Client Cockpit — Controls & Keys", id="help-title")
                yield Static(_CLIENT_HELP_TEXT)
                yield _cmd_button("Close [Esc]", button_id="btn-close-help")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "btn-close-help":
                self.dismiss()

    _FOCUS_RING: dict[str, tuple[str, ...]] = {
        "client_control": ("#btn-c-ready", "#c-control-table", "#c-control-log"),
        "client_endpoints": ("#btn-c-probe", "#c-endpoints-table"),
        "client_generated": ("#c-gen-table", "#c-gen-preview-scroll"),
        "client_dev": ("#c-skills-table", "#c-skill-preview-scroll"),
    }
    _TOOLBAR_BUTTONS: dict[str, tuple[str, ...]] = {
        "client_control": (
            "#btn-c-ready",
            "#btn-c-sync",
            "#btn-c-doctor",
            "#btn-c-skills-sync",
            "#btn-c-help",
        ),
        "client_endpoints": ("#btn-c-probe",),
    }
    _PRIMARY_TABLE: dict[str, str] = {
        "client_control": "#c-control-table",
        "client_endpoints": "#c-endpoints-table",
        "client_generated": "#c-gen-table",
        "client_dev": "#c-skills-table",
    }

    class MarionetteClientCockpitApp(App[None]):
        """Dedicated 4-tab cockpit for Marionette Client (PWA) workspaces."""

        TITLE = "Marionette Client Cockpit"
        CSS = build_cockpit_css("client")
        BINDINGS: ClassVar[list[Binding]] = [
            *(
                Binding(str(i), f"select_tab('{tid}')", title)
                for i, (tid, title, _cmd) in enumerate(client_tabs.CLIENT_TAB_META, start=1)
            ),
            Binding("[", "prev_tab", "Prev Tab", show=False),
            Binding("]", "next_tab", "Next Tab", show=False),
            Binding("tab", "next_panel", "Next Panel", show=False, priority=True),
            Binding("shift+tab", "prev_panel", "Prev Panel", show=False, priority=True),
            Binding("b", "focus_toolbar", "Toolbar", show=False),
            Binding("h", "toolbar_prev", "Btn Prev", show=False),
            Binding("l", "toolbar_next", "Btn Next", show=False),
            Binding("left", "toolbar_prev", "Btn Prev", show=False),
            Binding("right", "toolbar_next", "Btn Next", show=False),
            Binding("j", "cursor_down", "Down", show=False),
            Binding("down", "toolbar_down", "Table", show=False),
            Binding("r", "run_action('ready')", "Ready"),
            Binding("s", "run_action('sync')", "Sync TS"),
            Binding("d", "run_action('doctor')", "Doctor", show=False),
            Binding("k", "run_action('skills_sync')", "Skills", show=False),
            Binding("p", "probe_endpoints", "Probe"),
            Binding("ctrl+r", "refresh_active", "Refresh"),
            Binding("?", "toggle_help", "Help"),
            Binding("q", "quit", "Quit"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self._workspace_root = workspace_root
            self._gen_files: list[tuple[str, Path]] = []
            self._skills: list[dev_refs.SkillItem] = []

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with TabbedContent(initial=CLIENT_TAB_IDS[0]):
                with TabPane("Control", id="client_control"):
                    yield Static(
                        "Client contract health  •  [r] Ready  [s] Sync TS  [?] Help",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[r] Ready", button_id="btn-c-ready")
                        yield _cmd_button("[s] Sync TS", button_id="btn-c-sync")
                        yield _cmd_button("[d] Doctor", button_id="btn-c-doctor")
                        yield _cmd_button("[k] Sync Skills", button_id="btn-c-skills-sync")
                        yield _cmd_button("[?] Help", button_id="btn-c-help")
                    yield Static("Client Doctor Checks", classes="panel-title")
                    yield DataTable(id="c-control-table", cursor_type="row")
                    yield Static("Action Output", classes="panel-title")
                    yield RichLog(id="c-control-log", wrap=True, highlight=True)

                with TabPane("Endpoints", id="client_endpoints"):
                    yield Static(
                        "Configured sim/field agents  •  [p] Probe /health",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[p] Probe /health", button_id="btn-c-probe")
                    yield Static(
                        "Idle — press [p] Probe /health to check configured agents.",
                        id="c-endpoints-activity",
                        classes="tab-hint",
                    )
                    yield DataTable(id="c-endpoints-table", cursor_type="row")

                with TabPane("TS & Dist", id="client_generated"):
                    yield Static(
                        "Generated TypeScript & built PWA files  •  Enter Preview",
                        classes="tab-hint",
                    )
                    yield DataTable(id="c-gen-table", cursor_type="row")
                    yield Static("File Preview", classes="panel-title")
                    with VerticalScroll(id="c-gen-preview-scroll", classes="preview-box"):
                        yield Static(
                            "Select a file to preview.",
                            id="c-gen-preview",
                            markup=False,
                        )

                with TabPane("Dev & Skills", id="client_dev"):
                    yield Static(
                        "Client refs, skills & guidelines  •  Enter Preview",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("Refs Sync", button_id="btn-c-refs-sync")
                        yield _cmd_button("Skills Check", button_id="btn-c-skills-check")
                        yield _cmd_button("INDEX.md", button_id="btn-c-show-index")
                    yield DataTable(id="c-skills-table", cursor_type="row")
                    yield Static("Skill Preview", classes="panel-title")
                    with VerticalScroll(id="c-skill-preview-scroll", classes="preview-box"):
                        yield Static(
                            "Select a skill to preview.",
                            id="c-skill-preview",
                            markup=False,
                        )

            with Horizontal(id="status-row"):
                yield Static(f"$ {_CLIENT_CLI_BY_ID[CLIENT_TAB_IDS[0]]}", id="cli-mirror-bar")
                yield Static("Status: Ready", id="worker-status")
            yield Footer()

        def on_mount(self) -> None:
            self.query_one("#c-control-table", DataTable).add_columns("Status", "Check", "Detail")
            self.query_one("#c-endpoints-table", DataTable).add_columns(
                "Group", "URL", "Status", "Detail"
            )
            self.query_one("#c-gen-table", DataTable).add_columns("Kind", "Path")
            self.query_one("#c-skills-table", DataTable).add_columns(
                "Skill", "Source", ".agents", ".claude"
            )
            self._refresh_control()
            self._refresh_endpoints()
            self._refresh_gen()
            self._refresh_skills()
            self._focus_active_table("client_control")

        def _refresh_control(self) -> None:
            snap = client_tabs.load_client_control_snapshot(self._workspace_root)
            self.sub_title = (
                f"client → {snap.resolved_project} ({'FRESH' if snap.ts_fresh else 'STALE'})"
            )
            table = self.query_one("#c-control-table", DataTable)
            table.clear()
            for chk in snap.checks:
                table.add_row(_status_badge("OK" if chk.ok else "FAIL"), chk.name, chk.detail)

        def _refresh_endpoints(self, rows: list[client_tabs.EndpointRow] | None = None) -> None:
            data = (
                rows
                if rows is not None
                else client_tabs.list_configured_endpoints(self._workspace_root)
            )
            table = self.query_one("#c-endpoints-table", DataTable)
            table.clear()
            for row in data:
                table.add_row(row.group, row.url, _status_badge(row.status), row.detail)

        def _refresh_gen(self) -> None:
            self._gen_files = client_tabs.list_client_generated_files(self._workspace_root)
            table = self.query_one("#c-gen-table", DataTable)
            table.clear()
            for kind, path in self._gen_files:
                table.add_row(kind, str(path))

        def _refresh_skills(self) -> None:
            self._skills = client_tabs.list_client_skills(self._workspace_root)
            table = self.query_one("#c-skills-table", DataTable)
            table.clear()
            for skill in self._skills:
                table.add_row(
                    skill.slug,
                    skill.source,
                    "✓" if skill.agents_present else "✗",
                    "✓" if skill.claude_present else "✗",
                )

        def _active_tab_id(self) -> str:
            return str(self.query_one(TabbedContent).active or CLIENT_TAB_IDS[0])

        def _focus_active_table(self, tab_id: str) -> None:
            selector = _PRIMARY_TABLE.get(tab_id)
            if selector is not None:
                self.query_one(selector, DataTable).focus()

        def action_select_tab(self, tab_id: str) -> None:
            self.query_one(TabbedContent).active = tab_id
            self._set_mirror_bar(_CLIENT_CLI_BY_ID[tab_id])
            self._focus_active_table(tab_id)

        def action_prev_tab(self) -> None:
            cur = str(self.query_one(TabbedContent).active or CLIENT_TAB_IDS[0])
            idx = CLIENT_TAB_IDS.index(cur) if cur in CLIENT_TAB_IDS else 0
            self.action_select_tab(CLIENT_TAB_IDS[(idx - 1) % len(CLIENT_TAB_IDS)])

        def action_next_tab(self) -> None:
            cur = str(self.query_one(TabbedContent).active or CLIENT_TAB_IDS[0])
            idx = CLIENT_TAB_IDS.index(cur) if cur in CLIENT_TAB_IDS else 0
            self.action_select_tab(CLIENT_TAB_IDS[(idx + 1) % len(CLIENT_TAB_IDS)])

        def action_cursor_down(self) -> None:
            if isinstance(self.focused, DataTable):
                self.focused.action_cursor_down()
            elif isinstance(self.focused, Button):
                self._focus_active_table(self._active_tab_id())
            elif hasattr(self.focused, "scroll_down"):
                self.focused.scroll_down(animate=False)

        def action_cursor_up(self) -> None:
            if isinstance(self.focused, DataTable):
                self.focused.action_cursor_up()
            elif hasattr(self.focused, "scroll_up"):
                self.focused.scroll_up(animate=False)

        def action_next_panel(self) -> None:
            ring = _FOCUS_RING.get(self._active_tab_id(), ())
            if not ring:
                return
            toolbar = _TOOLBAR_BUTTONS.get(self._active_tab_id(), ())
            cur_id = f"#{self.focused.id}" if self.focused is not None and self.focused.id else ""
            if cur_id in toolbar:
                cur_id = ring[0]
            idx = ring.index(cur_id) if cur_id in ring else -1
            self.query_one(ring[(idx + 1) % len(ring)]).focus()

        def action_prev_panel(self) -> None:
            ring = _FOCUS_RING.get(self._active_tab_id(), ())
            if not ring:
                return
            toolbar = _TOOLBAR_BUTTONS.get(self._active_tab_id(), ())
            cur_id = f"#{self.focused.id}" if self.focused is not None and self.focused.id else ""
            if cur_id in toolbar:
                cur_id = ring[0]
            idx = ring.index(cur_id) if cur_id in ring else 0
            self.query_one(ring[(idx - 1) % len(ring)]).focus()

        def action_focus_toolbar(self) -> None:
            toolbar = _TOOLBAR_BUTTONS.get(self._active_tab_id(), ())
            if toolbar:
                self.query_one(toolbar[0], Button).focus()

        def action_toolbar_next(self) -> None:
            toolbar = _TOOLBAR_BUTTONS.get(self._active_tab_id(), ())
            cur_id = f"#{self.focused.id}" if self.focused is not None and self.focused.id else ""
            if cur_id in toolbar:
                idx = toolbar.index(cur_id)
                self.query_one(toolbar[(idx + 1) % len(toolbar)], Button).focus()

        def action_toolbar_prev(self) -> None:
            toolbar = _TOOLBAR_BUTTONS.get(self._active_tab_id(), ())
            cur_id = f"#{self.focused.id}" if self.focused is not None and self.focused.id else ""
            if cur_id in toolbar:
                idx = toolbar.index(cur_id)
                self.query_one(toolbar[(idx - 1) % len(toolbar)], Button).focus()

        def action_toolbar_down(self) -> None:
            if isinstance(self.focused, Button):
                self._focus_active_table(self._active_tab_id())

        def action_toggle_help(self) -> None:
            self.push_screen(ClientHelpScreen())

        def action_refresh_active(self) -> None:
            self._refresh_control()
            self._refresh_gen()
            self._refresh_skills()

        def action_run_action(self, action_name: str) -> None:
            title, cli_cmd = _CLIENT_ACTION_META.get(
                action_name, (action_name, f"romarionette {action_name}")
            )
            self._set_mirror_bar(cli_cmd)
            self._set_worker_status(f"[bold yellow]⠋ Running {title}...[/]")
            self.query_one("#c-control-log", RichLog).write(f"▶ Starting {title} ($ {cli_cmd})...")
            self.run_worker(
                lambda: self._run_action_bg(action_name),
                thread=True,
                exclusive=True,
                group="client-action",
            )

        def _run_action_bg(self, action_name: str) -> None:
            result = client_tabs.run_client_action(self._workspace_root, action_name)

            def _apply() -> None:
                self._set_mirror_bar(result.cli_command)
                log_widget = self.query_one("#c-control-log", RichLog)
                log_widget.write(
                    f"=== {'✓' if result.ok else '✗'} {result.title} "
                    f"({'OK' if result.ok else 'FAIL'}) ==="
                )
                log_widget.write(result.output)
                self._refresh_control()
                self._refresh_gen()
                self._refresh_skills()
                self._set_worker_status(
                    f"[bold green]✓ {result.title} OK[/]"
                    if result.ok
                    else f"[bold red]✗ {result.title} FAIL[/]"
                )
                self.notify(
                    f"{result.title} {'OK' if result.ok else 'FAILED'}",
                    title=result.title,
                    severity="information" if result.ok else "error",
                )

            self.call_from_thread(_apply)

        def action_probe_endpoints(self) -> None:
            self._set_worker_status("[bold yellow]⠋ Probing /health...[/]")
            self.query_one("#c-endpoints-activity", Static).update(
                "▶ Probing configured endpoints (/health)..."
            )
            self.run_worker(
                lambda: self.call_from_thread(
                    self._apply_probe,
                    client_tabs.probe_all_endpoints(self._workspace_root),
                ),
                thread=True,
                exclusive=True,
                group="client-probe",
            )

        def _apply_probe(self, rows: list[client_tabs.EndpointRow]) -> None:
            self._refresh_endpoints(rows)
            online = sum(1 for r in rows if r.status == "ONLINE")
            msg = f"✓ Probed {len(rows)} endpoint(s) — {online} ONLINE"
            self.query_one("#c-endpoints-activity", Static).update(msg)
            self._set_worker_status(f"[bold green]{msg}[/]")
            self.notify(msg, title="Endpoint Probe")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            bid = event.button.id
            if bid == "btn-c-ready":
                self.action_run_action("ready")
            elif bid == "btn-c-sync":
                self.action_run_action("sync")
            elif bid == "btn-c-doctor":
                self.action_run_action("doctor")
            elif bid == "btn-c-skills-sync":
                self.action_run_action("skills_sync")
            elif bid == "btn-c-refs-sync":
                self.action_run_action("refs_sync")
            elif bid == "btn-c-skills-check":
                self.action_run_action("skills_check")
            elif bid == "btn-c-show-index":
                index_path = self._workspace_root / ".marionette" / "refs" / "INDEX.md"
                self.query_one("#c-skill-preview", Static).update(
                    client_tabs.read_text_preview(index_path, max_lines=160)
                )
            elif bid == "btn-c-probe":
                self.action_probe_endpoints()
            elif bid == "btn-c-help":
                self.action_toggle_help()

        def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
            tid = event.data_table.id
            if tid == "c-gen-table" and 0 <= event.cursor_row < len(self._gen_files):
                preview = client_tabs.read_text_preview(self._gen_files[event.cursor_row][1])
                self.query_one("#c-gen-preview", Static).update(preview)
            elif tid == "c-skills-table" and 0 <= event.cursor_row < len(self._skills):
                preview = client_tabs.read_text_preview(self._skills[event.cursor_row].path)
                self.query_one("#c-skill-preview", Static).update(preview)

        def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
            pane_id = event.pane.id
            if pane_id is not None and pane_id in _CLIENT_CLI_BY_ID:
                self._set_mirror_bar(_CLIENT_CLI_BY_ID[pane_id])

        def _set_mirror_bar(self, command: str) -> None:
            self.query_one("#cli-mirror-bar", Static).update(f"$ {command}")

        def _set_worker_status(self, text: str) -> None:
            self.query_one("#worker-status", Static).update(text)

    return MarionetteClientCockpitApp()
