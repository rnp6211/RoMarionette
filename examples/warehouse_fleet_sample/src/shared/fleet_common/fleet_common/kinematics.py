"""Pure-Python 2D holonomic kinematics helpers for the warehouse fleet sample."""

from __future__ import annotations

import math


def step_pose(
    x: float,
    y: float,
    yaw: float,
    vx: float,
    vy: float,
    wz: float,
    dt: float,
) -> tuple[float, float, float]:
    """Integrate ``(x, y, yaw)`` forward by ``dt`` seconds."""
    return (x + vx * dt, y + vy * dt, yaw + wz * dt)


def distance_2d(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Return Euclidean distance between two 2D points."""
    return math.hypot(a[0] - b[0], a[1] - b[1])
