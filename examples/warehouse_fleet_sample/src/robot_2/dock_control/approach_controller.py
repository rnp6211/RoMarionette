"""Proportional dock-zone approach controller."""

from __future__ import annotations

INPUT_TOPICS = ("/odom", "/vision/beacons")
OUTPUT_TOPIC = "/cmd_vel"


def compute_cmd_vel(
    current_xy: tuple[float, float],
    target_xy: tuple[float, float],
    *,
    gain: float = 1.0,
    max_speed: float = 0.5,
) -> tuple[float, float]:
    """Return clamped ``(vx, vy)`` velocity toward ``target_xy``."""
    dx = target_xy[0] - current_xy[0]
    dy = target_xy[1] - current_xy[1]
    vx = max(-max_speed, min(max_speed, gain * dx))
    vy = max(-max_speed, min(max_speed, gain * dy))
    return (vx, vy)
