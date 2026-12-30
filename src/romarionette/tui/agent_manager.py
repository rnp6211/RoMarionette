"""Managed background subprocess wrapper for ``romarionette agent`` and ``mock-agent``."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from romarionette.tui.tabs.control import ActionResult


@dataclass(frozen=True, slots=True)
class AgentOptions:
    """Configurable CLI options for launching a managed local Agent subprocess."""

    mode: Literal["agent", "mock-agent"] = "agent"
    profile: Literal["sim", "hw"] = "sim"
    host: str = "127.0.0.1"
    port: int = 8081
    chaos_profile: str | None = None
    chaos_seed: int | None = None


def build_agent_cli_command(
    opts: AgentOptions,
    workspace_root: Path | None = None,
) -> list[str]:
    """Build the argv list invoking ``romarionette agent`` or ``mock-agent --serve``."""
    cmd = [sys.executable, "-m", "romarionette"]
    if opts.mode == "mock-agent":
        cmd.extend(["mock-agent", "--serve", "--host", opts.host, "--port", str(opts.port)])
    else:
        cmd.extend(
            ["agent", "--profile", opts.profile, "--host", opts.host, "--port", str(opts.port)]
        )
        if opts.chaos_profile:
            cmd.extend(["--chaos", opts.chaos_profile])
        if opts.chaos_seed is not None:
            cmd.extend(["--chaos-seed", str(opts.chaos_seed)])
    if workspace_root is not None:
        cmd.extend(["--path", str(workspace_root)])
    return cmd


def format_agent_cli_preview(opts: AgentOptions) -> str:
    """Render a compact human-readable ``romarionette`` command preview."""
    if opts.mode == "mock-agent":
        return f"romarionette mock-agent --serve --host {opts.host} --port {opts.port}"
    parts = [
        "romarionette",
        "agent",
        "--profile",
        opts.profile,
        "--host",
        opts.host,
        "--port",
        str(opts.port),
    ]
    if opts.chaos_profile:
        parts.extend(["--chaos", opts.chaos_profile])
    if opts.chaos_seed is not None:
        parts.extend(["--chaos-seed", str(opts.chaos_seed)])
    return " ".join(parts)


class AgentProcessManager:
    """Track, start, and cleanly terminate a single managed Agent subprocess for the TUI."""

    def __init__(
        self,
        workspace_root: Path,
        *,
        popen_factory: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self._workspace_root = workspace_root
        self._popen_factory = popen_factory
        self._proc: Any = None
        self._active_opts: AgentOptions | None = None

    @property
    def is_running(self) -> bool:
        """Return True while the managed child process is alive."""
        if self._proc is None:
            return False
        if self._proc.poll() is not None:
            self._proc = None
            self._active_opts = None
            return False
        return True

    @property
    def base_url(self) -> str | None:
        """Return the loopback/host HTTP base URL for the running agent, or ``None``."""
        if not self.is_running or self._active_opts is None:
            return None
        connect_host = (
            "127.0.0.1" if self._active_opts.host == "0.0.0.0" else self._active_opts.host
        )
        return f"http://{connect_host}:{self._active_opts.port}"

    def start(self, opts: AgentOptions) -> ActionResult:
        """Launch the configured agent subprocess if none is currently running."""
        cli_cmd = format_agent_cli_preview(opts)
        if self.is_running:
            return ActionResult(
                ok=False,
                cli_command=cli_cmd,
                title="Start Agent",
                output=f"Agent is already running at {self.base_url}. Stop it first.",
            )
        argv = build_agent_cli_command(opts, self._workspace_root)
        try:
            self._proc = self._popen_factory(
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self._active_opts = opts
        except OSError as exc:
            self._proc = None
            self._active_opts = None
            return ActionResult(
                ok=False,
                cli_command=cli_cmd,
                title="Start Agent",
                output=f"Failed to start agent: {exc}",
            )
        return ActionResult(
            ok=True,
            cli_command=cli_cmd,
            title="Start Agent",
            output=f"Started {opts.mode} at {self.base_url} ($ {cli_cmd})",
        )

    def stop(self) -> ActionResult:
        """Gracefully terminate the managed agent subprocess (kill fallback on timeout)."""
        if self._proc is None:
            return ActionResult(
                ok=True,
                cli_command="romarionette agent",
                title="Stop Agent",
                output="No managed agent running.",
            )
        proc = self._proc
        url = self.base_url or "agent"
        self._proc = None
        self._active_opts = None
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
        except OSError as exc:
            return ActionResult(
                ok=False,
                cli_command="romarionette agent",
                title="Stop Agent",
                output=f"Error stopping agent ({url}): {exc}",
            )
        return ActionResult(
            ok=True,
            cli_command="romarionette agent",
            title="Stop Agent",
            output=f"Stopped managed agent ({url}).",
        )


__all__ = [
    "AgentOptions",
    "AgentProcessManager",
    "build_agent_cli_command",
    "format_agent_cli_preview",
]
