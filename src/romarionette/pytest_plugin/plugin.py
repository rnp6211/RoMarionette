"""Thin pytest plugin for RoMarionette."""

import math
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from romarionette.core.harness import FakeSimBackend, MarionetteBagHelper, MarionetteSimHelper


def _extract_xyz(pose: Any) -> tuple[float, float, float]:
    """Extract ``(x, y, z)`` coordinates from a Pose-like object, mapping, or sequence."""
    if hasattr(pose, "x") and hasattr(pose, "y"):
        return (float(pose.x), float(pose.y), float(getattr(pose, "z", 0.0)))
    if isinstance(pose, Mapping) and "x" in pose and "y" in pose:
        return (float(pose["x"]), float(pose["y"]), float(pose.get("z", 0.0)))
    if isinstance(pose, Sequence) and not isinstance(pose, (str, bytes)) and len(pose) in (2, 3):
        z = float(pose[2]) if len(pose) == 3 else 0.0
        return (float(pose[0]), float(pose[1]), z)
    raise TypeError(f"Unsupported pose representation: {pose!r}")


class MarionetteAssertions:
    """Lightweight assertion helpers exposed via the ``marionette_assert`` fixture."""

    def pose_within(self, actual: Any, target: Any, tol_m: float = 0.03) -> bool:
        """Return whether ``actual`` is within ``tol_m`` meters of ``target``."""
        if tol_m < 0:
            raise ValueError(f"tol_m must be >= 0, got {tol_m!r}.")
        return math.dist(_extract_xyz(actual), _extract_xyz(target)) <= tol_m


def pytest_configure(config: Any) -> None:
    """Register RoMarionette custom pytest markers without manifest assumptions."""
    config.addinivalue_line(
        "markers",
        "marionette_covers(subsystem, contract, tier, priority=100): "
        "declare contract coverage and ordering priority",
    )


@pytest.fixture
def marionette_sim() -> MarionetteSimHelper:
    """Provide a fresh, Gazebo-free ``MarionetteSimHelper`` backed by ``FakeSimBackend``."""
    return MarionetteSimHelper(FakeSimBackend())


@pytest.fixture
def marionette_bag() -> MarionetteBagHelper:
    """Provide a fresh, in-memory ``MarionetteBagHelper``."""
    return MarionetteBagHelper()


@pytest.fixture
def marionette_assert() -> MarionetteAssertions:
    """Provide lightweight spatial assertion helpers for tests."""
    return MarionetteAssertions()
