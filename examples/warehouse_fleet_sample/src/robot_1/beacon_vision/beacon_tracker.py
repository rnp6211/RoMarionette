"""Beacon tracking helper with gated debug publishing."""

from __future__ import annotations

INPUT_TOPIC = "/camera/image_raw"
OUTPUT_TOPIC = "/vision/beacons"


class BeaconTracker:
    """Minimal constant-state tracker for sample verification."""

    def __init__(self) -> None:
        self.last_position: tuple[float, float, float] | None = None

    def update(
        self, position: tuple[float, float, float] | None
    ) -> tuple[float, float, float] | None:
        if position is not None:
            self.last_position = position
        return self.last_position

    def publish_debug(self, debug_pub: object, payload: object) -> bool:
        if debug_pub.get_subscription_count() > 0:  # type: ignore[attr-defined]
            debug_pub.publish(payload)  # type: ignore[attr-defined]
            return True
        return False
