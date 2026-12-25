"""Optional 5-tab Textual cockpit shell with lazy ``textual`` import."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar, Protocol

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


def mirror_command(tab_id: str) -> str:
    """Return the equivalent CLI command mirrored in the bottom status bar."""
    return _TAB_BY_ID[tab_id].DEFAULT_CLI_COMMAND


def launch_tui(workspace_root: Path) -> None:
    """Lazily import ``textual`` and launch the 5-tab Marionette cockpit."""
    try:
        from textual.app import App, ComposeResult
        from textual.binding import Binding
        from textual.widgets import Footer, Header, Static, TabbedContent, TabPane
    except ImportError as exc:
        raise RuntimeError("Install optional dependency: pip install 'romarionette[tui]'") from exc

    class MarionetteCockpitApp(App[None]):
        """Thin 5-tab Textual cockpit delegating all logic to ``romarionette.core``."""

        TITLE = "Marionette Cockpit"
        BINDINGS: ClassVar[list[Binding]] = [
            Binding(str(index), f"select_tab('{tab.TAB_ID}')", tab.TAB_TITLE)
            for index, tab in enumerate(TABS, start=1)
        ]

        def compose(self) -> ComposeResult:
            yield Header()
            with TabbedContent(initial=TABS[0].TAB_ID):
                for tab in TABS:
                    with TabPane(tab.TAB_TITLE, id=tab.TAB_ID):
                        yield Static(tab.build_summary(workspace_root), id=f"summary-{tab.TAB_ID}")
            yield Static(f"CLI: {mirror_command(TABS[0].TAB_ID)}", id="cli-mirror-bar")
            yield Footer()

        def action_select_tab(self, tab_id: str) -> None:
            self.query_one(TabbedContent).active = tab_id
            self._update_mirror_bar(tab_id)

        def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
            pane_id = event.pane.id
            if pane_id is not None and pane_id in _TAB_BY_ID:
                self._update_mirror_bar(pane_id)

        def _update_mirror_bar(self, tab_id: str) -> None:
            self.query_one("#cli-mirror-bar", Static).update(f"CLI: {mirror_command(tab_id)}")

    MarionetteCockpitApp().run()


__all__ = ["TABS", "TabViewModel", "launch_tui", "mirror_command"]
