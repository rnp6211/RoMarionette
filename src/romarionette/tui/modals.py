"""Reusable Textual CLI-option configuration modals with live command preview."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from romarionette.tui.tabs.hardware import HardwareOptions, build_hardware_cli_command


@dataclass(frozen=True, slots=True)
class TestOptions:
    """Full CLI option state for ``romarionette test``."""

    tier: str | None = None
    suite: str | None = None
    stage: str | None = None
    backend: str | None = None
    chaos_profile: str | None = None
    chaos_seed: int | None = None
    retries: int = 0
    changed: bool = False
    attach: bool = False
    fail_fast: bool = False
    dry_run: bool = True
    render_media: bool = False
    profile: str | None = None
    require_expectations: str | None = None


def build_test_options_cli(opts: TestOptions) -> str:
    """Format a ``TestOptions`` instance as the equivalent ``romarionette test`` command."""
    parts = ["romarionette", "test"]
    if opts.tier:
        parts.extend(["--tier", opts.tier])
    if opts.suite:
        parts.extend(["--suite", opts.suite])
    if opts.stage:
        parts.extend(["--stage", opts.stage])
    if opts.backend:
        parts.extend(["--backend", opts.backend])
    if opts.chaos_profile:
        parts.extend(["--chaos", opts.chaos_profile])
    if opts.chaos_seed is not None:
        parts.extend(["--chaos-seed", str(opts.chaos_seed)])
    if opts.retries > 0:
        parts.extend(["--retries", str(opts.retries)])
    if opts.changed:
        parts.append("--changed")
    if opts.attach:
        parts.append("--attach")
    if opts.fail_fast:
        parts.append("--fail-fast")
    if opts.dry_run:
        parts.append("--dry-run")
    if opts.render_media:
        parts.append("--render-media")
    if opts.profile:
        parts.extend(["--profile", opts.profile])
    if opts.require_expectations:
        parts.extend(["--require-expectations", opts.require_expectations])
    return " ".join(parts)


def make_test_options_modal(
    current: TestOptions,
    *,
    suites: list[str],
    chaos_profiles: list[str],
) -> Any:
    """Lazily build the Textual ``TestOptionsModal`` returning ``(action, TestOptions) | None``."""
    from textual.app import ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.screen import ModalScreen
    from textual.widgets import Button, Checkbox, Input, Label, Select, Static

    tier_opts = [("all", "__none__"), *[(t, t) for t in ("unit", "1", "2", "3", "hil")]]
    suite_opts = [("(all suites)", "__none__"), *[(s, s) for s in suites]]
    backend_opts = [("auto", "__none__"), ("fake", "fake"), ("ros2", "ros2")]
    chaos_opts = [("none", "__none__"), *[(c, c) for c in chaos_profiles]]
    expect_opts = [("default", "__none__"), *[(e, e) for e in ("off", "warn", "error")]]

    def _sel_val(val: Any) -> str | None:
        if val is None or val is Select.BLANK or val == "__none__":
            return None
        return str(val)

    class TestOptionsModal(ModalScreen[tuple[str, TestOptions] | None]):
        BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "cancel", "Cancel")]

        def compose(self) -> ComposeResult:
            with Vertical(id="modal-dialog", classes="opt-dialog"):
                yield Static("Configure: romarionette test", id="modal-title")
                with Horizontal(classes="opt-row"):
                    yield Label("Tier")
                    yield Select(tier_opts, value=current.tier or "__none__", id="opt-tier")
                    yield Label("Suite")
                    yield Select(suite_opts, value=current.suite or "__none__", id="opt-suite")
                with Horizontal(classes="opt-row"):
                    yield Label("Backend")
                    yield Select(
                        backend_opts, value=current.backend or "__none__", id="opt-backend"
                    )
                    yield Label("Chaos")
                    yield Select(
                        chaos_opts, value=current.chaos_profile or "__none__", id="opt-chaos"
                    )
                with Horizontal(classes="opt-row"):
                    yield Label("Stage")
                    yield Input(value=current.stage or "", placeholder="optional", id="opt-stage")
                    yield Label("Seed")
                    yield Input(
                        value="" if current.chaos_seed is None else str(current.chaos_seed),
                        placeholder="int",
                        id="opt-seed",
                    )
                with Horizontal(classes="opt-row"):
                    yield Label("Retries")
                    yield Input(value=str(current.retries), placeholder="0", id="opt-retries")
                    yield Label("Expect")
                    yield Select(
                        expect_opts,
                        value=current.require_expectations or "__none__",
                        id="opt-expect",
                    )
                with Horizontal(classes="opt-row"):
                    yield Checkbox("--changed", value=current.changed, id="opt-changed")
                    yield Checkbox("--attach", value=current.attach, id="opt-attach")
                    yield Checkbox("--fail-fast", value=current.fail_fast, id="opt-fail-fast")
                    yield Checkbox("--dry-run", value=current.dry_run, id="opt-dry-run")
                with Horizontal(classes="opt-row"):
                    yield Checkbox("--render-media", value=current.render_media, id="opt-render")
                    yield Checkbox(
                        "--profile deep", value=(current.profile == "deep"), id="opt-deep"
                    )
                yield Static(build_test_options_cli(current), id="modal-preview")
                yield Static("", id="modal-error")
                with Horizontal(classes="opt-actions"):
                    yield Button("Run Now", id="opt-run", classes="cmd-btn")
                    yield Button("Save to Tab", id="opt-save", classes="cmd-btn")
                    yield Button("Cancel [Esc]", id="opt-cancel", classes="cmd-btn")

        def _collect(self) -> tuple[TestOptions | None, str]:
            seed_raw = self.query_one("#opt-seed", Input).value.strip()
            chaos_seed: int | None = None
            if seed_raw:
                try:
                    chaos_seed = int(seed_raw)
                except ValueError:
                    return None, "Invalid --chaos-seed: must be an integer."
            retries_raw = self.query_one("#opt-retries", Input).value.strip() or "0"
            try:
                retries = int(retries_raw)
                if retries < 0:
                    raise ValueError
            except ValueError:
                return None, "Invalid --retries: must be an integer >= 0."
            stage_raw = self.query_one("#opt-stage", Input).value.strip() or None
            opts = TestOptions(
                tier=_sel_val(self.query_one("#opt-tier", Select).value),
                suite=_sel_val(self.query_one("#opt-suite", Select).value),
                stage=stage_raw,
                backend=_sel_val(self.query_one("#opt-backend", Select).value),
                chaos_profile=_sel_val(self.query_one("#opt-chaos", Select).value),
                chaos_seed=chaos_seed,
                retries=retries,
                changed=self.query_one("#opt-changed", Checkbox).value,
                attach=self.query_one("#opt-attach", Checkbox).value,
                fail_fast=self.query_one("#opt-fail-fast", Checkbox).value,
                dry_run=self.query_one("#opt-dry-run", Checkbox).value,
                render_media=self.query_one("#opt-render", Checkbox).value,
                profile="deep" if self.query_one("#opt-deep", Checkbox).value else None,
                require_expectations=_sel_val(self.query_one("#opt-expect", Select).value),
            )
            return opts, ""

        def _refresh_preview(self) -> None:
            opts, err = self._collect()
            self.query_one("#modal-error", Static).update(err)
            if opts is not None:
                self.query_one("#modal-preview", Static).update(f"$ {build_test_options_cli(opts)}")

        def on_select_changed(self, _event: Select.Changed) -> None:
            self._refresh_preview()

        def on_checkbox_changed(self, _event: Checkbox.Changed) -> None:
            self._refresh_preview()

        def on_input_changed(self, _event: Input.Changed) -> None:
            self._refresh_preview()

        def action_cancel(self) -> None:
            self.dismiss(None)

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "opt-cancel":
                self.dismiss(None)
                return
            opts, err = self._collect()
            if opts is None:
                self.query_one("#modal-error", Static).update(err)
                return
            if event.button.id == "opt-run":
                self.dismiss(("run", opts))
            elif event.button.id == "opt-save":
                self.dismiss(("save", opts))

    return TestOptionsModal()


def make_hardware_options_modal(
    current: HardwareOptions,
    *,
    robots: list[str],
    chaos_profiles: list[str],
) -> Any:
    """Lazily build the Textual ``HardwareOptionsModal`` returning ``(action, HardwareOptions) | None``."""
    from textual.app import ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.screen import ModalScreen
    from textual.widgets import Button, Checkbox, Input, Label, Select, Static

    robot_opts = [("(all robots)", "__none__"), *[(r, r) for r in robots]]
    fmt_opts = [("bundle", "bundle"), ("docker", "docker")]
    chaos_opts = [("none", "__none__"), *[(c, c) for c in chaos_profiles]]
    backend_opts = [("auto", "__none__"), ("fake", "fake"), ("ros2", "ros2")]

    def _sel_val(val: Any) -> str | None:
        if val is None or val is Select.BLANK or val == "__none__":
            return None
        return str(val)

    class HardwareOptionsModal(ModalScreen[tuple[str, HardwareOptions] | None]):
        BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "cancel", "Cancel")]

        def compose(self) -> ComposeResult:
            with Vertical(id="modal-dialog", classes="opt-dialog"):
                yield Static("Configure: Hardware Export / Deploy / Pipeline", id="modal-title")
                with Horizontal(classes="opt-row"):
                    yield Label("Robot")
                    yield Select(robot_opts, value=current.robot_id or "__none__", id="hw-robot")
                    yield Label("Format")
                    yield Select(fmt_opts, value=current.fmt, id="hw-fmt")
                with Horizontal(classes="opt-row"):
                    yield Label("Stages")
                    yield Input(value=current.stages, id="hw-stages")
                    yield Label("Output")
                    yield Input(value=current.output_dir, id="hw-output")
                with Horizontal(classes="opt-row"):
                    yield Label("Chaos")
                    yield Select(
                        chaos_opts, value=current.chaos_profile or "__none__", id="hw-chaos"
                    )
                    yield Label("Backend")
                    yield Select(backend_opts, value=current.backend or "__none__", id="hw-backend")
                with Horizontal(classes="opt-row"):
                    yield Checkbox("--verify", value=current.verify, id="hw-verify")
                    yield Checkbox("--verify-arch", value=current.verify_arch, id="hw-verify-arch")
                    yield Checkbox("--execute", value=current.execute_deploy, id="hw-execute")
                    yield Checkbox("--rollback", value=current.rollback, id="hw-rollback")
                yield Static(
                    f"$ {build_hardware_cli_command('export', current)}", id="modal-preview"
                )
                with Horizontal(classes="opt-actions"):
                    yield Button("Save to Tab", id="hw-save", classes="cmd-btn")
                    yield Button("Run Export", id="hw-run-export", classes="cmd-btn")
                    yield Button("Run Pipeline", id="hw-run-pipeline", classes="cmd-btn")
                    yield Button("Cancel [Esc]", id="hw-cancel", classes="cmd-btn")

        def _collect(self) -> HardwareOptions:
            fmt_raw = _sel_val(self.query_one("#hw-fmt", Select).value) or "bundle"
            return HardwareOptions(
                robot_id=_sel_val(self.query_one("#hw-robot", Select).value),
                fmt="docker" if fmt_raw == "docker" else "bundle",
                verify=self.query_one("#hw-verify", Checkbox).value,
                verify_arch=self.query_one("#hw-verify-arch", Checkbox).value,
                execute_deploy=self.query_one("#hw-execute", Checkbox).value,
                rollback=self.query_one("#hw-rollback", Checkbox).value,
                stages=self.query_one("#hw-stages", Input).value.strip()
                or "preflight,hil,export,deploy",
                chaos_profile=_sel_val(self.query_one("#hw-chaos", Select).value),
                backend=_sel_val(self.query_one("#hw-backend", Select).value),
                output_dir=self.query_one("#hw-output", Input).value.strip()
                or ".marionette/exports",
            )

        def _refresh_preview(self) -> None:
            opts = self._collect()
            self.query_one("#modal-preview", Static).update(
                f"$ {build_hardware_cli_command('export', opts)}"
            )

        def on_select_changed(self, _event: Select.Changed) -> None:
            self._refresh_preview()

        def on_checkbox_changed(self, _event: Checkbox.Changed) -> None:
            self._refresh_preview()

        def on_input_changed(self, _event: Input.Changed) -> None:
            self._refresh_preview()

        def action_cancel(self) -> None:
            self.dismiss(None)

        def on_button_pressed(self, event: Button.Pressed) -> None:
            if event.button.id == "hw-cancel":
                self.dismiss(None)
                return
            opts = self._collect()
            if event.button.id == "hw-save":
                self.dismiss(("save", opts))
            elif event.button.id == "hw-run-export":
                self.dismiss(("export", opts))
            elif event.button.id == "hw-run-pipeline":
                self.dismiss(("pipeline", opts))

    return HardwareOptionsModal()
