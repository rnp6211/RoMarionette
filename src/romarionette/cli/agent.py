"""Agent, mock-agent, and client helper CLI commands."""

import json
from pathlib import Path
from typing import Annotated

import typer

from romarionette.agent.mock_agent import MockAgent
from romarionette.agent.server import create_agent_app, format_agent_qr, serve_agent
from romarionette.cli.common import _DEFAULT_WORKSPACE
from romarionette.core import load_workspace_config
from romarionette.core.sim.chaos import resolve_agent_chaos_config

client_app = typer.Typer(help="Manage client-side runtime helpers.", no_args_is_help=True)


def agent(
    profile: Annotated[str, typer.Option("--profile", help="Agent execution profile.")] = "sim",
    host: Annotated[str, typer.Option("--host", help="Agent HTTP listen host.")] = "0.0.0.0",
    port: Annotated[int, typer.Option("--port", help="Agent HTTP listen port.")] = 8081,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print pairing QR code and exit without launching.")
    ] = False,
    client_dist: Annotated[
        Path | None,
        typer.Option("--client-dist", help="Optional directory containing built PWA assets."),
    ] = None,
    chaos: Annotated[
        str | None,
        typer.Option("--chaos", help="Chaos profile name or JSON AgentLinkChaosConfig."),
    ] = None,
    chaos_seed: Annotated[
        int | None,
        typer.Option("--chaos-seed", help="Override deterministic seed for agent link chaos."),
    ] = None,
) -> None:
    """Run the Marionette target/companion agent."""
    try:
        config = load_workspace_config(path / "marionette.yaml")
    except (FileNotFoundError, ValueError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    try:
        chaos_config = resolve_agent_chaos_config(
            chaos,
            seed=chaos_seed,
            workspace_config=config,
        )
    except (TypeError, ValueError) as exc:
        raise typer.BadParameter(str(exc), param_hint="--chaos") from exc

    typer.echo(format_agent_qr(f"http://localhost:{port}"))
    if dry_run:
        return

    try:
        agent_kwargs: dict[str, object] = {"profile": profile}
        if client_dist is not None:
            agent_kwargs["client_dist_dir"] = client_dist
        if chaos_config is not None:
            agent_kwargs["chaos_config"] = chaos_config
        asgi_app = create_agent_app(path, **agent_kwargs)
        typer.echo(f"Serving agent for {config.project} on http://{host}:{port} ...")
        serve_agent(asgi_app, host=host, port=port)
    except RuntimeError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


def mock_agent(
    deadman_ms: Annotated[
        int, typer.Option("--deadman-ms", help="Deadman lease timeout in milliseconds.")
    ] = 200,
    ticks: Annotated[
        int, typer.Option("--ticks", help="Number of synthetic sim-time steps to emit.")
    ] = 3,
    bag: Annotated[
        Path | None, typer.Option("--bag", help="Optional JSONL recording to replay.")
    ] = None,
    host: Annotated[str, typer.Option("--host", help="Mock server listen host.")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="Mock server listen port.")] = 8081,
    serve: Annotated[
        bool, typer.Option("--serve", help="Run a live HTTP/WebSocket mock server via uvicorn.")
    ] = False,
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    client_dist: Annotated[
        Path | None,
        typer.Option("--client-dist", help="Optional directory containing built PWA assets."),
    ] = None,
) -> None:
    """Run a mocked Marionette agent for local verification."""
    if serve:
        typer.echo(format_agent_qr(f"http://{host}:{port}"))
        try:
            asgi_app = create_agent_app(
                path,
                profile="mock",
                deadman_timeout_s=deadman_ms / 1000.0,
                bag_path=bag,
                client_dist_dir=client_dist,
            )
            serve_agent(asgi_app, host=host, port=port)
        except (FileNotFoundError, RuntimeError, ValueError) as exc:
            typer.echo(f"Error: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        return
    try:
        if ticks < 0:
            raise ValueError("Ticks must be non-negative.")
        mock = MockAgent(deadman_timeout_s=deadman_ms / 1000.0)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    for step in range(ticks):
        sim_time = round(step * 0.1, 4)
        typer.echo(json.dumps(mock.telemetry_snapshot(sim_time)))


@client_app.command("dev")
def client_dev(
    target: Annotated[
        str, typer.Option("--target", help="Agent base URL to proxy to.")
    ] = "http://localhost:8081",
    path: Annotated[
        Path, typer.Option("--path", help="Workspace root directory.")
    ] = _DEFAULT_WORKSPACE,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print resolved proxy target and exit.")
    ] = False,
) -> None:
    """Start local client development helpers."""
    _ = dry_run
    typer.echo(f"Client proxy target: {target} (workspace: {path})")


def register_agent_commands(app: typer.Typer) -> None:
    app.add_typer(client_app, name="client")
    app.command("agent")(agent)
    app.command("mock-agent")(mock_agent)
