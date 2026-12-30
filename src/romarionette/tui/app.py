"""Optional dual Robot/Client Textual cockpit shell with lazy ``textual`` import."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from romarionette.core.workspace.workspace import detect_workspace_role
from romarionette.tui import client_tabs
from romarionette.tui.tabs import artifacts, control, dev_refs, hardware, profiler, tests


class TabViewModel(Protocol):
    """Contract shared by each thin TUI tab view-model module."""

    TAB_ID: str
    TAB_TITLE: str
    DEFAULT_CLI_COMMAND: str

    def build_summary(self, workspace_root: Path) -> str:
        """Render the tab's text summary for ``workspace_root``."""


TABS: tuple[TabViewModel, ...] = (control, tests, profiler, artifacts, hardware, dev_refs)
_TAB_BY_ID: dict[str, TabViewModel] = {tab.TAB_ID: tab for tab in TABS}
_TAB_IDS: tuple[str, ...] = tuple(tab.TAB_ID for tab in TABS)

CLIENT_TAB_IDS: tuple[str, ...] = tuple(item[0] for item in client_tabs.CLIENT_TAB_META)
_CLIENT_CLI_BY_ID: dict[str, str] = {item[0]: item[2] for item in client_tabs.CLIENT_TAB_META}


_SPINNER_FRAMES: tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")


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
        from romarionette.tui.client_app import _build_client_app

        return _build_client_app(workspace_root)
    from romarionette.tui.robot_app import _build_robot_app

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
