"""Optional 5-tab Textual cockpit shell with lazy ``textual`` import."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Protocol

from romarionette.tui.tabs import artifacts, control, dev_refs, profiler, tests


class TabViewModel(Protocol):
    """Contract shared by each thin TUI tab view-model module."""

    TAB_ID: str
    TAB_TITLE: str
    DEFAULT_CLI_COMMAND: str

    def build_summary(self, workspace_root: Path) -> str:
        """Render the tab's text summary for ``workspace_root``."""


TABS: tuple[TabViewModel, ...] = (control, tests, profiler, artifacts, dev_refs)

_TAB_BY_ID: dict[str, TabViewModel] = {tab.TAB_ID: tab for tab in TABS}

_COCKPIT_CSS = """
Screen {
    background: #0f172a;
    color: #e2e8f0;
}
.toolbar {
    height: auto;
    padding: 0 1;
    margin: 0 0 1 0;
}
.toolbar Button {
    margin-right: 1;
}
.panel-title {
    color: #38bdf8;
    text-style: bold;
    margin: 1 0 0 1;
}
.spark-box {
    border: round #334155;
    background: #1e293b;
    padding: 0 1;
    margin: 0 1 1 1;
    height: auto;
}
DataTable {
    height: 1fr;
    margin: 0 1;
    border: round #334155;
}
RichLog {
    height: 10;
    margin: 0 1;
    border: round #334155;
    background: #020617;
}
#status-row {
    height: 3;
    background: #1e293b;
    border-top: solid #38bdf8;
    padding: 0 1;
    align: left middle;
}
#cli-mirror-bar {
    width: 1fr;
    color: #7dd3fc;
    text-style: bold;
}
#worker-status {
    width: auto;
    color: #86efac;
    padding-left: 2;
}
#timeline-filter {
    margin: 0 1 1 1;
}
.preview-box {
    border: round #334155;
    background: #020617;
    padding: 0 1;
    margin: 0 1;
    height: 10;
}
"""


def mirror_command(tab_id: str) -> str:
    """Return the equivalent CLI command mirrored in the bottom status bar."""
    return _TAB_BY_ID[tab_id].DEFAULT_CLI_COMMAND


def build_tui_app(workspace_root: Path) -> Any:
    """Lazily import ``textual`` and construct the interactive 5-tab Marionette cockpit app."""
    try:
        from textual.app import App, ComposeResult
        from textual.binding import Binding
        from textual.containers import Horizontal, VerticalScroll
        from textual.widgets import (
            Button,
            DataTable,
            Footer,
            Header,
            Input,
            RichLog,
            Static,
            TabbedContent,
            TabPane,
        )
    except ImportError as exc:
        raise RuntimeError("Install optional dependency: pip install 'romarionette[tui]'") from exc

    class MarionetteCockpitApp(App[None]):
        """Thin 5-tab Textual cockpit delegating all logic to ``romarionette.core``."""

        TITLE = "Marionette Cockpit"
        CSS = _COCKPIT_CSS
        BINDINGS: ClassVar[list[Binding]] = [
            *(
                Binding(str(index), f"select_tab('{tab.TAB_ID}')", tab.TAB_TITLE)
                for index, tab in enumerate(TABS, start=1)
            ),
            Binding("r", "run_action('ready')", "Ready"),
            Binding("s", "run_action('sync')", "Sync"),
            Binding("a", "run_action('audit')", "Audit"),
            Binding("t", "run_action('test_dry')", "Test"),
            Binding("ctrl+r", "refresh_active", "Refresh"),
            Binding("q", "quit", "Quit"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self._workspace_root = workspace_root
            self._current_timeline: list[Any] = []
            self._runs: list[artifacts.ArtifactRunItem] = []
            self._skills: list[dev_refs.SkillItem] = []

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with TabbedContent(initial=TABS[0].TAB_ID):
                with TabPane(control.TAB_TITLE, id=control.TAB_ID):
                    with Horizontal(classes="toolbar"):
                        yield Button("Ready", id="btn-ready", variant="primary")
                        yield Button("Sync", id="btn-sync", variant="success")
                        yield Button("Audit", id="btn-audit", variant="warning")
                        yield Button("Doctor", id="btn-doctor")
                        yield Button("Soft E-Stop", id="btn-estop", variant="error")
                    yield Static("Doctor Checks", classes="panel-title")
                    yield DataTable(id="control-table")
                    yield Static("Action Output", classes="panel-title")
                    yield RichLog(id="control-log", wrap=True, highlight=True)

                with TabPane(tests.TAB_TITLE, id=tests.TAB_ID):
                    with Horizontal(classes="toolbar"):
                        yield Button("Dry-Run Plan", id="btn-test-dry", variant="primary")
                        yield Button("Run --changed", id="btn-test-changed", variant="success")
                        yield Button("Run All", id="btn-test-all", variant="warning")
                    yield Static("Contracts & Coverage", classes="panel-title")
                    yield DataTable(id="tests-table")
                    yield Static("Test Runner Output", classes="panel-title")
                    yield RichLog(id="tests-log", wrap=True, highlight=True)

                with TabPane(profiler.TAB_TITLE, id=profiler.TAB_ID):
                    yield Static("Budgets & Live Sparklines", classes="panel-title")
                    yield Static("", id="profiler-spark", classes="spark-box")
                    yield Static("Node Budgets", classes="panel-title")
                    yield DataTable(id="profiler-table")

                with TabPane(artifacts.TAB_TITLE, id=artifacts.TAB_ID):
                    yield Static("Recorded Runs", classes="panel-title")
                    yield DataTable(id="artifacts-runs-table")
                    yield Input(
                        placeholder="Filter timeline topic or payload...", id="timeline-filter"
                    )
                    yield DataTable(id="artifacts-timeline-table")

                with TabPane(dev_refs.TAB_TITLE, id=dev_refs.TAB_ID):
                    with Horizontal(classes="toolbar"):
                        yield Button(
                            "Refresh Refs & Audit", id="btn-dev-refresh", variant="primary"
                        )
                    yield Static("Audit Violations", classes="panel-title")
                    yield DataTable(id="dev-audit-table")
                    yield Static("Skills", classes="panel-title")
                    yield DataTable(id="dev-skills-table")
                    yield Static("INDEX.md / Skill Preview", classes="panel-title")
                    with VerticalScroll(classes="preview-box"):
                        yield Static("", id="dev-preview")

            with Horizontal(id="status-row"):
                yield Static(f"$ {mirror_command(TABS[0].TAB_ID)}", id="cli-mirror-bar")
                yield Static("Status: Idle", id="worker-status")
            yield Footer()

        def on_mount(self) -> None:
            self._init_tables()
            self._refresh_all()

        def _init_tables(self) -> None:
            self.query_one("#control-table", DataTable).add_columns("Status", "Check", "Detail")
            self.query_one("#tests-table", DataTable).add_columns(
                "Subsystem", "Contract", "Tier", "Priority", "Wave", "Coverage"
            )
            self.query_one("#profiler-table", DataTable).add_columns(
                "Node", "max_rss_mb", "p95_latency_ms", "min_hz"
            )
            self.query_one("#artifacts-runs-table", DataTable).add_columns(
                "Run", "Suite", "Status", "Recording"
            )
            self.query_one("#artifacts-timeline-table", DataTable).add_columns(
                "sim_time", "Topic", "Payload"
            )
            self.query_one("#dev-audit-table", DataTable).add_columns("Location", "Rule", "Message")
            self.query_one("#dev-skills-table", DataTable).add_columns("Skill", "Source", "Path")

        def _refresh_all(self) -> None:
            self._refresh_control()
            self._refresh_tests()
            self._refresh_profiler()
            self._refresh_artifacts()
            self._refresh_dev_refs()

        def _refresh_control(self) -> None:
            snap = control.load_control_snapshot(self._workspace_root)
            self.sub_title = f"{snap.project} [{snap.target_profile}]"
            table = self.query_one("#control-table", DataTable)
            table.clear()
            for chk in snap.checks:
                table.add_row("OK" if chk.ok else "FAIL", chk.name, chk.detail)

        def _refresh_tests(self) -> None:
            snap = tests.load_tests_snapshot(self._workspace_root)
            table = self.query_one("#tests-table", DataTable)
            table.clear()
            for row in snap.rows:
                table.add_row(
                    row.subsystem,
                    row.contract,
                    row.tier,
                    str(row.priority),
                    row.wave,
                    row.coverage_status,
                )

        def _refresh_profiler(self) -> None:
            snap = profiler.load_profiler_snapshot(self._workspace_root)
            live = (
                f" | live RSS={snap.live_rss_mb:.1f}MB CPU={snap.live_cpu_pct:.1f}%"
                if snap.live_rss_mb is not None and snap.live_cpu_pct is not None
                else ""
            )
            spark_text = (
                f"min_rtf={snap.min_rtf}  max_rss_growth={snap.max_rss_growth}  "
                f"max_idle_cpu={snap.max_idle_cpu}{live}\n"
                f"RTF: {snap.rtf_sparkline or '(no samples yet)'}\n"
                f"RSS: {snap.rss_sparkline or '(no samples yet)'}"
            )
            self.query_one("#profiler-spark", Static).update(spark_text)
            table = self.query_one("#profiler-table", DataTable)
            table.clear()
            for row in snap.node_rows:
                table.add_row(row.node, row.max_rss_mb, row.p95_latency_ms, row.min_hz)

        def _refresh_artifacts(self) -> None:
            self._runs = artifacts.list_artifact_runs(self._workspace_root)
            table = self.query_one("#artifacts-runs-table", DataTable)
            table.clear()
            for item in self._runs:
                status = (
                    "PASS" if item.passed is True else ("FAIL" if item.passed is False else "?")
                )
                table.add_row(item.name, item.suite, status, "yes" if item.has_recording else "no")
            if self._runs:
                detail = artifacts.load_artifact_detail(self._runs[0].path)
                self._current_timeline = detail.timeline
                self._render_timeline(self.query_one("#timeline-filter", Input).value)
            else:
                self._current_timeline = []
                self.query_one("#artifacts-timeline-table", DataTable).clear()

        def _render_timeline(self, query: str) -> None:
            table = self.query_one("#artifacts-timeline-table", DataTable)
            table.clear()
            for ev in artifacts.filter_timeline_events(self._current_timeline, query=query):
                table.add_row(f"{ev.sim_time:.3f}", ev.topic, str(ev.payload))

        def _refresh_dev_refs(self) -> None:
            snap = dev_refs.load_dev_refs_snapshot(self._workspace_root, include_audit=True)
            audit_table = self.query_one("#dev-audit-table", DataTable)
            audit_table.clear()
            for row in snap.violations:
                audit_table.add_row(row.location, row.rule, row.message)
            self._skills = snap.skills
            skills_table = self.query_one("#dev-skills-table", DataTable)
            skills_table.clear()
            for skill in snap.skills:
                skills_table.add_row(skill.name, skill.source, str(skill.path))
            self.query_one("#dev-preview", Static).update(snap.refs_index_text)

        def action_select_tab(self, tab_id: str) -> None:
            self.query_one(TabbedContent).active = tab_id
            self._set_mirror_bar(mirror_command(tab_id))

        def action_refresh_active(self) -> None:
            self._refresh_all()
            self._set_worker_status("Status: Refreshed")

        def action_run_action(self, action_name: str) -> None:
            self._set_worker_status(f"RUNNING: {action_name}")
            self.run_worker(
                lambda: self._execute_action_bg(action_name),
                thread=True,
                exclusive=True,
                group="cockpit-action",
            )

        def _execute_action_bg(self, action_name: str) -> None:
            if action_name in {"ready", "sync", "audit", "doctor", "estop"}:
                result = control.run_control_action(self._workspace_root, action_name)
                log_id = "#control-log"
            elif action_name == "test_dry":
                result = tests.run_tests_action(self._workspace_root, dry_run=True)
                log_id = "#tests-log"
            elif action_name == "test_changed":
                result = tests.run_tests_action(self._workspace_root, changed=True)
                log_id = "#tests-log"
            else:
                result = tests.run_tests_action(self._workspace_root)
                log_id = "#tests-log"

            def _apply() -> None:
                self._set_mirror_bar(result.cli_command)
                log_widget = self.query_one(log_id, RichLog)
                log_widget.write(f"=== {result.title} ({'OK' if result.ok else 'FAIL'}) ===")
                log_widget.write(result.output)
                self._set_worker_status(f"Status: {result.title} {'OK' if result.ok else 'FAIL'}")
                self._refresh_all()

            self.call_from_thread(_apply)

        def on_button_pressed(self, event: Button.Pressed) -> None:
            bid = event.button.id
            mapping = {
                "btn-ready": "ready",
                "btn-sync": "sync",
                "btn-audit": "audit",
                "btn-doctor": "doctor",
                "btn-estop": "estop",
                "btn-test-dry": "test_dry",
                "btn-test-changed": "test_changed",
                "btn-test-all": "test_all",
            }
            if bid in mapping:
                self.action_run_action(mapping[bid])
            elif bid == "btn-dev-refresh":
                self._refresh_dev_refs()

        def on_input_changed(self, event: Input.Changed) -> None:
            if event.input.id == "timeline-filter":
                self._render_timeline(event.value)

        def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
            pane_id = event.pane.id
            if pane_id is not None and pane_id in _TAB_BY_ID:
                self._set_mirror_bar(mirror_command(pane_id))

        def _set_mirror_bar(self, command: str) -> None:
            self.query_one("#cli-mirror-bar", Static).update(f"$ {command}")

        def _set_worker_status(self, text: str) -> None:
            self.query_one("#worker-status", Static).update(text)

    return MarionetteCockpitApp()


def launch_tui(workspace_root: Path) -> None:
    """Lazily import ``textual`` and launch the 5-tab Marionette cockpit."""
    build_tui_app(workspace_root).run()


__all__ = ["TABS", "TabViewModel", "build_tui_app", "launch_tui", "mirror_command"]
