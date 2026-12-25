"""Pytest marker helpers for Marionette contract coverage."""

import pytest

from romarionette.core.schema import DEFAULT_PRIORITY, parse_priority


def covers(
    subsystem: str,
    contract: str,
    tier: int | str,
    priority: int | str = DEFAULT_PRIORITY,
) -> pytest.MarkDecorator:
    """Declare contract coverage metadata and ordering priority on a pytest test."""
    parsed_priority = parse_priority(priority)
    return pytest.mark.marionette_covers(
        subsystem=subsystem,
        contract=contract,
        tier=tier,
        priority=parsed_priority,
    )


__all__ = ["covers"]
