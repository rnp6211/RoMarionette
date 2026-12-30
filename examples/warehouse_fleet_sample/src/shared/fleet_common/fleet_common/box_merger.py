"""Pure-Python bounding-box merger for partially occluded beacons."""

from __future__ import annotations

from collections.abc import Sequence


def merge_occluded_boxes(
    boxes: Sequence[tuple[float, float, float, float]],
    *,
    max_gap: float = 20.0,
) -> list[tuple[float, float, float, float]]:
    """Merge nearby split boxes belonging to a single occluded beacon."""
    result = list(boxes)
    changed = True
    while changed and len(result) > 1:
        changed = False
        for i in range(len(result)):
            for j in range(i + 1, len(result)):
                ax1, ay1, ax2, ay2 = result[i]
                bx1, by1, bx2, by2 = result[j]
                gap_x = max(0.0, max(ax1, bx1) - min(ax2, bx2))
                gap_y = max(0.0, max(ay1, by1) - min(ay2, by2))
                if gap_x <= max_gap and gap_y <= max_gap:
                    merged = (min(ax1, bx1), min(ay1, by1), max(ax2, bx2), max(ay2, by2))
                    result[i] = merged
                    result.pop(j)
                    changed = True
                    break
            if changed:
                break
    return result
