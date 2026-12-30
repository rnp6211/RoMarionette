"""Robot 5-tab Textual cockpit application."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from romarionette.tui.agent_manager import AgentOptions, AgentProcessManager
from romarionette.tui.app import (
    _SPINNER_FRAMES,
    _TAB_BY_ID,
    _TAB_IDS,
    TABS,
    _cmd_button,
    _status_badge,
    mirror_command,
)
from romarionette.tui.modals import (
    CompareOptions,
    TestOptions,
    build_compare_options_cli,
    build_test_options_cli,
    make_agent_options_modal,
    make_compare_options_modal,
    make_hardware_options_modal,
    make_test_options_modal,
)
from romarionette.tui.tabs import artifacts, control, dev_refs, hardware, profiler, tests
from romarionette.tui.theme import build_cockpit_css

_ROBOT_HELP_TEXT = (
    "Navigation\n"
    "  1-6         Switch tabs (Control, Tests, Profiler, Artifacts, Hardware, Dev & Refs)\n"
    "  [ / ]       Previous / next tab\n"
    "  Tab/Sh+Tab  Cycle panels within active tab (never stuck in header)\n"
    "  b           Focus active tab's toolbar buttons\n"
    "  h/l, <-/->  Move across toolbar buttons\n"
    "  j, Up/Dn    Move table row or scroll focused log/preview\n"
    "  /           Focus timeline filter (Artifacts tab)\n"
    "  Ctrl+O      Open CLI Options modal (Tests / Hardware)\n"
    "  Esc         Return focus from input to table\n"
    "  Enter / o   Activate button, inspect Artifact/Skill, or open Violation\n\n"
    "Actions\n"
    "  r  Ready    s  Sync     a  Audit    d  Doctor   e  Soft E-Stop\n"
    "  t  Dry-Run  c  Coverage m  --changed x Run All  y  Trend\n"
    "  z  Chaos    v  Render   p  Compare   H Harvest  L  Replay\n"
    "  g  Auto-Ref n  Sample   w  Export HW u Pipeline f  RefsSync\n"
    "  k  SyncSkls i  INDEX.md ?  Help      q Quit"
)


_ROBOT_ACTION_META: dict[str, tuple[str, str]] = {
    "ready": ("Ready", "romarionette ready"),
    "sync": ("Sync", "romarionette sync"),
    "audit": ("Audit", "romarionette audit"),
    "doctor": ("Doctor", "romarionette doctor"),
    "estop": ("Soft E-Stop", "romarionette estop"),
    "coverage": ("Coverage", "romarionette coverage"),
    "refs_sync": ("Refs Sync", "romarionette refs sync"),
    "skills_sync": ("Sync Skills", "romarionette skills sync"),
    "skills_check": ("Skills Check", "romarionette skills check"),
    "trend": ("Benchmark Trend", "romarionette test --trend"),
    "export_hw": ("Export HW", "romarionette export --all --verify"),
    "deploy_hw": ("Deploy HW", "romarionette deploy --all --dry-run"),
    "hw_pipeline": ("HW Pipeline", "romarionette pipeline --stages preflight,hil,export,deploy"),
    "doctor_hw": ("Doctor (hw)", "romarionette doctor --profile hw"),
    "merge_bundles": ("Merge Bundles", "romarionette pipeline --merge-bundles"),
    "test_dry": ("Test Dry-Run", "romarionette test --dry-run"),
    "test_changed": ("Test --changed", "romarionette test --changed"),
    "test_all": ("Test All", "romarionette test"),
}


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
        "hardware": "#hardware-table",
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
        "hardware": ("#btn-export-hw", "#hardware-table", "#hardware-log"),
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
            "#btn-skills-sync",
            "#btn-toggle-agent",
            "#btn-control-config",
            "#btn-estop",
            "#btn-help",
        ),
        "tests": (
            "#btn-test-dry",
            "#btn-coverage",
            "#btn-test-changed",
            "#btn-test-all",
            "#btn-cycle-chaos",
            "#btn-test-trend",
            "#btn-test-config",
        ),
        "profiler": ("#btn-prof-sample", "#btn-prof-auto"),
        "artifacts": (
            "#btn-artifact-render",
            "#btn-artifact-compare",
            "#btn-artifact-harvest",
            "#btn-artifact-replay",
            "#btn-artifact-cycle-preview",
            "#btn-artifact-config",
        ),
        "hardware": (
            "#btn-hw-doctor",
            "#btn-export-hw",
            "#btn-hw-deploy",
            "#btn-hw-pipeline",
            "#btn-hw-merge",
            "#btn-hw-config",
        ),
        "dev_refs": (
            "#btn-refs-sync",
            "#btn-skills-check",
            "#btn-show-index",
            "#btn-dev-refresh",
        ),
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
            Binding("y", "run_action('trend')", "Trend", show=False),
            Binding("z", "cycle_chaos", "Chaos", show=False),
            Binding("n", "refresh_active", "Sample", show=False),
            Binding("v", "artifact_render", "Render", show=False),
            Binding("p", "artifact_compare", "Compare", show=False),
            Binding("A", "toggle_agent", "Agent", show=False),
            Binding("H", "artifact_harvest", "Harvest", show=False),
            Binding("L", "artifact_replay", "Replay", show=False),
            Binding("B", "artifact_cycle_preview", "Preview", show=False),
            Binding("D", "run_hardware_action('doctor_hw')", "Doctor HW", show=False),
            Binding("P", "run_hardware_action('deploy')", "Deploy", show=False),
            Binding("M", "run_hardware_action('merge_bundles')", "Merge", show=False),
            Binding("K", "run_action('skills_check')", "Skills Check", show=False),
            Binding("ctrl+o", "open_options_modal", "Options", show=False),
            Binding("f", "run_action('refs_sync')", "Refs", show=False),
            Binding("k", "run_action('skills_sync')", "Skills", show=False),
            Binding("w", "run_hardware_action('export')", "Export HW", show=False),
            Binding("u", "run_hardware_action('pipeline')", "Pipeline", show=False),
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
            self._chaos_profiles: list[str] = []
            self._selected_chaos_profile: str | None = None
            self._test_options = TestOptions()
            self._test_suites: list[str] = []
            self._hw_options = hardware.HardwareOptions()
            self._hw_robots: list[str] = []
            self._agent_mgr = AgentProcessManager(workspace_root)
            self._agent_options = AgentOptions()
            self._compare_options = CompareOptions()
            self._artifact_preview_files: tuple[str, ...] = (
                "summary.json",
                "diagnosis.json",
                "root_cause_card.txt",
                "expectations.json",
            )
            self._artifact_preview_idx: int = 0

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
                        yield _cmd_button("[k] Sync Skills", button_id="btn-skills-sync")
                        yield _cmd_button("[A] Agent: OFF", button_id="btn-toggle-agent")
                        yield _cmd_button("[Ctrl+O] Configure", button_id="btn-control-config")
                        yield _cmd_button("[e] E-Stop", button_id="btn-estop", danger=True)
                        yield _cmd_button("[?] Help", button_id="btn-help")
                    yield Static("Doctor Checks", classes="panel-title")
                    yield DataTable(id="control-table", cursor_type="row")
                    yield Static("Action Output", classes="panel-title")
                    yield RichLog(id="control-log", wrap=True, highlight=True)

                with TabPane(tests.TAB_TITLE, id=tests.TAB_ID):
                    yield Static(
                        "Deterministic wave plan & @covers badges  •  [t] Dry-Run  [c] Coverage  [z] Chaos",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[t] Dry-Run", button_id="btn-test-dry")
                        yield _cmd_button("[c] Coverage", button_id="btn-coverage")
                        yield _cmd_button("[m] --changed", button_id="btn-test-changed")
                        yield _cmd_button("[x] Run All", button_id="btn-test-all")
                        yield _cmd_button(
                            tests.format_chaos_button_label(self._selected_chaos_profile),
                            button_id="btn-cycle-chaos",
                        )
                        yield _cmd_button("[y] Trend", button_id="btn-test-trend")
                        yield _cmd_button("[Ctrl+O] Configure", button_id="btn-test-config")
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
                        yield _cmd_button("[H] Harvest", button_id="btn-artifact-harvest")
                        yield _cmd_button("[L] Replay", button_id="btn-artifact-replay")
                        yield _cmd_button(
                            "[B] Preview: summary", button_id="btn-artifact-cycle-preview"
                        )
                        yield _cmd_button("[Ctrl+O] Configure", button_id="btn-artifact-config")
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

                with TabPane(hardware.TAB_TITLE, id=hardware.TAB_ID):
                    yield Static(
                        "1-to-n isolated hardware export, deploy & pipeline  •  [w] Export  [u] Pipeline  [Ctrl+O] Configure",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[D] Doctor (hw)", button_id="btn-hw-doctor")
                        yield _cmd_button("[w] Export", button_id="btn-export-hw")
                        yield _cmd_button("[P] Deploy", button_id="btn-hw-deploy")
                        yield _cmd_button("[u] Pipeline", button_id="btn-hw-pipeline")
                        yield _cmd_button("[M] Merge Bundles", button_id="btn-hw-merge")
                        yield _cmd_button("[Ctrl+O] Configure", button_id="btn-hw-config")
                    yield Static("Declared Robots", classes="panel-title")
                    yield DataTable(id="hardware-table", cursor_type="row")
                    yield Static("Hardware Output", classes="panel-title")
                    yield RichLog(id="hardware-log", wrap=True, highlight=True)

                with TabPane(dev_refs.TAB_TITLE, id=dev_refs.TAB_ID):
                    yield Static(
                        "Audit violations, refs & skills  •  [f] Refs Sync  [i] INDEX  Enter/o Open",
                        classes="tab-hint",
                    )
                    with Horizontal(classes="toolbar"):
                        yield _cmd_button("[f] Refs Sync", button_id="btn-refs-sync")
                        yield _cmd_button("[K] Skills Check", button_id="btn-skills-check")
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
            self.query_one("#hardware-table", DataTable).add_columns(
                "Robot", "Board", "Arch", "Bucket", "Host", "DDS", "HIL", "Models"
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
            elif tab_id == "hardware":
                data = hardware.load_hardware_snapshot(self._workspace_root)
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
                self._chaos_profiles = list(data.chaos_profiles)
                self._test_suites = list(data.suites)
                if (
                    self._selected_chaos_profile is not None
                    and self._selected_chaos_profile not in self._chaos_profiles
                ):
                    self._selected_chaos_profile = None
                    self._sync_chaos_button_and_mirror()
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
            elif tab_id == "hardware":
                self._hw_robots = [row.robot_id for row in data.robots]
                hw_table = self.query_one("#hardware-table", DataTable)
                hw_table.clear()
                for row in data.robots:
                    hw_table.add_row(
                        row.robot_id,
                        row.board,
                        row.arch,
                        row.bucket,
                        row.host,
                        row.dds_mode,
                        row.hil_transport,
                        row.models,
                    )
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

        def _tests_mirror_command(self) -> str:
            return tests.build_tests_cli_command(
                dry_run=True,
                chaos_profile=self._selected_chaos_profile,
            )

        def _sync_chaos_button_and_mirror(self) -> None:
            from rich.text import Text

            btn = self.query_one("#btn-cycle-chaos", Button)
            btn.label = Text(tests.format_chaos_button_label(self._selected_chaos_profile))
            if self._active_tab_id() == "tests":
                self._set_mirror_bar(self._tests_mirror_command())

        def action_cycle_chaos(self) -> None:
            if not self._chaos_profiles and "tests" not in self._loaded_tabs:
                self._chaos_profiles = tests.load_chaos_profiles(self._workspace_root)
            self._selected_chaos_profile = tests.cycle_chaos_profile(
                self._selected_chaos_profile,
                self._chaos_profiles,
            )
            self._sync_chaos_button_and_mirror()

        def action_select_tab(self, tab_id: str) -> None:
            self.query_one(TabbedContent).active = tab_id
            cmd = self._tests_mirror_command() if tab_id == "tests" else mirror_command(tab_id)
            self._set_mirror_bar(cmd)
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
            chaos_profile = self._selected_chaos_profile
            if action_name == "test_dry":
                cli_cmd = tests.build_tests_cli_command(dry_run=True, chaos_profile=chaos_profile)
            elif action_name == "test_changed":
                cli_cmd = tests.build_tests_cli_command(changed=True, chaos_profile=chaos_profile)
            elif action_name == "test_all":
                cli_cmd = tests.build_tests_cli_command(chaos_profile=chaos_profile)
            self._set_mirror_bar(cli_cmd)
            self._start_spinner(title)
            banner = f"▶ Starting {title} ($ {cli_cmd})..."
            if action_name in {
                "ready",
                "sync",
                "audit",
                "doctor",
                "estop",
                "skills_sync",
                "export_hw",
                "hw_pipeline",
            }:
                self.query_one("#control-log", RichLog).write(banner)
            elif action_name == "refs_sync":
                self.query_one("#dev-activity", Static).update(banner)
                self.query_one("#dev-preview", Static).update(banner)
            else:
                self.query_one("#tests-log", RichLog).write(banner)
            self.run_worker(
                lambda: self._execute_action_bg(action_name, chaos_profile=chaos_profile),
                thread=True,
                exclusive=True,
                group="cockpit-action",
            )

        def _execute_action_bg(self, action_name: str, *, chaos_profile: str | None = None) -> None:
            if action_name in {
                "ready",
                "sync",
                "audit",
                "doctor",
                "estop",
                "skills_sync",
                "export_hw",
                "hw_pipeline",
            }:
                result = control.run_control_action(
                    self._workspace_root,
                    action_name,
                    agent_url=self._agent_mgr.base_url if action_name == "estop" else None,
                )
                log_id = "#control-log"
                dirty = {"control", "dev_refs"}
            elif action_name == "coverage":
                result = tests.run_coverage_action(self._workspace_root)
                log_id = "#tests-log"
                dirty = {"tests"}
            elif action_name == "trend":
                result = tests.run_trend_action(self._workspace_root)
                log_id = "#tests-log"
                dirty = set()
            elif action_name == "skills_check":
                result = control.run_control_action(self._workspace_root, "skills_check")
                log_id = "#dev-preview"
                dirty = {"dev_refs"}
            elif action_name == "refs_sync":
                result = dev_refs.run_refs_sync_action(self._workspace_root)
                log_id = "#dev-preview"
                dirty = {"dev_refs"}
            elif action_name == "test_dry":
                result = tests.run_tests_action(
                    self._workspace_root, dry_run=True, chaos_profile=chaos_profile
                )
                log_id = "#tests-log"
                dirty = {"tests"}
            elif action_name == "test_changed":
                result = tests.run_tests_action(
                    self._workspace_root, changed=True, chaos_profile=chaos_profile
                )
                log_id = "#tests-log"
                dirty = {"tests", "artifacts", "profiler"}
            else:
                result = tests.run_tests_action(self._workspace_root, chaos_profile=chaos_profile)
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
                    from romarionette.core.artifacts.evidence import render_bundle_media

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
                    from romarionette.core.testing.compare import compare_artifact_bundles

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

        def _sync_agent_button(self) -> None:
            from rich.text import Text

            if not self.is_mounted:
                return
            matches = self.query("#btn-toggle-agent")
            if matches:
                state = "ON" if self._agent_mgr.is_running else "OFF"
                matches.first(Button).label = Text(f"[A] Agent: {state}")

        def action_toggle_agent(self) -> None:
            if self._agent_mgr.is_running:
                res = self._agent_mgr.stop()
            else:
                res = self._agent_mgr.start(self._agent_options)
            self._sync_agent_button()
            self._set_mirror_bar(res.cli_command)
            self.query_one("#control-log", RichLog).write(res.output)
            self.notify(
                res.output,
                title=res.title,
                severity="information" if res.ok else "error",
            )

        def on_unmount(self) -> None:
            if self._agent_mgr.is_running:
                self._agent_mgr.stop()

        def action_artifact_harvest(self) -> None:
            selected = self._selected_artifact_run()
            if selected is not None:
                out = artifacts.run_harvest_action(self._workspace_root, selected.path)
                self.query_one("#artifact-preview", Static).update(out)

        def action_artifact_replay(self) -> None:
            selected = self._selected_artifact_run()
            if selected is not None:
                out = artifacts.run_replay_action(selected.path)
                self.query_one("#artifact-preview", Static).update(out)

        def action_artifact_cycle_preview(self) -> None:
            from rich.text import Text

            selected = self._selected_artifact_run()
            self._artifact_preview_idx = (self._artifact_preview_idx + 1) % len(
                self._artifact_preview_files
            )
            fname = self._artifact_preview_files[self._artifact_preview_idx]
            self.query_one("#btn-artifact-cycle-preview", Button).label = Text(
                f"[B] Preview: {fname.split('.')[0]}"
            )
            if selected is not None:
                self.query_one("#artifact-preview", Static).update(
                    artifacts.read_bundle_preview(selected.path, fname)
                )

        def action_open_options_modal(self) -> None:
            active = self._active_tab_id()
            if active == "control":
                if not self._chaos_profiles:
                    self._chaos_profiles = tests.load_chaos_profiles(self._workspace_root)
                modal = make_agent_options_modal(
                    self._agent_options,
                    chaos_profiles=self._chaos_profiles,
                )
                self.push_screen(modal, self._on_agent_options_closed)
            elif active == "tests":
                if not self._chaos_profiles and not self._test_suites:
                    snap = tests.load_tests_snapshot(self._workspace_root)
                    self._chaos_profiles = list(snap.chaos_profiles)
                    self._test_suites = list(snap.suites)
                modal = make_test_options_modal(
                    self._test_options,
                    suites=self._test_suites,
                    chaos_profiles=self._chaos_profiles,
                )
                self.push_screen(modal, self._on_test_options_closed)
            elif active == "artifacts":
                if not self._chaos_profiles and not self._test_suites:
                    snap = tests.load_tests_snapshot(self._workspace_root)
                    self._chaos_profiles = list(snap.chaos_profiles)
                    self._test_suites = list(snap.suites)
                modal = make_compare_options_modal(
                    self._compare_options,
                    run_names=[r.name for r in self._runs],
                    suites=self._test_suites,
                    chaos_profiles=self._chaos_profiles,
                )
                self.push_screen(modal, self._on_compare_options_closed)
            elif active == "hardware":
                if not self._hw_robots:
                    snap_hw = hardware.load_hardware_snapshot(self._workspace_root)
                    self._hw_robots = [r.robot_id for r in snap_hw.robots]
                modal = make_hardware_options_modal(
                    self._hw_options,
                    robots=self._hw_robots,
                    chaos_profiles=self._chaos_profiles,
                )
                self.push_screen(modal, self._on_hardware_options_closed)

        def _on_agent_options_closed(self, result: tuple[str, AgentOptions] | None) -> None:
            if result is None:
                return
            action, opts = result
            self._agent_options = opts
            if action == "start":
                if self._agent_mgr.is_running:
                    self._agent_mgr.stop()
                res = self._agent_mgr.start(opts)
                self._sync_agent_button()
                self._set_mirror_bar(res.cli_command)
                self.query_one("#control-log", RichLog).write(res.output)
                self.notify(
                    res.output,
                    title=res.title,
                    severity="information" if res.ok else "error",
                )

        def _on_compare_options_closed(self, result: tuple[str, CompareOptions] | None) -> None:
            if result is None:
                return
            action, opts = result
            self._compare_options = opts
            cli_cmd = build_compare_options_cli(opts)
            self._set_mirror_bar(cli_cmd)
            if action != "run":
                return
            self._start_spinner("A/B Compare")
            self.query_one("#artifact-preview", Static).update(f"▶ Running $ {cli_cmd}...")

            def _bg() -> None:
                try:
                    from romarionette.core.testing.compare import (
                        compare_artifact_bundles,
                        run_ab_comparison,
                    )
                    from romarionette.core.workspace.schema import load_workspace_config

                    out_dir = self._workspace_root / ".marionette" / "artifacts" / "compare_latest"
                    if opts.mode == "offline":
                        if not opts.base_dir or not opts.cand_dir:
                            raise ValueError("Offline compare requires both Base Dir and Cand Dir.")
                        art_root = self._workspace_root / ".marionette" / "artifacts"
                        rep = compare_artifact_bundles(
                            art_root / opts.base_dir,
                            art_root / opts.cand_dir,
                            output_dir=out_dir,
                        )
                    else:
                        cfg = load_workspace_config(self._workspace_root / "marionette.yaml")
                        parsed_tier: int | str | None = None
                        if opts.tier is not None:
                            parsed_tier = (
                                int(opts.tier) if opts.tier in {"1", "2", "3"} else opts.tier
                            )
                        rep = run_ab_comparison(
                            self._workspace_root,
                            cfg,
                            base_ref=opts.base_ref,
                            cand_ref=opts.cand_ref,
                            chaos_a=opts.chaos_a,
                            chaos_b=opts.chaos_b,
                            rounds=opts.rounds,
                            suite=opts.suite,
                            tier=parsed_tier,
                            output_dir=out_dir,
                            allow_dual_diff=opts.allow_dual_diff,
                            render_video=opts.video,
                        )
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
                    if self.is_mounted:
                        self.query_one("#artifact-preview", Static).update(output)
                        self.notify(
                            f"A/B Compare {'OK' if ok else 'FAILED'} ({elapsed:.1f}s)",
                            title="A/B Compare",
                            severity="information" if ok else "error",
                        )

                self.call_from_thread(_apply)

            self.run_worker(_bg, thread=True, exclusive=True, group="cockpit-action")

        def _on_test_options_closed(self, result: tuple[str, TestOptions] | None) -> None:
            if result is None:
                return
            action, opts = result
            self._test_options = opts
            self._selected_chaos_profile = opts.chaos_profile
            self._sync_chaos_button_and_mirror()
            self._set_mirror_bar(build_test_options_cli(opts))
            if action == "run":
                self._run_custom_tests_bg(opts)

        def _run_custom_tests_bg(self, opts: TestOptions) -> None:
            cli_cmd = build_test_options_cli(opts)
            self._set_mirror_bar(cli_cmd)
            self._start_spinner("Configured Test Run")
            self.query_one("#tests-log", RichLog).write(f"▶ Starting $ {cli_cmd}...")

            def _bg() -> None:
                res = tests.run_tests_action(
                    self._workspace_root,
                    tier=opts.tier,
                    stage=opts.stage,
                    suite=opts.suite,
                    backend=opts.backend,
                    chaos_profile=opts.chaos_profile,
                    chaos_seed=opts.chaos_seed,
                    retries=opts.retries,
                    changed=opts.changed,
                    attach=opts.attach,
                    fail_fast=opts.fail_fast,
                    dry_run=opts.dry_run,
                    render_media=opts.render_media,
                    profile=opts.profile,
                    require_expectations=opts.require_expectations,
                )

                def _apply() -> None:
                    elapsed = self._stop_spinner(res.title, ok=res.ok)
                    log_w = self.query_one("#tests-log", RichLog)
                    log_w.write(f"=== {'✓' if res.ok else '✗'} {res.title} ({elapsed:.1f}s) ===")
                    log_w.write(res.output)
                    self._dirty_tabs.update({"tests", "artifacts", "profiler"})
                    self._request_tab_load(self._active_tab_id(), force=True)

                self.call_from_thread(_apply)

            self.run_worker(_bg, thread=True, exclusive=True, group="cockpit-action")

        def _on_hardware_options_closed(
            self, result: tuple[str, hardware.HardwareOptions] | None
        ) -> None:
            if result is None:
                return
            action, opts = result
            self._hw_options = opts
            if action in {"export", "pipeline"}:
                self.action_run_hardware_action(action)
            else:
                self._set_mirror_bar(hardware.build_hardware_cli_command("export", opts))

        def action_run_hardware_action(self, action_name: str) -> None:
            opts = self._hw_options
            cli_cmd = hardware.build_hardware_cli_command(action_name, opts)
            self._set_mirror_bar(cli_cmd)
            self._start_spinner(f"Hardware {action_name}")
            self.query_one("#hardware-log", RichLog).write(f"▶ Starting $ {cli_cmd}...")

            def _bg() -> None:
                res = hardware.run_hardware_action(self._workspace_root, action_name, opts)

                def _apply() -> None:
                    elapsed = self._stop_spinner(res.title, ok=res.ok)
                    log_w = self.query_one("#hardware-log", RichLog)
                    log_w.write(f"=== {'✓' if res.ok else '✗'} {res.title} ({elapsed:.1f}s) ===")
                    log_w.write(res.output)
                    self.notify(
                        f"{res.title} {'OK' if res.ok else 'FAILED'} ({elapsed:.1f}s)",
                        title=res.title,
                        severity="information" if res.ok else "error",
                    )

                self.call_from_thread(_apply)

            self.run_worker(_bg, thread=True, exclusive=True, group="cockpit-action")

        def on_button_pressed(self, event: Button.Pressed) -> None:
            bid = event.button.id
            mapping = {
                "btn-ready": "ready",
                "btn-sync": "sync",
                "btn-audit": "audit",
                "btn-doctor": "doctor",
                "btn-estop": "estop",
                "btn-skills-sync": "skills_sync",
                "btn-skills-check": "skills_check",
                "btn-coverage": "coverage",
                "btn-refs-sync": "refs_sync",
                "btn-test-dry": "test_dry",
                "btn-test-changed": "test_changed",
                "btn-test-all": "test_all",
                "btn-test-trend": "trend",
            }
            hw_mapping = {
                "btn-hw-doctor": "doctor_hw",
                "btn-export-hw": "export",
                "btn-hw-deploy": "deploy",
                "btn-hw-pipeline": "pipeline",
                "btn-hw-merge": "merge_bundles",
            }
            if bid in mapping:
                self.action_run_action(mapping[bid])
            elif bid in hw_mapping:
                self.action_run_hardware_action(hw_mapping[bid])
            elif bid in {
                "btn-control-config",
                "btn-test-config",
                "btn-artifact-config",
                "btn-hw-config",
            }:
                self.action_open_options_modal()
            elif bid == "btn-toggle-agent":
                self.action_toggle_agent()
            elif bid == "btn-artifact-harvest":
                self.action_artifact_harvest()
            elif bid == "btn-artifact-replay":
                self.action_artifact_replay()
            elif bid == "btn-artifact-cycle-preview":
                self.action_artifact_cycle_preview()
            elif bid == "btn-cycle-chaos":
                self.action_cycle_chaos()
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
                cmd = (
                    self._tests_mirror_command() if pane_id == "tests" else mirror_command(pane_id)
                )
                self._set_mirror_bar(cmd)
                self._sync_profiler_auto_timer(pane_id)
                self._request_tab_load(pane_id)

        def _set_mirror_bar(self, command: str) -> None:
            if not self.is_mounted:
                return
            matches = self.query("#cli-mirror-bar")
            if matches:
                matches.first(Static).update(f"$ {command}")

        def _set_worker_status(self, text: str) -> None:
            if not self.is_mounted:
                return
            matches = self.query("#worker-status")
            if matches:
                matches.first(Static).update(text)

    return MarionetteCockpitApp()
