"""Pytest marker helpers for Marionette contract coverage and chaos tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, overload

import pytest

from romarionette.core.testing.runner import WAVE_ORDER
from romarionette.core.workspace.schema import parse_priority


def marionette_covers(
    subsystem: str,
    contract: str,
    tier: int | str | None = None,
    priority: int | str | None = None,
    *,
    wave: str | None = None,
    stage: str | None = None,
) -> pytest.MarkDecorator:
    """Declare contract coverage metadata (inheriting omitted fields from marionette.yaml)."""
    parsed_priority = parse_priority(priority) if priority is not None else None
    if wave is not None and wave not in WAVE_ORDER:
        raise ValueError(f"Unknown wave {wave!r}: expected one of {WAVE_ORDER}.")
    return pytest.mark.marionette_covers(
        subsystem=subsystem,
        contract=contract,
        tier=tier,
        priority=parsed_priority,
        wave=wave,
        stage=stage,
    )


@overload
def marionette_chaos(func: Callable[..., Any]) -> Callable[..., Any]: ...


@overload
def marionette_chaos(
    profile: str | None = None,
) -> pytest.MarkDecorator: ...


def marionette_chaos(
    func_or_profile: Callable[..., Any] | str | None = None,
    *,
    profile: str | None = None,
) -> Any:
    """Mark a test as exercising the Marionette Chaos Engine (bare or with optional profile)."""
    if callable(func_or_profile):
        return pytest.mark.marionette_chaos(func_or_profile)
    chosen = profile if profile is not None else func_or_profile
    if chosen is not None:
        return pytest.mark.marionette_chaos(profile=chosen)
    return pytest.mark.marionette_chaos


__all__ = ["marionette_chaos", "marionette_covers"]
