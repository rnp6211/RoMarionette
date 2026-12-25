"""Thin pytest plugin for RoMarionette."""

from typing import Any


def pytest_configure(config: Any) -> None:
    """Register RoMarionette custom pytest markers without manifest assumptions."""
    config.addinivalue_line(
        "markers",
        "marionette_covers(subsystem, contract, tier, priority=100): "
        "declare contract coverage and ordering priority",
    )
