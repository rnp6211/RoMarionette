"""Pure-Python RGB blob/centroid beacon detector resilient to partial occlusion."""

from __future__ import annotations

import math
from dataclasses import dataclass

INPUT_TOPIC = "/camera/image_raw"
OUTPUT_TOPIC = "/vision/beacons"

_ENCODING_OFFSETS: dict[str, tuple[int, int, int, int]] = {
    # (channels, red_idx, green_idx, blue_idx)
    "rgb8": (3, 0, 1, 2),
    "bgr8": (3, 2, 1, 0),
    "rgba8": (4, 0, 1, 2),
    "bgra8": (4, 2, 1, 0),
}


@dataclass(frozen=True, slots=True)
class BeaconDetection:
    """Merged beacon bounding box and weighted centroid in pixel coordinates."""

    cx: float
    cy: float
    x1: int
    y1: int
    x2: int
    y2: int
    pixel_count: int
    confidence: float
    fragment_count: int


@dataclass(slots=True)
class _Fragment:
    x1: int
    y1: int
    x2: int
    y2: int
    pixel_count: int
    sum_x: float
    sum_y: float
    fragment_count: int = 1


def _merge_fragments(fragments: list[_Fragment], max_gap: float) -> list[_Fragment]:
    """Merge nearby fragments split by cutout or bar occlusion."""
    merged = list(fragments)
    changed = True
    while changed and len(merged) > 1:
        changed = False
        for i in range(len(merged)):
            a = merged[i]
            for j in range(i + 1, len(merged)):
                b = merged[j]
                gap_x = max(0, max(a.x1, b.x1) - min(a.x2, b.x2))
                gap_y = max(0, max(a.y1, b.y1) - min(a.y2, b.y2))
                if gap_x <= max_gap and gap_y <= max_gap:
                    merged[i] = _Fragment(
                        x1=min(a.x1, b.x1),
                        y1=min(a.y1, b.y1),
                        x2=max(a.x2, b.x2),
                        y2=max(a.y2, b.y2),
                        pixel_count=a.pixel_count + b.pixel_count,
                        sum_x=a.sum_x + b.sum_x,
                        sum_y=a.sum_y + b.sum_y,
                        fragment_count=a.fragment_count + b.fragment_count,
                    )
                    merged.pop(j)
                    changed = True
                    break
            if changed:
                break
    return merged


class BeaconDetector:
    """Color-dominance connected-component detector with occlusion fragment merging."""

    def __init__(
        self,
        *,
        min_red: int = 80,
        min_dominance: int = 45,
        min_fragment_pixels: int = 4,
        max_merge_gap: float = 12.0,
    ) -> None:
        self.min_red = min_red
        self.min_dominance = min_dominance
        self.min_fragment_pixels = min_fragment_pixels
        self.max_merge_gap = max_merge_gap

    def detect(
        self,
        width: int,
        height: int,
        encoding: str,
        data: bytes | bytearray,
    ) -> BeaconDetection | None:
        """Return the dominant merged beacon detection or ``None`` if not visible."""
        if width <= 0 or height <= 0:
            raise ValueError(f"width and height must be positive, got ({width!r}, {height!r})")
        if encoding not in _ENCODING_OFFSETS:
            raise ValueError(
                f"Unsupported encoding {encoding!r}; expected one of {tuple(_ENCODING_OFFSETS)}"
            )
        channels, r_idx, g_idx, b_idx = _ENCODING_OFFSETS[encoding]
        expected_len = width * height * channels
        if len(data) != expected_len:
            raise ValueError(
                f"Expected {expected_len} bytes for {width}x{height} {encoding}, got {len(data)}"
            )

        total = width * height
        mask = bytearray(total)
        min_red = self.min_red
        min_dom = self.min_dominance
        for idx in range(total):
            off = idx * channels
            r = data[off + r_idx]
            g = data[off + g_idx]
            b = data[off + b_idx]
            if r >= min_red and (r - max(g, b)) >= min_dom:
                mask[idx] = 1

        visited = bytearray(total)
        fragments: list[_Fragment] = []
        for start in range(total):
            if not mask[start] or visited[start]:
                continue
            visited[start] = 1
            stack = [start]
            count = 0
            sum_x = 0.0
            sum_y = 0.0
            min_x = width
            min_y = height
            max_x = 0
            max_y = 0
            while stack:
                cur = stack.pop()
                y, x = divmod(cur, width)
                count += 1
                sum_x += x
                sum_y += y
                min_x = min(min_x, x)
                max_x = max(max_x, x)
                min_y = min(min_y, y)
                max_y = max(max_y, y)
                if x > 0 and mask[cur - 1] and not visited[cur - 1]:
                    visited[cur - 1] = 1
                    stack.append(cur - 1)
                if x + 1 < width and mask[cur + 1] and not visited[cur + 1]:
                    visited[cur + 1] = 1
                    stack.append(cur + 1)
                if y > 0 and mask[cur - width] and not visited[cur - width]:
                    visited[cur - width] = 1
                    stack.append(cur - width)
                if y + 1 < height and mask[cur + width] and not visited[cur + width]:
                    visited[cur + width] = 1
                    stack.append(cur + width)

            if count >= self.min_fragment_pixels:
                fragments.append(
                    _Fragment(
                        x1=min_x,
                        y1=min_y,
                        x2=max_x,
                        y2=max_y,
                        pixel_count=count,
                        sum_x=sum_x,
                        sum_y=sum_y,
                    )
                )

        if not fragments:
            return None

        merged = _merge_fragments(fragments, self.max_merge_gap)
        best = max(merged, key=lambda frag: frag.pixel_count)
        box_area = max(1, (best.x2 - best.x1 + 1) * (best.y2 - best.y1 + 1))
        confidence = min(1.0, best.pixel_count / box_area)
        return BeaconDetection(
            cx=best.sum_x / best.pixel_count,
            cy=best.sum_y / best.pixel_count,
            x1=best.x1,
            y1=best.y1,
            x2=best.x2,
            y2=best.y2,
            pixel_count=best.pixel_count,
            confidence=confidence,
            fragment_count=best.fragment_count,
        )


def estimate_pinhole_range_x(
    det: BeaconDetection,
    *,
    image_width: int = 160,
    hfov_rad: float = 1.047,
    beacon_diameter_m: float = 0.20,
    cam_offset_x: float = 0.20,
    cam_dz: float = 0.30,
    min_slant_m: float = 0.25,
    max_slant_m: float = 5.0,
) -> float:
    """Estimate forward ``base_link`` distance to a beacon sphere from pinhole optics."""
    focal_px = (image_width * 0.5) / math.tan(hfov_rad * 0.5)
    w_px = max(1, det.x2 - det.x1 + 1)
    h_px = max(1, det.y2 - det.y1 + 1)
    if det.fragment_count == 1 and det.confidence >= 0.70 and det.pixel_count > 0:
        # Sub-pixel area-equivalent diameter avoids discrete integer bbox quantization.
        diam_px = 2.0 * math.sqrt(det.pixel_count / math.pi)
    else:
        diam_px = max(1.0, float(max(w_px, h_px)) - 0.5)
    half_angle = math.atan(diam_px / (2.0 * focal_px))
    slant_d = (beacon_diameter_m * 0.5) / max(1e-6, math.sin(half_angle))
    slant_d = max(min_slant_m, min(max_slant_m, slant_d))
    horiz_sq = max(0.0, slant_d * slant_d - cam_dz * cam_dz)
    return cam_offset_x + math.sqrt(horiz_sq)


def smooth_range_ema(
    prev: float | None,
    sample: float,
    *,
    alpha: float = 0.35,
    jump_reset_m: float = 0.5,
) -> float:
    """Low-pass filter pinhole range estimates while snapping immediately on large jumps."""
    if prev is None or abs(sample - prev) > jump_reset_m:
        return float(sample)
    return float(alpha * sample + (1.0 - alpha) * prev)


__all__ = [
    "INPUT_TOPIC",
    "OUTPUT_TOPIC",
    "BeaconDetection",
    "BeaconDetector",
    "estimate_pinhole_range_x",
    "smooth_range_ema",
]
