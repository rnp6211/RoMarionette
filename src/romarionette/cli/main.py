"""Thin Typer CLI entrypoint for RoMarionette."""

from pathlib import Path
from typing import Annotated

import typer

from romarionette import __version__
from romarionette.cli.agent import client_app, register_agent_commands
from romarionette.cli.common import _DEFAULT_WORKSPACE, _encode_console_safe
from romarionette.cli.hardware import register_hardware_commands
from romarionette.cli.testing import register_testing_commands
from romarionette.cli.workspace import (
    refs_app,
    register_workspace_commands,
    skills_app,
)
from romarionette.tui import launch_tui

app = typer.Typer(
    name="romarionette",
    help="Control plane, deterministic test harness, profiler, and hardware exporter for ROS 2 robotics.",
    no_args_is_help=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"romarionette {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the romarionette version and exit.",
    ),
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory for default UI launch.")
    ] = _DEFAULT_WORKSPACE,
    role: Annotated[
        str | None, typer.Option("--role", help="Optional TUI role override (robot or client).")
    ] = None,
) -> None:
    """RoMarionette control-plane CLI (launches the interactive TUI when invoked with no command)."""
    if ctx.invoked_subcommand is None:
        try:
            if role is not None:
                launch_tui(path, role=role)
            else:
                launch_tui(path)
        except (RuntimeError, ValueError) as exc:
            typer.echo(
                f"Error: {exc}\nTip: run 'romarionette --help' for CLI commands.",
                err=True,
            )
            raise typer.Exit(code=1) from exc


@app.command("ui")
def ui(
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    role: Annotated[
        str | None, typer.Option("--role", help="Optional TUI role override (robot or client).")
    ] = None,
) -> None:
    """Launch the interactive terminal UI."""
    try:
        if role is not None:
            launch_tui(path, role=role)
        else:
            launch_tui(path)
    except (RuntimeError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


register_workspace_commands(app)
register_testing_commands(app)
register_agent_commands(app)
register_hardware_commands(app)

__all__ = [
    "_encode_console_safe",
    "app",
    "client_app",
    "launch_tui",
    "refs_app",
    "skills_app",
]
