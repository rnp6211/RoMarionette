"""Multi-stage dock mission controller for the warehouse fleet sample."""

from __future__ import annotations

from fleet_common.kinematics import distance_2d, step_pose

from dock_control.approach_controller import compute_cmd_vel


class DockMissionController:
    """State machine: IDLE -> SEARCH -> APPROACH -> ALIGN -> DOCKED (or SAFE_IDLE)."""

    def __init__(self, target_xy: tuple[float, float], *, arrival_tol_m: float = 0.03) -> None:
        self.target_xy = target_xy
        self.arrival_tol_m = arrival_tol_m
        self.stage = "IDLE"
        self.pose: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.history: list[tuple[float, float, float]] = [self.pose]

    def start(self) -> None:
        self.stage = "SEARCH"

    def estop(self) -> None:
        self.stage = "SAFE_IDLE"

    def step(self, *, dt: float = 0.1, beacon_visible: bool = True) -> tuple[float, float]:
        if self.stage in {"IDLE", "SAFE_IDLE", "DOCKED"}:
            return (0.0, 0.0)
        if self.stage == "SEARCH":
            if beacon_visible:
                self.stage = "APPROACH"
            return (0.0, 0.0)

        dist = distance_2d((self.pose[0], self.pose[1]), self.target_xy)
        if dist <= self.arrival_tol_m:
            self.stage = "DOCKED"
            return (0.0, 0.0)
        if dist <= 0.15:
            self.stage = "ALIGN"

        vx, vy = compute_cmd_vel((self.pose[0], self.pose[1]), self.target_xy)
        self.pose = step_pose(self.pose[0], self.pose[1], self.pose[2], vx, vy, 0.0, dt)
        self.history.append(self.pose)
        return (vx, vy)
