"""Pytest marker helpers for Marionette contract coverage."""

import pytest

from romarionette.core.testing.runner import WAVE_ORDER
from romarionette.core.workspace.schema import parse_priority


def covers(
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


__all__ = ["covers"]
