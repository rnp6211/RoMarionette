"""Shared console, validation, and formatting helpers for the RoMarionette CLI."""

import sys
from pathlib import Path

import typer

from romarionette.core import DoctorCheck

_DEFAULT_WORKSPACE = Path(".")


def _encode_console_safe(text: str, encoding: str | None = None) -> str:
    """Replace characters unencodable on the active console stream instead of crashing."""
    chosen = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    try:
        return text.encode(chosen, errors="replace").decode(chosen, errors="replace")
    except LookupError:
        return text


def _echo_console_safe(text: str) -> None:
    typer.echo(_encode_console_safe(text))


def _print_checks(checks: list[DoctorCheck]) -> None:
    """Render doctor checks and exit non-zero if any check failed."""
    for check in checks:
        status = "OK" if check.ok else "FAIL"
        typer.echo(f"[{status}] {check.name}: {check.detail}")
    if any(not check.ok for check in checks):
        raise typer.Exit(code=1)


def _parse_cli_tier(tier: str | None) -> int | str | None:
    """Parse a CLI ``--tier`` string into the canonical tier representation."""
    if tier is None:
        return None
    normalized = tier.strip()
    if normalized in {"1", "2", "3"}:
        return int(normalized)
    if normalized in {"unit", "hil"}:
        return normalized
    raise ValueError(f"Invalid tier {tier!r}: expected one of unit, 1, 2, 3, hil.")


__all__ = [
    "_DEFAULT_WORKSPACE",
    "_echo_console_safe",
    "_encode_console_safe",
    "_parse_cli_tier",
    "_print_checks",
]
