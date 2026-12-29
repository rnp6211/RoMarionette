"""Optional dual Robot/Client Textual cockpit shell with lazy ``textual`` import."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Protocol

from romarionette.core.workspace import detect_workspace_role
from romarionette.tui import client_tabs
from romarionette.tui.tabs import artifacts, control, dev_refs, profiler, tests
from romarionette.tui.theme import build_cockpit_css


class TabViewModel(Protocol):
    """Contract shared by each thin TUI tab view-model module."""

    TAB_ID: str
    TAB_TITLE: str
    DEFAULT_CLI_COMMAND: str

    def build_summary(self, workspace_root: Path) -> str:
        """Render the tab's text summary for ``workspace_root``."""


TABS: tuple[TabViewModel, ...] = (control, tests, profiler, artifacts, dev_refs)
_TAB_BY_ID: dict[str, TabViewModel] = {tab.TAB_ID: tab for tab in TABS}
_TAB_IDS: tuple[str, ...] = tuple(tab.TAB_ID for tab in TABS)

CLIENT_TAB_IDS: tuple[str, ...] = tuple(item[0] for item in client_tabs.CLIENT_TAB_META)
_CLIENT_CLI_BY_ID: dict[str, str] = {item[0]: item[2] for item in client_tabs.CLIENT_TAB_META}

_COCKPIT_CSS = """
Screen {
    background: #0f172a;
    color: #e2e8f0;
}
.tab-hint {
    background: #1e293b;
    color: #94a3b8;
    padding: 0 1;
    margin: 0 0 1 0;
    height: 1;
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
    margin: 0 0 0 1;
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
    height: 9;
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
    margin: 0 1;
}
.preview-box {
    border: round #334155;
    background: #020617;
    padding: 0 1;
    margin: 0 1;
    height: 9;
}
HelpScreen {
    align: center middle;
    background: rgba(2, 6, 23, 0.85);
}
#help-dialog {
    width: 68;
    height: auto;
    border: round #38bdf8;
    background: #0f172a;
    padding: 1 2;
}
#help-title {
    color: #38bdf8;
    text-style: bold;
    margin-bottom: 1;
}
"""

_ROBOT_HELP_TEXT = (
    "Navigation\n"
    "  1-5         Switch tabs (Control, Tests, Profiler, Artifacts, Dev & Refs)\n"
    "  [ / ]       Previous / next tab\n"
    "  Tab/Sh+Tab  Cycle panels within active tab (never stuck in header)\n"
    "  b           Focus active tab's toolbar buttons\n"
    "  h/l, <-/->  Move across toolbar buttons\n"
    "  j, Up/Dn    Move table row or scroll focused log/preview\n"
    "  /           Focus timeline filter (Artifacts tab)\n"
    "  Esc         Return focus from input to table\n"
    "  Enter / o   Activate button, inspect Artifact/Skill, or open Violation\n\n"
    "Actions\n"
    "  r  Ready    s  Sync     a  Audit    d  Doctor   e  Soft E-Stop\n"
    "  t  Dry-Run  c  Coverage m  --changed x Run All  n  Sample Now\n"
    "  v  Render   p  Compare  g  Auto-Ref f  RefsSync k  SyncSkills\n"
    "  i  INDEX.md ?  Help     q  Quit"
)

_SPINNER_FRAMES: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

_ROBOT_ACTION_META: dict[str, tuple[str, str]] = {
    "ready": ("Ready", "romarionette ready"),
    "sync": ("Sync", "romarionette sync"),
    "audit": ("Audit", "romarionette audit"),
    "doctor": ("Doctor", "romarionette doctor"),
    "estop": ("Soft E-Stop", "romarionette estop"),
    "coverage": ("Coverage", "romarionette coverage"),
    "refs_sync": ("Refs Sync", "romarionette refs sync"),
    "skills_sync": ("Sync Skills", "romarionette skills sync"),
    "test_dry": ("Test Dry-Run", "romarionette test --dry-run"),
    "test_changed": ("Test --changed", "romarionette test --changed"),
    "test_all": ("Test All", "romarionette test"),
}

_CLIENT_ACTION_META: dict[str, tuple[str, str]] = {
    "ready": ("Ready", "romarionette ready"),
    "sync": ("Sync TS", "romarionette sync"),
    "doctor": ("Doctor", "romarionette doctor"),
    "skills_sync": ("Sync Skills", "romarionette skills sync"),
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


def mirror_command(tab_id: str) -> str:
    """Return the equivalent CLI command mirrored in the bottom status bar."""
    return _TAB_BY_ID[tab_id].DEFAULT_CLI_COMMAND


def _status_badge(label: str) -> str:
    if label in {"OK", "COVERED", "PASS", "ONLINE", "FRESH"}:
        return f"[bold green]{label}[/]"
    if label in {"FAIL", "MISSING", "OFFLINE", "STALE"}:
        return f"[bold red]{label}[/]"
    if label in {"OVER-TIERED", "UNCHECKED"}:
        return f"[bold yellow]{label}[/]"
    return label


def _cmd_button(label: str, *, button_id: str, danger: bool = False) -> Any:
    """Create a flat Marionette button with plain text so ``[r]``/``[s]`` aren't parsed as markup."""
    from rich.text import Text
    from textual.widgets import Button

    classes = "cmd-btn cmd-btn-danger" if danger else "cmd-btn"
    return Button(Text(label), id=button_id, classes=classes)


def _build_robot_app(workspace_root: Path) -> Any:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.screen import ModalScreen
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

    class HelpScreen(ModalScreen[None]):
        BINDINGS: ClassVar[list[Binding]] = [
            Binding("escape", "dismiss", "Close"),
            Binding("?", "dismiss", "Close"),
            Binding("q", "dismiss", "Close"),
        ]

        def compose(self) -> ComposeResult:
            with Vertical(id="help-dialog"):
                yield Static("Marionette Robot Cockpit — Controls & Keys", id="help-title")
                yield Static(_ROBOT_HELP_TEXT)
                yield Button("Close [Esc]", id="btn-close-help", classes="cmd-btn")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "btn-close-help":
                self.dismiss()

    _PRIMARY_TABLE: dict[str, str] = {
        "control": "#control-table",
        "tests": "#tests-table",
        "profiler": "#profiler-table",
        "artifacts": "#artifacts-runs-table",
        "dev_refs": "#dev-audit-table",
    }

    _FOCUS_RING: dict[str, tuple[str, ...]] = {
        "control": ("#btn-ready", "#control-table", "#control-log"),
        "tests": ("#btn-test-dry", "#tests-table", "#tests-log"),
        "profiler": ("#btn-prof-sample", "#profiler-table"),
        "artifacts": (
            "#btn-artifact-render",
            "#artifacts-runs-table",
            "#timeline-filter",
            "#artifacts-timeline-table",
            "#artifact-preview-scroll",
        ),
        "dev_refs": (
            "#btn-refs-sync",
            "#dev-audit-table",
            "#dev-skills-table",
            "#dev-preview-scroll",
        ),
    }
    _TOOLBAR_BUTTONS: dict[str, tuple[str, ...]] = {
        "control": (
            "#btn-ready",
            "#btn-sync",
            "#btn-audit",
            "#btn-doctor",
            "#btn-estop",
            "#btn-skills-sync",
            "#btn-help",
        ),
        "tests": ("#btn-test-dry", "#btn-coverage", "#btn-test-changed", "#btn-test-all"),
        "profiler": ("#btn-prof-sample", "#btn-prof-auto"),
        "artifacts": ("#btn-artifact-render", "#btn-artifact-compare"),
        "dev_refs": ("#btn-refs-sync", "#btn-show-index", "#btn-dev-refresh"),
    }

    class MarionetteCockpitApp(App[None]):
        """Snappy 5-tab Robot cockpit with lazy background workers and 100% keyboard nav."""

        TITLE = "Marionette Robot Cockpit"
        CSS = build_cockpit_css("robot")
        BINDINGS: ClassVar[list[Binding]] = [
            *(
                Binding(str(index), f"select_tab('{tab.TAB_ID}')", tab.TAB_TITLE)
                for index, tab in enumerate(TABS, start=1)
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
            Binding("/", "focus_filter", "Filter", show=False),
            Binding("escape", "blur_input", "Back", show=False),
            Binding("r", "run_action('ready')", "Ready"),
            Binding("s", "run_action('sync')", "Sync"),
            Binding("a", "run_action('audit')", "Audit"),
            Binding("d", "run_action('doctor')", "Doctor", show=False),
            Binding("e", "run_action('estop')", "E-Stop", show=False),
            Binding("c", "run_action('coverage')", "Coverage"),
            Binding("t", "run_action('test_dry')", "Test"),
            Binding("m", "run_action('test_changed')", "--changed", show=False),
            Binding("x", "run_action('test_all')", "Run All", show=False),
            Binding("n", "refresh_active", "Sample", show=False),
            Binding("v", "artifact_render", "Render", show=False),
            Binding("p", "artifact_compare", "Compare", show=False),
            Binding("f", "run_action('refs_sync')", "Refs", show=False),
            Binding("k", "run_action('skills_sync')", "Skills", show=False),
            Binding("i", "show_index", "INDEX", show=False),
            Binding("o", "open_audit_violation", "Open", show=False),
            Binding("g", "toggle_auto_refresh", "Auto", show=False),
            Binding("ctrl+r", "refresh_active", "Refresh"),
            Binding("?", "toggle_help", "Help"),
            Binding("q", "quit", "Quit"),
        ]

        def __init__(self) -> None:
            super().__init__()
            self._workspace_root = workspace_root
            self._current_timeline: list[Any] = []
            self._runs: list[artifacts.ArtifactRunItem] = []
            self._skills: list[dev_refs.SkillItem] = []
            self._violations: list[dev_refs.AuditRow] = []
            self._refs_index_text: str = ""
            self._loaded_tabs: set[str] = set()
            self._dirty_tabs: set[str] = set(_TAB_IDS)
            self._auto_enabled: bool = False
            self._auto_timer: Any = None
            self._spinner_timer: Any = None
            self._spinner_idx: int = 0
            self._active_task_label: str | None = None
            self._active_task_started: float = 0.0

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            with TabbedContent(initial=TABS[0].TAB_ID):
                with TabPane(control.TAB_TITLE, id=control.TAB_ID):
                    yield Static(
                        "Workspace health & actions  •  [r] Ready  [s] Sync  [a] Audit  [?] Help",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[r] Ready", button_id="btn-ready")
                        yield _cmd_button("[s] Sync", button_id="btn-sync")
                        yield _cmd_button("[a] Audit", button_id="btn-audit")
                        yield _cmd_button("[d] Doctor", button_id="btn-doctor")
                        yield _cmd_button("[e] E-Stop", button_id="btn-estop", danger=True)
                        yield _cmd_button("[k] Sync Skills", button_id="btn-skills-sync")
                        yield _cmd_button("[?] Help", button_id="btn-help")
                    yield Static("Doctor Checks", classes="panel-title")
                    yield DataTable(id="control-table", cursor_type="row")
                    yield Static("Action Output", classes="panel-title")
                    yield RichLog(id="control-log", wrap=True, highlight=True)

                with TabPane(tests.TAB_TITLE, id=tests.TAB_ID):
                    yield Static(
                        "Deterministic wave plan & @covers badges  •  [t] Dry-Run  [c] Coverage",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[t] Dry-Run", button_id="btn-test-dry")
                        yield _cmd_button("[c] Coverage", button_id="btn-coverage")
                        yield _cmd_button("[m] --changed", button_id="btn-test-changed")
                        yield _cmd_button("[x] Run All", button_id="btn-test-all")
                    yield Static("Contracts & Coverage", classes="panel-title")
                    yield DataTable(id="tests-table", cursor_type="row")
                    yield Static("Test Runner Output", classes="panel-title")
                    yield RichLog(id="tests-log", wrap=True, highlight=True)

                with TabPane(profiler.TAB_TITLE, id=profiler.TAB_ID):
                    yield Static(
                        "Performance budgets & sparklines  •  [g] Auto-Refresh  [Ctrl+R] Sample",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[n] Sample Now", button_id="btn-prof-sample")
                        yield _cmd_button("[g] Auto: OFF", button_id="btn-prof-auto")
                    yield Static(
                        "Idle — press [n] Sample Now or [g] Auto-Refresh (2s).",
                        id="profiler-activity",
                        classes="tab-hint",
                    )
                    yield Static("Budgets & Live Sparklines", classes="panel-title")
                    yield Static(
                        "Loading profiler snapshot...", id="profiler-spark", classes="spark-box"
                    )
                    yield Static("Node Budgets", classes="panel-title")
                    yield DataTable(id="profiler-table", cursor_type="row")

                with TabPane(artifacts.TAB_TITLE, id=artifacts.TAB_ID):
                    yield Static(
                        "Run bundles & timeline  •  [v] Render  [p] Compare  Enter Inspect  / Filter  Esc Back",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[v] Render Evidence", button_id="btn-artifact-render")
                        yield _cmd_button("[p] Compare Latest 2", button_id="btn-artifact-compare")
                    yield Static("Recorded Runs", classes="panel-title")
                    yield DataTable(id="artifacts-runs-table", cursor_type="row")
                    yield Input(
                        placeholder="[/] Filter timeline topic or payload (Esc to return)...",
                        id="timeline-filter",
                    )
                    yield DataTable(id="artifacts-timeline-table", cursor_type="row")
                    yield Static("Perception / Summary", classes="panel-title")
                    with VerticalScroll(id="artifact-preview-scroll", classes="preview-box"):
                        yield Static(
                            "Select a run to inspect summary.json.",
                            id="artifact-preview",
                            markup=False,
                        )

                with TabPane(dev_refs.TAB_TITLE, id=dev_refs.TAB_ID):
                    yield Static(
                        "Audit violations, refs & skills  •  [f] Refs Sync  [i] INDEX  Enter/o Open",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[f] Refs Sync", button_id="btn-refs-sync")
                        yield _cmd_button("[i] INDEX.md", button_id="btn-show-index")
                        yield _cmd_button("[Ctrl+R] Audit", button_id="btn-dev-refresh")
                    yield Static(
                        "Idle — select an audit row + Enter/o to open, or [f] Refs Sync.",
                        id="dev-activity",
                        classes="tab-hint",
                    )
                    yield Static("Audit Violations", classes="panel-title")
                    yield DataTable(id="dev-audit-table", cursor_type="row")
                    yield Static("Skills", classes="panel-title")
                    yield DataTable(id="dev-skills-table", cursor_type="row")
                    yield Static("INDEX.md / Skill Preview", classes="panel-title")
                    with VerticalScroll(id="dev-preview-scroll", classes="preview-box"):
                        yield Static("", id="dev-preview", markup=False)

            with Horizontal(id="status-row"):
                yield Static(f"$ {mirror_command(TABS[0].TAB_ID)}", id="cli-mirror-bar")
                yield Static("Status: Loading...", id="worker-status")
            yield Footer()

        def on_mount(self) -> None:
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
            self.query_one("#dev-skills-table", DataTable).add_columns(
                "Skill", "Source", ".agents", ".claude"
            )
            self._focus_active_table("control")
            self._request_tab_load("control")

        def _request_tab_load(self, tab_id: str, *, force: bool = False) -> None:
            if not force and tab_id in self._loaded_tabs and tab_id not in self._dirty_tabs:
                return
            self._dirty_tabs.discard(tab_id)
            self._set_worker_status(f"Loading {tab_id}...")
            self.run_worker(
                lambda: self._load_tab_bg(tab_id),
                thread=True,
                group=f"load-{tab_id}",
                exclusive=True,
            )

        def _load_tab_bg(self, tab_id: str) -> None:
            if tab_id == "control":
                data: Any = control.load_control_snapshot(self._workspace_root)
            elif tab_id == "tests":
                data = tests.load_tests_snapshot(self._workspace_root)
            elif tab_id == "profiler":
                data = profiler.load_profiler_snapshot(self._workspace_root)
            elif tab_id == "artifacts":
                runs = artifacts.list_artifact_runs(self._workspace_root)
                detail = artifacts.load_artifact_detail(runs[0].path) if runs else None
                data = (runs, detail)
            else:
                data = dev_refs.load_dev_refs_snapshot(self._workspace_root, include_audit=True)
            self.call_from_thread(self._apply_tab_data, tab_id, data)

        def _apply_tab_data(self, tab_id: str, data: Any) -> None:
            self._loaded_tabs.add(tab_id)
            if tab_id == "control":
                self.sub_title = f"{data.project} [{data.target_profile}]"
                table = self.query_one("#control-table", DataTable)
                table.clear()
                for chk in data.checks:
                    table.add_row(_status_badge("OK" if chk.ok else "FAIL"), chk.name, chk.detail)
            elif tab_id == "tests":
                table = self.query_one("#tests-table", DataTable)
                table.clear()
                for row in data.rows:
                    table.add_row(
                        row.subsystem,
                        row.contract,
                        row.tier,
                        str(row.priority),
                        row.wave,
                        _status_badge(row.coverage_status),
                    )
            elif tab_id == "profiler":
                live = (
                    f" | live RSS={data.live_rss_mb:.1f}MB CPU={data.live_cpu_pct:.1f}%"
                    if data.live_rss_mb is not None and data.live_cpu_pct is not None
                    else ""
                )
                spark_text = (
                    f"min_rtf={data.min_rtf}  max_rss_growth={data.max_rss_growth}  "
                    f"max_idle_cpu={data.max_idle_cpu}{live}\n"
                    f"RTF: {data.rtf_sparkline or '(no samples yet)'}\n"
                    f"RSS: {data.rss_sparkline or '(no samples yet)'}"
                )
                self.query_one("#profiler-spark", Static).update(spark_text)
                auto_state = "ON (2s)" if self._auto_enabled else "OFF"
                self.query_one("#profiler-activity", Static).update(
                    f"✓ Sampled at {data.last_sampled_at or 'now'}  •  "
                    f"ROS procs: {data.live_ros_nodes}  •  Auto: {auto_state}"
                )
                table = self.query_one("#profiler-table", DataTable)
                table.clear()
                for row in data.node_rows:
                    table.add_row(row.node, row.max_rss_mb, row.p95_latency_ms, row.min_hz)
            elif tab_id == "artifacts":
                runs, detail = data
                self._runs = runs
                table = self.query_one("#artifacts-runs-table", DataTable)
                table.clear()
                for item in runs:
                    st = (
                        "PASS" if item.passed is True else ("FAIL" if item.passed is False else "?")
                    )
                    table.add_row(
                        item.name,
                        item.suite,
                        _status_badge(st),
                        "yes" if item.has_recording else "no",
                    )
                if detail is not None:
                    self._apply_artifact_detail(detail)
                else:
                    self._current_timeline = []
                    self.query_one("#artifacts-timeline-table", DataTable).clear()
                    self.query_one("#artifact-preview", Static).update("No recorded runs yet.")
            elif tab_id == "dev_refs":
                self._violations = list(data.violations)
                audit_table = self.query_one("#dev-audit-table", DataTable)
                audit_table.clear()
                for row in data.violations:
                    audit_table.add_row(row.location, row.rule, row.message)
                self._skills = data.skills
                skills_table = self.query_one("#dev-skills-table", DataTable)
                skills_table.clear()
                for skill in data.skills:
                    skills_table.add_row(
                        skill.slug,
                        skill.source,
                        "✓" if skill.agents_present else "✗",
                        "✓" if skill.claude_present else "✗",
                    )
                self._refs_index_text = data.refs_index_text
                self.query_one("#dev-preview", Static).update(data.refs_index_text)
                self.query_one("#dev-activity", Static).update(
                    f"✓ Loaded {len(data.violations)} violation(s), {len(data.skills)} skill(s)."
                )
            if self._active_task_label is None:
                self._set_worker_status("[bold green]✓ Ready[/]")

        def _apply_artifact_detail(self, detail: artifacts.ArtifactDetail) -> None:
            self._current_timeline = detail.timeline
            self._render_timeline(self.query_one("#timeline-filter", Input).value)
            perc_lines = [
                f"  {cls}: TP={tp} FP={fp} FN={fn} P={prec:.2f} R={rec:.2f} IDsw={sw}"
                for cls, tp, fp, fn, prec, rec, sw in detail.perception_rows
            ]
            text = detail.summary_text
            if perc_lines:
                text += "\n\nPerception:\n" + "\n".join(perc_lines)
            self.query_one("#artifact-preview", Static).update(text)
            self._set_mirror_bar(detail.replay_command)

        def _render_timeline(self, query: str) -> None:
            table = self.query_one("#artifacts-timeline-table", DataTable)
            table.clear()
            for ev in artifacts.filter_timeline_events(self._current_timeline, query=query):
                table.add_row(f"{ev.sim_time:.3f}", ev.topic, str(ev.payload))

        def _active_tab_id(self) -> str:
            return str(self.query_one(TabbedContent).active or _TAB_IDS[0])

        def _focus_active_table(self, tab_id: str) -> None:
            selector = _PRIMARY_TABLE.get(tab_id)
            if selector is not None:
                self.query_one(selector, DataTable).focus()

        def _start_spinner(self, label: str) -> None:
            import time

            self._active_task_label = label
            self._active_task_started = time.monotonic()
            self._spinner_idx = 0
            self._set_worker_status(
                f"[bold yellow]{_SPINNER_FRAMES[0]} Running {label} (0.0s)...[/]"
            )
            if self._spinner_timer is None:
                self._spinner_timer = self.set_interval(0.2, self._tick_spinner)

        def _tick_spinner(self) -> None:
            import time

            if self._active_task_label is None:
                return
            self._spinner_idx = (self._spinner_idx + 1) % len(_SPINNER_FRAMES)
            elapsed = time.monotonic() - self._active_task_started
            frame = _SPINNER_FRAMES[self._spinner_idx]
            self._set_worker_status(
                f"[bold yellow]{frame} Running {self._active_task_label} ({elapsed:.1f}s)...[/]"
            )

        def _stop_spinner(self, final_label: str, *, ok: bool) -> float:
            import time

            elapsed = (
                time.monotonic() - self._active_task_started
                if self._active_task_started > 0.0
                else 0.0
            )
            self._active_task_label = None
            if self._spinner_timer is not None:
                self._spinner_timer.stop()
                self._spinner_timer = None
            badge = (
                f"[bold green]✓ {final_label} OK ({elapsed:.1f}s)[/]"
                if ok
                else f"[bold red]✗ {final_label} FAIL ({elapsed:.1f}s)[/]"
            )
            self._set_worker_status(badge)
            return elapsed

        def _sync_profiler_auto_timer(self, active_tab_id: str) -> None:
            if self._auto_enabled and active_tab_id == "profiler":
                if self._auto_timer is None:
                    self._auto_timer = self.set_interval(
                        2.0, lambda: self._request_tab_load("profiler", force=True)
                    )
            elif self._auto_timer is not None:
                self._auto_timer.stop()
                self._auto_timer = None

        def action_select_tab(self, tab_id: str) -> None:
            self.query_one(TabbedContent).active = tab_id
            self._set_mirror_bar(mirror_command(tab_id))
            self._sync_profiler_auto_timer(tab_id)
            self._request_tab_load(tab_id)
            self._focus_active_table(tab_id)

        def action_prev_tab(self) -> None:
            idx = _TAB_IDS.index(self._active_tab_id()) if self._active_tab_id() in _TAB_IDS else 0
            self.action_select_tab(_TAB_IDS[(idx - 1) % len(_TAB_IDS)])

        def action_next_tab(self) -> None:
            idx = _TAB_IDS.index(self._active_tab_id()) if self._active_tab_id() in _TAB_IDS else 0
            self.action_select_tab(_TAB_IDS[(idx + 1) % len(_TAB_IDS)])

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

        def action_show_index(self) -> None:
            self.query_one("#dev-preview", Static).update(self._refs_index_text)
            self.query_one("#dev-activity", Static).update("Showing .marionette/refs/INDEX.md")

        def action_open_audit_violation(self) -> None:
            if self._active_tab_id() != "dev_refs":
                return
            table = self.query_one("#dev-audit-table", DataTable)
            row_idx = table.cursor_row
            if 0 <= row_idx < len(self._violations):
                self._open_violation_row(self._violations[row_idx])

        def _open_violation_row(self, row: dev_refs.AuditRow) -> None:
            result = dev_refs.open_audit_location(self._workspace_root, row.location)
            self._set_mirror_bar(result.cli_command)
            self.query_one("#dev-activity", Static).update(
                f"{'✓' if result.ok else '✗'} {result.output}"
            )
            self.query_one("#dev-preview", Static).update(
                f"{row.location} [{row.rule}]\n{row.message}\n\n{result.output}"
            )
            self.notify(
                result.output,
                title=result.title,
                severity="information" if result.ok else "error",
            )

        def action_focus_filter(self) -> None:
            if self._active_tab_id() == "artifacts":
                self.query_one("#timeline-filter", Input).focus()

        def action_blur_input(self) -> None:
            if isinstance(self.focused, Input):
                self._focus_active_table(self._active_tab_id())

        def action_toggle_help(self) -> None:
            self.push_screen(HelpScreen())

        def action_toggle_auto_refresh(self) -> None:
            from rich.text import Text

            btn = self.query_one("#btn-prof-auto", Button)
            self._auto_enabled = not self._auto_enabled
            if self._auto_enabled:
                btn.label = Text("[g] Auto: ON")
                self._sync_profiler_auto_timer(self._active_tab_id())
                self.query_one("#profiler-activity", Static).update(
                    "↻ Auto-Refresh ON (2s interval, pauses when leaving Profiler tab)."
                )
                self._set_worker_status("[bold cyan]↻ Auto-Refresh ON (2s)[/]")
                self.notify("Profiler auto-refresh enabled (2s).", title="Profiler")
            else:
                btn.label = Text("[g] Auto: OFF")
                self._sync_profiler_auto_timer(self._active_tab_id())
                self.query_one("#profiler-activity", Static).update("Auto-Refresh OFF.")
                self._set_worker_status("[bold green]✓ Auto-Refresh OFF[/]")
                self.notify("Profiler auto-refresh disabled.", title="Profiler")

        def action_refresh_active(self) -> None:
            active = self._active_tab_id()
            if active == "profiler":
                self.query_one("#profiler-activity", Static).update("▶ Sampling now...")
            elif active == "dev_refs":
                self.query_one("#dev-activity", Static).update("▶ Refreshing audit & skills...")
            self._start_spinner(f"refresh {active}")
            self._request_tab_load(active, force=True)

        def action_run_action(self, action_name: str) -> None:
            title, cli_cmd = _ROBOT_ACTION_META.get(
                action_name, (action_name, f"romarionette {action_name}")
            )
            self._set_mirror_bar(cli_cmd)
            self._start_spinner(title)
            banner = f"▶ Starting {title} ($ {cli_cmd})..."
            if action_name in {"ready", "sync", "audit", "doctor", "estop", "skills_sync"}:
                self.query_one("#control-log", RichLog).write(banner)
            elif action_name == "refs_sync":
                self.query_one("#dev-activity", Static).update(banner)
                self.query_one("#dev-preview", Static).update(banner)
            else:
                self.query_one("#tests-log", RichLog).write(banner)
            self.run_worker(
                lambda: self._execute_action_bg(action_name),
                thread=True,
                exclusive=True,
                group="cockpit-action",
            )

        def _execute_action_bg(self, action_name: str) -> None:
            if action_name in {"ready", "sync", "audit", "doctor", "estop", "skills_sync"}:
                result = control.run_control_action(self._workspace_root, action_name)
                log_id = "#control-log"
                dirty = {"control", "dev_refs"}
            elif action_name == "coverage":
                result = tests.run_coverage_action(self._workspace_root)
                log_id = "#tests-log"
                dirty = {"tests"}
            elif action_name == "refs_sync":
                result = dev_refs.run_refs_sync_action(self._workspace_root)
                log_id = "#dev-preview"
                dirty = {"dev_refs"}
            elif action_name == "test_dry":
                result = tests.run_tests_action(self._workspace_root, dry_run=True)
                log_id = "#tests-log"
                dirty = {"tests"}
            elif action_name == "test_changed":
                result = tests.run_tests_action(self._workspace_root, changed=True)
                log_id = "#tests-log"
                dirty = {"tests", "artifacts", "profiler"}
            else:
                result = tests.run_tests_action(self._workspace_root)
                log_id = "#tests-log"
                dirty = {"tests", "artifacts", "profiler"}

            def _apply() -> None:
                self._set_mirror_bar(result.cli_command)
                elapsed = self._stop_spinner(result.title, ok=result.ok)
                if log_id == "#dev-preview":
                    self.query_one("#dev-activity", Static).update(
                        f"{'✓' if result.ok else '✗'} {result.title} ({elapsed:.1f}s)"
                    )
                    self.query_one("#dev-preview", Static).update(result.output)
                else:
                    log_widget = self.query_one(log_id, RichLog)
                    log_widget.write(
                        f"=== {'✓' if result.ok else '✗'} {result.title} "
                        f"({'OK' if result.ok else 'FAIL'}, {elapsed:.1f}s) ==="
                    )
                    log_widget.write(result.output)
                self.notify(
                    f"{result.title} {'OK' if result.ok else 'FAILED'} ({elapsed:.1f}s)",
                    title=result.title,
                    severity="information" if result.ok else "error",
                )
                self._dirty_tabs.update(dirty)
                active = self._active_tab_id()
                if active in self._dirty_tabs:
                    self._request_tab_load(active, force=True)

            self.call_from_thread(_apply)

        def _selected_artifact_run(self) -> artifacts.ArtifactRunItem | None:
            if not self._runs:
                return None
            table = self.query_one("#artifacts-runs-table", DataTable)
            row_idx = table.cursor_row
            if 0 <= row_idx < len(self._runs):
                return self._runs[row_idx]
            return self._runs[0]

        def action_artifact_render(self) -> None:
            selected = self._selected_artifact_run()
            if selected is None:
                self.query_one("#artifact-preview", Static).update("No recorded runs to render.")
                return
            run_dir = selected.path
            cli_cmd = f"romarionette render {run_dir}"
            self._set_mirror_bar(cli_cmd)
            self._start_spinner("Render Evidence")
            self.query_one("#artifact-preview", Static).update(
                f"▶ Rendering evidence for {run_dir.name}..."
            )

            def _bg() -> None:
                try:
                    from romarionette.core.visual_evidence import render_bundle_media

                    if (run_dir / "raw_frames" / "frames_meta.json").is_file():
                        targets = [run_dir]
                    else:
                        targets = sorted(
                            child
                            for child in run_dir.iterdir()
                            if child.is_dir()
                            and (child / "raw_frames" / "frames_meta.json").is_file()
                        )
                    if not targets:
                        status = render_bundle_media(run_dir, formats=("png", "mp4"))
                        lines = [
                            (
                                f"Render [{status['status']}] for {run_dir.name}: "
                                f"outputs={status.get('outputs', [])} "
                                f"reason={status.get('reason', '')}"
                            )
                        ]
                        ok = status.get("status") != "error"
                    else:
                        lines = []
                        ok = True
                        for target in targets:
                            status = render_bundle_media(target, formats=("png", "mp4"))
                            if status.get("status") == "error":
                                ok = False
                            label = (
                                f"{run_dir.name}/{target.name}"
                                if target != run_dir
                                else run_dir.name
                            )
                            lines.append(
                                f"Render [{status['status']}] for {label}: "
                                f"outputs={status.get('outputs', [])} "
                                f"reason={status.get('reason', '')}"
                            )
                    output = "\n".join(lines)
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    output = f"Render [error] for {run_dir.name}: {exc}"

                def _apply() -> None:
                    elapsed = self._stop_spinner("Render Evidence", ok=ok)
                    self.query_one("#artifact-preview", Static).update(output)
                    self.notify(
                        f"Render Evidence {'OK' if ok else 'FAILED'} ({elapsed:.1f}s)",
                        title="Render Evidence",
                        severity="information" if ok else "error",
                    )

                self.call_from_thread(_apply)

            self.run_worker(
                _bg,
                thread=True,
                exclusive=True,
                group="cockpit-action",
            )

        def action_artifact_compare(self) -> None:
            if len(self._runs) < 2:
                self.query_one("#artifact-preview", Static).update(
                    "Need at least 2 recorded runs for A/B compare."
                )
                return
            cand_dir = self._runs[0].path
            base_dir = self._runs[1].path
            out_dir = self._workspace_root / ".marionette" / "artifacts" / "compare_latest"
            cli_cmd = f"romarionette compare --base-dir {base_dir} --cand-dir {cand_dir}"
            self._set_mirror_bar(cli_cmd)
            self._start_spinner("A/B Compare")
            self.query_one("#artifact-preview", Static).update(
                f"▶ Comparing {base_dir.name} vs {cand_dir.name}..."
            )

            def _bg() -> None:
                try:
                    from romarionette.core.compare import compare_artifact_bundles

                    rep = compare_artifact_bundles(base_dir, cand_dir, output_dir=out_dir)
                    ok = True
                    output = (
                        f"A/B Compare [{rep.verdict}]: {rep.base_label} vs {rep.cand_label}\n"
                        f"Saved: {out_dir / 'comparison.json'}"
                    )
                except Exception as exc:  # noqa: BLE001
                    ok = False
                    output = f"A/B Compare [error]: {exc}"

                def _apply() -> None:
                    elapsed = self._stop_spinner("A/B Compare", ok=ok)
                    self.query_one("#artifact-preview", Static).update(output)
                    self.notify(
                        f"A/B Compare {'OK' if ok else 'FAILED'} ({elapsed:.1f}s)",
                        title="A/B Compare",
                        severity="information" if ok else "error",
                    )

                self.call_from_thread(_apply)

            self.run_worker(
                _bg,
                thread=True,
                exclusive=True,
                group="cockpit-action",
            )

        def on_button_pressed(self, event: Button.Pressed) -> None:
            bid = event.button.id
            mapping = {
                "btn-ready": "ready",
                "btn-sync": "sync",
                "btn-audit": "audit",
                "btn-doctor": "doctor",
                "btn-estop": "estop",
                "btn-skills-sync": "skills_sync",
                "btn-coverage": "coverage",
                "btn-refs-sync": "refs_sync",
                "btn-test-dry": "test_dry",
                "btn-test-changed": "test_changed",
                "btn-test-all": "test_all",
            }
            if bid in mapping:
                self.action_run_action(mapping[bid])
            elif bid == "btn-help":
                self.action_toggle_help()
            elif bid == "btn-prof-sample":
                self.query_one("#profiler-activity", Static).update("▶ Sampling now...")
                self._start_spinner("Sample Now")
                self._request_tab_load("profiler", force=True)
            elif bid == "btn-prof-auto":
                self.action_toggle_auto_refresh()
            elif bid == "btn-show-index":
                self.action_show_index()
            elif bid == "btn-dev-refresh":
                self.query_one("#dev-activity", Static).update("▶ Running audit & skill refresh...")
                self._start_spinner("Audit Refresh")
                self._request_tab_load("dev_refs", force=True)
            elif bid == "btn-artifact-render":
                self.action_artifact_render()
            elif bid == "btn-artifact-compare":
                self.action_artifact_compare()

        def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
            tid = event.data_table.id
            if tid == "artifacts-runs-table" and 0 <= event.cursor_row < len(self._runs):
                detail = artifacts.load_artifact_detail(self._runs[event.cursor_row].path)
                self._apply_artifact_detail(detail)
            elif tid == "dev-skills-table" and 0 <= event.cursor_row < len(self._skills):
                skill = self._skills[event.cursor_row]
                preview = dev_refs.read_skill_preview(skill.path)
                self.query_one("#dev-preview", Static).update(preview)
                self.query_one("#dev-activity", Static).update(f"Viewing skill: {skill.slug}")
            elif tid == "dev-audit-table" and 0 <= event.cursor_row < len(self._violations):
                self._open_violation_row(self._violations[event.cursor_row])

        def on_input_changed(self, event: Input.Changed) -> None:
            if event.input.id == "timeline-filter":
                self._render_timeline(event.value)

        def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
            pane_id = event.pane.id
            if pane_id is not None and pane_id in _TAB_BY_ID:
                self._set_mirror_bar(mirror_command(pane_id))
                self._sync_profiler_auto_timer(pane_id)
                self._request_tab_load(pane_id)

        def _set_mirror_bar(self, command: str) -> None:
            self.query_one("#cli-mirror-bar", Static).update(f"$ {command}")

        def _set_worker_status(self, text: str) -> None:
            self.query_one("#worker-status", Static).update(text)

    return MarionetteCockpitApp()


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
                        "Client skills & guidelines  •  Enter Preview",
                        classes="tab-hint",
                    )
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


def build_tui_app(workspace_root: Path, *, role: str | None = None) -> Any:
    """Lazily import ``textual`` and construct the Robot or Client Marionette cockpit app."""
    effective_role = role or detect_workspace_role(workspace_root)
    if effective_role not in {"robot", "client"}:
        raise ValueError(f"Invalid TUI role {effective_role!r}: expected 'robot' or 'client'.")
    try:
        import textual  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("Install optional dependency: pip install 'romarionette[tui]'") from exc

    if effective_role == "client":
        return _build_client_app(workspace_root)
    return _build_robot_app(workspace_root)


def launch_tui(workspace_root: Path, *, role: str | None = None) -> None:
    """Lazily import ``textual`` and launch the Robot or Client Marionette cockpit."""
    build_tui_app(workspace_root, role=role).run()


__all__ = [
    "CLIENT_TAB_IDS",
    "TABS",
    "TabViewModel",
    "build_tui_app",
    "launch_tui",
    "mirror_command",
]
