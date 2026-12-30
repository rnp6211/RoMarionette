"""Cohesive Marionette TUI theme tokens and pure-Python CSS builder (zero textual import)."""

from __future__ import annotations

from typing import Literal

ROLE_ACCENTS: dict[str, str] = {
    "robot": "#38bdf8",
    "client": "#a78bfa",
}

CANVAS_BG = "#0b0f14"
SURFACE_BG = "#111821"
LOG_BG = "#080b10"
BORDER_IDLE = "#243040"
TEXT_PRIMARY = "#e2e8f0"
TEXT_MUTED = "#94a3b8"
BTN_BG = "#161f2c"
BTN_FG = "#cbd5e1"
DANGER_BG = "#3b1219"
DANGER_FG = "#fca5a5"
DANGER_FOCUS_BG = "#ef4444"


def build_cockpit_css(role: Literal["robot", "client"] = "robot") -> str:
    """Build the disciplined Marionette Textual CSS for the given cockpit role."""
    accent = ROLE_ACCENTS[role]
    return f"""
Screen {{
    background: {CANVAS_BG};
    color: {TEXT_PRIMARY};
}}
Header {{
    background: {SURFACE_BG};
    color: {TEXT_PRIMARY};
}}
Footer {{
    background: {SURFACE_BG};
    color: {TEXT_MUTED};
}}
Tabs {{
    background: {SURFACE_BG};
}}
Tab {{
    color: {TEXT_MUTED};
    background: {SURFACE_BG};
}}
Tab.-active {{
    color: {accent};
    text-style: bold;
}}
Underline > .underline--bar {{
    color: {accent};
}}
.tab-hint {{
    background: {SURFACE_BG};
    color: {TEXT_MUTED};
    padding: 0 1;
    margin: 0 0 1 0;
    height: 1;
}}
.toolbar {{
    height: auto;
    padding: 0 1;
    margin: 0 0 1 0;
    background: {CANVAS_BG};
}}
Button.cmd-btn {{
    background: {BTN_BG};
    color: {BTN_FG};
    border: none;
    height: 1;
    width: auto;
    min-width: 0;
    padding: 0 2;
    margin-right: 1;
    content-align: center middle;
    text-align: center;
}}
Button.cmd-btn:hover {{
    background: {BORDER_IDLE};
    color: {TEXT_PRIMARY};
}}
Button.cmd-btn:focus {{
    background: {accent};
    color: {CANVAS_BG};
    text-style: bold;
}}
Button.cmd-btn-danger {{
    background: {DANGER_BG};
    color: {DANGER_FG};
}}
Button.cmd-btn-danger:hover {{
    background: #5c1923;
    color: #fecaca;
}}
Button.cmd-btn-danger:focus {{
    background: {DANGER_FOCUS_BG};
    color: #ffffff;
    text-style: bold;
}}
.panel-title {{
    color: {accent};
    text-style: bold;
    margin: 0 0 0 1;
}}
.spark-box {{
    border: round {BORDER_IDLE};
    background: {SURFACE_BG};
    padding: 0 1;
    margin: 0 1 1 1;
    height: auto;
}}
DataTable {{
    height: 1fr;
    margin: 0 1;
    border: round {BORDER_IDLE};
    background: {CANVAS_BG};
}}
DataTable:focus {{
    border: round {accent};
}}
RichLog {{
    height: 9;
    margin: 0 1;
    border: round {BORDER_IDLE};
    background: {LOG_BG};
}}
RichLog:focus {{
    border: round {accent};
}}
Input {{
    margin: 0 1;
    border: round {BORDER_IDLE};
    background: {LOG_BG};
}}
Input:focus {{
    border: round {accent};
}}
.preview-box {{
    border: round {BORDER_IDLE};
    background: {LOG_BG};
    padding: 0 1;
    margin: 0 1;
    height: 9;
}}
.preview-box:focus {{
    border: round {accent};
}}
#status-row {{
    height: 2;
    background: {SURFACE_BG};
    border-top: solid {accent};
    padding: 0 1;
    align: left middle;
}}
#cli-mirror-bar {{
    width: 1fr;
    color: {accent};
    text-style: bold;
}}
#worker-status {{
    width: auto;
    color: {TEXT_MUTED};
    padding-left: 2;
}}
HelpScreen, ClientHelpScreen {{
    align: center middle;
    background: rgba(2, 6, 23, 0.85);
}}
#help-dialog {{
    width: 72;
    height: auto;
    border: round {accent};
    background: {SURFACE_BG};
    padding: 1 2;
}}
#help-title {{
    color: {accent};
    text-style: bold;
    margin-bottom: 1;
}}
TestOptionsModal, HardwareOptionsModal, AgentOptionsModal, CompareOptionsModal {{
    align: center middle;
    background: rgba(2, 6, 23, 0.85);
}}
.opt-dialog {{
    width: 92;
    height: auto;
    border: round {accent};
    background: {SURFACE_BG};
    padding: 1 2;
}}
#modal-title {{
    color: {accent};
    text-style: bold;
    margin-bottom: 1;
}}
.opt-row {{
    height: auto;
    margin-bottom: 1;
    align: left middle;
}}
.opt-row Label {{
    width: 9;
    color: {TEXT_MUTED};
    padding-top: 1;
}}
.opt-row Select, .opt-row Input {{
    width: 1fr;
    margin-right: 1;
}}
.opt-row Checkbox {{
    width: auto;
    margin-right: 2;
}}
#modal-preview {{
    background: {LOG_BG};
    color: {accent};
    border: round {BORDER_IDLE};
    padding: 0 1;
    margin: 0 0 1 0;
}}
#modal-error {{
    color: {DANGER_FG};
    height: auto;
}}
.opt-actions {{
    height: auto;
    align: right middle;
    margin-top: 1;
}}
"""


__all__ = ["ROLE_ACCENTS", "build_cockpit_css"]
