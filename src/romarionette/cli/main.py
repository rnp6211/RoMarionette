"""Thin Typer CLI entrypoint for RoMarionette."""

import typer

from romarionette import __version__

app = typer.Typer(
    name="romarionette",
    help="Control plane, deterministic test harness, profiler, and hardware exporter for ROS 2 robotics.",
    no_args_is_help=True,
)

refs_app = typer.Typer(
    help="Manage external reference repositories.",
    no_args_is_help=True,
)
client_app = typer.Typer(
    help="Manage client-side runtime helpers.",
    no_args_is_help=True,
)
app.add_typer(refs_app, name="refs")
app.add_typer(client_app, name="client")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"romarionette {__version__}")
        raise typer.Exit()


def _not_implemented(phase: str, command: str) -> None:
    typer.echo(f"{command} is not implemented yet (scheduled for {phase}).")
    raise typer.Exit(code=2)


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Show the romarionette version and exit.",
    ),
) -> None:
    """RoMarionette control-plane CLI."""


@app.command("ui")
def ui() -> None:
    """Launch the interactive terminal UI."""
    _not_implemented("Phase 5", "ui")


@app.command("init")
def init() -> None:
    """Initialize marionette.yaml and workspace scaffolding."""
    _not_implemented("Phase 1", "init")


@app.command("ready")
def ready() -> None:
    """Check workspace and simulation readiness."""
    _not_implemented("Phase 1", "ready")


@app.command("doctor")
def doctor() -> None:
    """Diagnose environment, manifest, and toolchain health."""
    _not_implemented("Phase 1", "doctor")


@app.command("sync")
def sync() -> None:
    """Synchronize managed blocks and generated workspace files."""
    _not_implemented("Phase 1", "sync")


@refs_app.command("sync")
def refs_sync() -> None:
    """Synchronize external reference repositories."""
    _not_implemented("Phase 1", "refs sync")


@app.command("audit")
def audit() -> None:
    """Audit workspace contracts, dependencies, and harness configuration."""
    _not_implemented("Phase 2", "audit")


@app.command("test")
def test() -> None:
    """Run deterministic simulation and verification suites."""
    _not_implemented("Phase 3", "test")


@app.command("coverage")
def coverage() -> None:
    """Inspect contract coverage matrix and orphan tests."""
    _not_implemented("Phase 2", "coverage")


@app.command("replay")
def replay() -> None:
    """Replay recorded scenarios and trace runs."""
    _not_implemented("Phase 4", "replay")


@app.command("harvest")
def harvest() -> None:
    """Harvest metrics and artifacts into the benchmark ledger."""
    _not_implemented("Phase 4", "harvest")


@app.command("agent")
def agent() -> None:
    """Run the Marionette target/companion agent."""
    _not_implemented("Phase 6", "agent")


@app.command("mock-agent")
def mock_agent() -> None:
    """Run a mocked Marionette agent for local verification."""
    _not_implemented("Phase 6", "mock-agent")


@client_app.command("dev")
def client_dev() -> None:
    """Start local client development helpers."""
    _not_implemented("Phase 6", "client dev")


@app.command("export")
def export() -> None:
    """Export hardware-ready deployment bundles."""
    _not_implemented("Phase 7", "export")


@app.command("deploy")
def deploy() -> None:
    """Deploy exported artifacts to a target robot or HIL rig."""
    _not_implemented("Phase 7", "deploy")
