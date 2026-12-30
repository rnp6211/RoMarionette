"""Proportional dock-zone approach controller with beacon slip recovery."""

from __future__ import annotations

import math

INPUT_TOPICS = ("/odom", "/vision/beacons")
OUTPUT_TOPIC = "/cmd_vel"


def _wrap_angle(angle_rad: float) -> float:
    return math.atan2(math.sin(angle_rad), math.cos(angle_rad))


def estimate_slip_error(
    current_xy: tuple[float, float],
    target_xy: tuple[float, float],
    beacon_rel_xy: tuple[float, float],
    *,
    beacon_expected_offset_xy: tuple[float, float] = (1.0, 0.0),
) -> tuple[float, float]:
    """Return ``(odom_err_x - beacon_err_x, odom_err_y - beacon_err_y)`` slip estimate."""
    odom_dx = target_xy[0] - current_xy[0]
    odom_dy = target_xy[1] - current_xy[1]
    beacon_dx = beacon_rel_xy[0] - beacon_expected_offset_xy[0]
    beacon_dy = beacon_rel_xy[1] - beacon_expected_offset_xy[1]
    return (odom_dx - beacon_dx, odom_dy - beacon_dy)


def compute_cmd_vel(
    current_xy: tuple[float, float],
    target_xy: tuple[float, float],
    *,
    gain: float = 1.0,
    max_speed: float = 0.5,
    beacon_rel_xy: tuple[float, float] | None = None,
    beacon_expected_offset_xy: tuple[float, float] = (1.0, 0.0),
    min_effective_speed: float = 0.0,
) -> tuple[float, float]:
    """Return clamped ``(vx, vy)`` velocity toward ``target_xy``."""
    if beacon_rel_xy is not None:
        dx = beacon_rel_xy[0] - beacon_expected_offset_xy[0]
        dy = beacon_rel_xy[1] - beacon_expected_offset_xy[1]
    else:
        dx = target_xy[0] - current_xy[0]
        dy = target_xy[1] - current_xy[1]
    vx = max(-max_speed, min(max_speed, gain * dx))
    vy = max(-max_speed, min(max_speed, gain * dy))
    if min_effective_speed > 0.0:
        speed = math.hypot(vx, vy)
        if 0.0 < speed < min_effective_speed:
            scale = min(max_speed, min_effective_speed) / speed
            vx *= scale
            vy *= scale
    return (vx, vy)


def compute_slip_recovery_cmd(
    current_xy: tuple[float, float],
    target_xy: tuple[float, float],
    *,
    heading_yaw: float = 0.0,
    beacon_rel_xy: tuple[float, float] | None = None,
    beacon_expected_offset_xy: tuple[float, float] = (1.0, 0.0),
    gain: float = 1.0,
    yaw_gain: float = 2.5,
    max_speed: float = 0.5,
    max_wz: float = 1.8,
    min_effective_speed: float = 0.0,
    arrival_tol_m: float = 0.03,
) -> tuple[float, float]:
    """Compute unicycle ``(vx, wz)`` with closed-loop beacon slip recovery and deadzone floor."""
    if beacon_rel_xy is not None:
        dx = beacon_rel_xy[0] - beacon_expected_offset_xy[0]
        dy = beacon_rel_xy[1] - beacon_expected_offset_xy[1]
    else:
        dx = target_xy[0] - current_xy[0]
        dy = target_xy[1] - current_xy[1]

    dist = math.hypot(dx, dy)
    if dist <= arrival_tol_m:
        return (0.0, 0.0)

    desired_yaw = math.atan2(dy, dx)
    yaw_err = _wrap_angle(desired_yaw - heading_yaw)
    wz = max(-max_wz, min(max_wz, yaw_gain * yaw_err))

    if abs(yaw_err) > math.pi * 0.5:
        return (0.0, wz)

    speed = min(max_speed, gain * dist)
    if min_effective_speed > 0.0 and speed < min_effective_speed:
        speed = min(max_speed, min_effective_speed)
    return (speed, wz)


def compute_dock_recovery_vx(
    odom_x: float,
    *,
    target_x: float = 1.0,
    arrival_tol_m: float = 0.03,
    beacon_rel_x: float | None = None,
    beacon_expected_offset_x: float = 1.0,
    currently_docked: bool = False,
    reengage_tol_m: float = 0.06,
    slip_disagreement_tol_m: float = 0.12,
) -> float:
    """Compute signed forward velocity ``vx`` fusing fresh beacon range to cancel odom slip."""
    odom_err_x = target_x - odom_x
    if beacon_rel_x is not None:
        beacon_err_x = beacon_rel_x - beacon_expected_offset_x
        if abs(odom_err_x - beacon_err_x) > slip_disagreement_tol_m:
            err_x = beacon_err_x
        else:
            err_x = odom_err_x
    else:
        err_x = odom_err_x

    stop_tol = reengage_tol_m if currently_docked else arrival_tol_m
    if abs(err_x) <= stop_tol:
        return 0.0
    speed = min(0.5, max(0.05, abs(err_x) * 0.8))
    return math.copysign(speed, err_x)
