"""Beacon tracker with constant-velocity occlusion coasting and gated debug publishing."""

from __future__ import annotations

INPUT_TOPIC = "/camera/image_raw"
OUTPUT_TOPIC = "/vision/beacons"


class BeaconTracker:
    """Tracks a 3D beacon with short occlusion coasting and confidence decay."""

    def __init__(self, *, max_lost_frames: int = 3, decay: float = 0.85) -> None:
        self.max_lost_frames = max_lost_frames
        self.decay = decay
        self.last_position: tuple[float, float, float] | None = None
        self.velocity: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self.confidence: float = 0.0
        self.lost_frames: int = 0

    def update(
        self,
        position: tuple[float, float, float] | None,
        *,
        dt: float = 0.1,
    ) -> tuple[float, float, float] | None:
        if position is not None:
            if self.last_position is not None and dt > 0.0:
                self.velocity = (
                    (position[0] - self.last_position[0]) / dt,
                    (position[1] - self.last_position[1]) / dt,
                    (position[2] - self.last_position[2]) / dt,
                )
            self.last_position = position
            self.confidence = 1.0
            self.lost_frames = 0
            return self.last_position

        if self.last_position is None:
            return None

        self.lost_frames += 1
        if self.lost_frames > self.max_lost_frames:
            self.confidence = 0.0
            self.velocity = (0.0, 0.0, 0.0)
            return None

        self.last_position = (
            self.last_position[0] + self.velocity[0] * dt,
            self.last_position[1] + self.velocity[1] * dt,
            self.last_position[2] + self.velocity[2] * dt,
        )
        self.confidence *= self.decay
        return self.last_position

    def publish_debug(self, debug_pub: object, payload: object) -> bool:
        if debug_pub.get_subscription_count() > 0:  # type: ignore[attr-defined]
            debug_pub.publish(payload)  # type: ignore[attr-defined]
            return True
        return False
