"""Deterministic sim-time image and detection chaos mutators for perception testing."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Literal

from romarionette.core.sim.chaos.engine import ChaosEngine, SimWindow
from romarionette.core.sim.chaos.network import (
    _validate_non_negative_finite,
    _validate_probability,
)
from romarionette.core.testing.perception_eval import BoundingBox

_ENCODING_CHANNELS: dict[str, int] = {
    "mono8": 1,
    "rgb8": 3,
    "bgr8": 3,
    "rgba8": 4,
    "bgra8": 4,
}
_PIL_MODES: dict[str, str] = {
    "mono8": "L",
    "rgb8": "RGB",
    "bgr8": "RGB",
    "rgba8": "RGBA",
    "bgra8": "RGBA",
}
_VALID_FILLS = ("black", "gray", "noise")
_VALID_ORIENTATIONS = ("vertical", "horizontal", "both")


def _try_import_numpy() -> Any | None:
    try:
        import numpy as np  # type: ignore[import-not-found]

        return np
    except ImportError:
        return None


def _try_import_pillow() -> tuple[Any, Any] | None:
    try:
        from PIL import Image, ImageFilter  # type: ignore[import-not-found]

        return Image, ImageFilter
    except ImportError:
        return None


def _validate_non_negative_int(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")


def _build_brightness_contrast_lut(brightness_scale: float, contrast_scale: float) -> bytes | None:
    if brightness_scale == 1.0 and contrast_scale == 1.0:
        return None
    table = bytearray(256)
    for i in range(256):
        val = round(((i - 128.0) * contrast_scale + 128.0) * brightness_scale)
        table[i] = max(0, min(255, val))
    return bytes(table)


def _box_blur_pure_python(
    buf: bytearray,
    width: int,
    height: int,
    channels: int,
    radius: int,
) -> None:
    """Separable pure-Python box blur operating in-place on ``buf``."""
    r = max(1, radius)
    win = 2 * r + 1
    stride = width * channels
    tmp = bytearray(len(buf))

    # Horizontal pass -> tmp
    for y in range(height):
        row_off = y * stride
        for c in range(channels):
            acc = buf[row_off + c] * (r + 1)
            for dx in range(1, r + 1):
                sx = dx if dx < width else width - 1
                acc += buf[row_off + sx * channels + c]
            for x in range(width):
                tmp[row_off + x * channels + c] = acc // win
                add_x = min(x + r + 1, width - 1)
                rem_x = max(x - r, 0)
                acc += buf[row_off + add_x * channels + c] - buf[row_off + rem_x * channels + c]

    # Vertical pass -> buf
    for x in range(width):
        col_off = x * channels
        for c in range(channels):
            acc = tmp[col_off + c] * (r + 1)
            for dy in range(1, r + 1):
                sy = dy if dy < height else height - 1
                acc += tmp[sy * stride + col_off + c]
            for y in range(height):
                buf[y * stride + col_off + c] = acc // win
                add_y = min(y + r + 1, height - 1)
                rem_y = max(y - r, 0)
                acc += tmp[add_y * stride + col_off + c] - tmp[rem_y * stride + col_off + c]


def _clamp_box(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: int,
    height: int,
) -> tuple[float, float, float, float]:
    """Clamp coordinates inside ``[0, width] x [0, height]`` with ``x2 > x1, y2 > y1``."""
    w_f = float(width)
    h_f = float(height)
    cx1 = max(0.0, min(w_f, x1))
    cx2 = max(0.0, min(w_f, x2))
    if cx1 > cx2:
        cx1, cx2 = cx2, cx1
    if cx2 <= cx1:
        cx1 = max(0.0, min(w_f - 1.0, cx1))
        cx2 = min(w_f, cx1 + 1.0)

    cy1 = max(0.0, min(h_f, y1))
    cy2 = max(0.0, min(h_f, y2))
    if cy1 > cy2:
        cy1, cy2 = cy2, cy1
    if cy2 <= cy1:
        cy1 = max(0.0, min(h_f - 1.0, cy1))
        cy2 = min(h_f, cy1 + 1.0)

    return cx1, cy1, cx2, cy2


@dataclass(frozen=True, slots=True)
class ImageChaosConfig:
    """Configuration for deterministic sim-time raw image fault injection."""

    occluder_count: int = 0
    occluder_area_frac: float = 0.0
    occluder_fill: Literal["black", "gray", "noise"] = "black"
    bar_count: int = 0
    bar_width_frac: float = 0.05
    bar_orientation: Literal["vertical", "horizontal", "both"] = "vertical"
    brightness_scale: float = 1.0
    contrast_scale: float = 1.0
    salt_pepper_rate: float = 0.0
    gaussian_noise_std: float = 0.0
    blur_radius: int = 0
    freeze_windows: tuple[SimWindow, ...] = ()
    active_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_non_negative_int("occluder_count", self.occluder_count)
        _validate_probability("occluder_area_frac", self.occluder_area_frac)
        if self.occluder_fill not in _VALID_FILLS:
            raise ValueError(
                f"occluder_fill must be one of {_VALID_FILLS}, got {self.occluder_fill!r}"
            )
        _validate_non_negative_int("bar_count", self.bar_count)
        _validate_probability("bar_width_frac", self.bar_width_frac)
        if self.bar_orientation not in _VALID_ORIENTATIONS:
            raise ValueError(
                f"bar_orientation must be one of {_VALID_ORIENTATIONS}, got {self.bar_orientation!r}"
            )
        _validate_non_negative_finite("brightness_scale", self.brightness_scale)
        _validate_non_negative_finite("contrast_scale", self.contrast_scale)
        _validate_probability("salt_pepper_rate", self.salt_pepper_rate)
        _validate_non_negative_finite("gaussian_noise_std", self.gaussian_noise_std)
        _validate_non_negative_int("blur_radius", self.blur_radius)


class ImageChaosMutator:
    """Fast deterministic raw-image mutator with C-speed pure-Python primitives."""

    def __init__(
        self,
        config: ImageChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "perception_image",
        force_pure_python: bool = False,
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._force_pure_python = force_pure_python
        self._rng = self._engine.rng(fault_id)
        self._lut = _build_brightness_contrast_lut(
            config.brightness_scale,
            config.contrast_scale,
        )
        self._last_frame: bytes | None = None

        self._np = None if force_pure_python else _try_import_numpy()
        pil_mod = None if force_pure_python else _try_import_pillow()
        self._pil_image = pil_mod[0] if pil_mod is not None else None
        self._pil_filter = pil_mod[1] if pil_mod is not None else None

        if force_pure_python:
            self._backend_name = "pure_python"
        elif self._np is not None:
            self._backend_name = "numpy"
        elif self._pil_image is not None:
            self._backend_name = "pillow"
        else:
            self._backend_name = "pure_python"

        self._engine.set_backend("image_chaos", self._backend_name)

    @property
    def config(self) -> ImageChaosConfig:
        """Return the immutable image chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    @property
    def backend_name(self) -> str:
        """Return the active acceleration backend (``pure_python``, ``numpy``, or ``pillow``)."""
        return self._backend_name

    def _fill_rect(
        self,
        buf: bytearray,
        width: int,
        channels: int,
        x0: int,
        y0: int,
        rect_w: int,
        rect_h: int,
    ) -> None:
        stride = width * channels
        row_len = rect_w * channels
        fill = self._config.occluder_fill

        if fill == "noise":
            noise = self._rng.randbytes(row_len * rect_h)
            if x0 == 0 and rect_w == width:
                start = y0 * stride
                buf[start : start + len(noise)] = noise
                return
            for idx in range(rect_h):
                buf_start = (y0 + idx) * stride + x0 * channels
                n_start = idx * row_len
                buf[buf_start : buf_start + row_len] = noise[n_start : n_start + row_len]
            return

        fill_byte = 0 if fill == "black" else 128
        if x0 == 0 and rect_w == width:
            block = bytes([fill_byte]) * (row_len * rect_h)
            start = y0 * stride
            buf[start : start + len(block)] = block
            return

        row_bytes = bytes([fill_byte]) * row_len
        for row in range(y0, y0 + rect_h):
            start = row * stride + x0 * channels
            buf[start : start + row_len] = row_bytes

    def _apply_salt_pepper(
        self,
        buf: bytearray,
        total_pixels: int,
        channels: int,
    ) -> None:
        count = min(total_pixels, round(total_pixels * self._config.salt_pepper_rate))
        if count <= 0:
            return
        if count == 1:
            salt_count = 1 if self._rng.random() < 0.5 else 0
        else:
            salt_count = count // 2
        pepper_count = count - salt_count

        randrange = self._rng.randrange
        if channels == 1:
            for _ in range(salt_count):
                buf[randrange(total_pixels)] = 255
            for _ in range(pepper_count):
                buf[randrange(total_pixels)] = 0
            return

        salt_px = b"\xff\xff\xff" if channels == 3 else b"\xff\xff\xff\xff"
        pepper_px = b"\x00\x00\x00" if channels == 3 else b"\x00\x00\x00\xff"
        for _ in range(salt_count):
            off = randrange(total_pixels) * channels
            buf[off : off + channels] = salt_px
        for _ in range(pepper_count):
            off = randrange(total_pixels) * channels
            buf[off : off + channels] = pepper_px

    def _apply_gaussian_noise(self, buf: bytearray) -> None:
        std = self._config.gaussian_noise_std
        if self._np is not None and not self._force_pure_python:
            np_rng = self._np.random.default_rng(self._rng.getrandbits(64))
            arr = self._np.frombuffer(buf, dtype=self._np.uint8).astype(self._np.int16)
            noise = np_rng.normal(0.0, std, size=arr.shape).round().astype(self._np.int16)
            buf[:] = self._np.clip(arr + noise, 0, 255).astype(self._np.uint8).tobytes()
            return

        n_bytes = len(buf)
        sample_count = min(n_bytes, max(64, min(8192, n_bytes // 8)))
        randrange = self._rng.randrange
        gauss = self._rng.gauss
        for _ in range(sample_count):
            idx = randrange(n_bytes)
            val = buf[idx] + round(gauss(0.0, std))
            buf[idx] = max(0, min(255, val))

    def _apply_blur(
        self,
        buf: bytearray,
        width: int,
        height: int,
        encoding: str,
        channels: int,
    ) -> None:
        radius = self._config.blur_radius
        if (
            self._pil_image is not None
            and self._pil_filter is not None
            and not self._force_pure_python
        ):
            img = self._pil_image.frombytes(_PIL_MODES[encoding], (width, height), bytes(buf))
            blurred = img.filter(self._pil_filter.BoxBlur(radius))
            buf[:] = blurred.tobytes()
            return
        _box_blur_pure_python(buf, width, height, channels, radius)

    def mutate(
        self,
        width: int,
        height: int,
        encoding: str,
        data: bytes | bytearray,
        *,
        sim_time_s: float = 0.0,
    ) -> bytes:
        """Apply configured image faults deterministically and return mutated frame bytes."""
        if width <= 0 or height <= 0:
            raise ValueError(f"width and height must be positive, got ({width!r}, {height!r})")
        if encoding not in _ENCODING_CHANNELS:
            raise ValueError(
                f"Unsupported encoding {encoding!r}; expected one of {tuple(_ENCODING_CHANNELS)}"
            )
        channels = _ENCODING_CHANNELS[encoding]
        expected_len = width * height * channels
        if len(data) != expected_len:
            raise ValueError(
                f"Expected {expected_len} bytes for {width}x{height} {encoding}, got {len(data)}"
            )

        epoch_s = self._engine.epoch_s
        if (
            any(w.is_active(sim_time_s, epoch_s) for w in self._config.freeze_windows)
            and self._last_frame is not None
        ):
            self._engine.record(sim_time_s, "perception", self._fault_id, "freeze")
            self._engine.bump("perception_image_frozen")
            return self._last_frame

        if self._config.active_windows and not any(
            w.is_active(sim_time_s, epoch_s) for w in self._config.active_windows
        ):
            out = bytes(data)
            self._last_frame = out
            return out

        faults_applied: list[str] = []
        raw = bytes(data)
        if self._lut is not None:
            raw = raw.translate(self._lut)
            faults_applied.append("brightness_contrast")

        needs_buf = (
            (self._config.occluder_count > 0 and self._config.occluder_area_frac > 0.0)
            or (self._config.bar_count > 0 and self._config.bar_width_frac > 0.0)
            or self._config.salt_pepper_rate > 0.0
            or self._config.gaussian_noise_std > 0.0
            or self._config.blur_radius > 0
        )

        if not needs_buf:
            out = raw
        else:
            buf = bytearray(raw)

            if self._config.occluder_count > 0 and self._config.occluder_area_frac > 0.0:
                target_area = self._config.occluder_area_frac * width * height
                for _ in range(self._config.occluder_count):
                    aspect = self._rng.uniform(0.5, 2.0)
                    box_h = max(1, min(height, round(math.sqrt(target_area / aspect))))
                    box_w = max(1, min(width, round(target_area / box_h)))
                    x0 = self._rng.randint(0, width - box_w)
                    y0 = self._rng.randint(0, height - box_h)
                    self._fill_rect(buf, width, channels, x0, y0, box_w, box_h)
                faults_applied.append("cutout")

            if self._config.bar_count > 0 and self._config.bar_width_frac > 0.0:
                for idx in range(self._config.bar_count):
                    if self._config.bar_orientation == "both":
                        orient = (
                            ("vertical", "horizontal")[idx % 2]
                            if self._config.bar_count >= 2
                            else self._rng.choice(("vertical", "horizontal"))
                        )
                    else:
                        orient = self._config.bar_orientation

                    if orient == "vertical":
                        bar_w = max(1, min(width, round(self._config.bar_width_frac * width)))
                        x0 = self._rng.randint(0, width - bar_w)
                        self._fill_rect(buf, width, channels, x0, 0, bar_w, height)
                    else:
                        bar_h = max(1, min(height, round(self._config.bar_width_frac * height)))
                        y0 = self._rng.randint(0, height - bar_h)
                        self._fill_rect(buf, width, channels, 0, y0, width, bar_h)
                faults_applied.append("bars")

            if self._config.salt_pepper_rate > 0.0:
                self._apply_salt_pepper(buf, width * height, channels)
                faults_applied.append("salt_pepper")

            if self._config.gaussian_noise_std > 0.0:
                self._apply_gaussian_noise(buf)
                faults_applied.append("gaussian_noise")

            if self._config.blur_radius > 0:
                self._apply_blur(buf, width, height, encoding, channels)
                faults_applied.append("blur")

            out = bytes(buf)

        self._last_frame = out
        if faults_applied:
            self._engine.record(
                sim_time_s,
                "perception",
                self._fault_id,
                "mutate",
                {"faults": faults_applied},
            )
            self._engine.bump("perception_image_mutated")
        return out


@dataclass(frozen=True, slots=True)
class DetectionChaosConfig:
    """Configuration for deterministic sim-time 2D detection/tracking fault injection."""

    bbox_jitter_px: float = 0.0
    occlusion_split_rate: float = 0.0
    occlusion_gap_frac: float = 0.2
    false_negative_rate: float = 0.0
    false_positive_rate: float = 0.0
    fp_classes: tuple[str, ...] = ("beacon",)
    image_size: tuple[int, int] = (640, 480)
    class_flip_rate: float = 0.0
    id_reset_rate: float = 0.0
    dropout_windows: tuple[SimWindow, ...] = ()
    seed: int = 42

    def __post_init__(self) -> None:
        _validate_non_negative_finite("bbox_jitter_px", self.bbox_jitter_px)
        _validate_probability("occlusion_split_rate", self.occlusion_split_rate)
        if not math.isfinite(self.occlusion_gap_frac) or not (0.0 <= self.occlusion_gap_frac < 1.0):
            raise ValueError(
                f"occlusion_gap_frac must be in [0.0, 1.0), got {self.occlusion_gap_frac!r}"
            )
        _validate_probability("false_negative_rate", self.false_negative_rate)
        _validate_probability("false_positive_rate", self.false_positive_rate)
        _validate_probability("class_flip_rate", self.class_flip_rate)
        _validate_probability("id_reset_rate", self.id_reset_rate)
        if len(self.image_size) != 2 or self.image_size[0] <= 0 or self.image_size[1] <= 0:
            raise ValueError(
                f"image_size must be a (width, height) pair of positive ints, got {self.image_size!r}"
            )
        if self.false_positive_rate > 0.0 and not self.fp_classes:
            raise ValueError("fp_classes must be non-empty when false_positive_rate > 0")


class DetectionChaosMutator:
    """Deterministic mutator injecting splits, jitter, FN, FP, flips, ID resets, and dropout."""

    def __init__(
        self,
        config: DetectionChaosConfig,
        *,
        engine: ChaosEngine | None = None,
        fault_id: str = "perception_detection",
    ) -> None:
        self._config = config
        self._engine = engine if engine is not None else ChaosEngine(seed=config.seed)
        self._fault_id = fault_id
        self._rng = self._engine.rng(fault_id)
        self._next_track_id = 1

    @property
    def config(self) -> DetectionChaosConfig:
        """Return the immutable detection chaos configuration."""
        return self._config

    @property
    def engine(self) -> ChaosEngine:
        """Return the parent ``ChaosEngine`` coordinating this fault."""
        return self._engine

    @property
    def fault_id(self) -> str:
        """Return the fault identifier for RNG isolation and event logs."""
        return self._fault_id

    def mutate(self, boxes: list[BoundingBox], *, sim_time_s: float = 0.0) -> list[BoundingBox]:
        """Mutate ``boxes`` deterministically according to configured detection faults."""
        epoch_s = self._engine.epoch_s
        if any(w.is_active(sim_time_s, epoch_s) for w in self._config.dropout_windows):
            self._engine.record(sim_time_s, "perception", self._fault_id, "dropout")
            self._engine.bump("perception_det_dropped")
            return []

        max_existing_id = max(
            (b.track_id for b in boxes if b.track_id is not None),
            default=0,
        )
        if self._next_track_id <= max_existing_id:
            self._next_track_id = max_existing_id + 1

        img_w, img_h = self._config.image_size
        out: list[BoundingBox] = []
        fn_count = 0
        split_count = 0
        jitter_count = 0
        flip_count = 0
        id_reset_count = 0
        fp_count = 0

        for box in boxes:
            if (
                self._config.false_negative_rate > 0.0
                and self._rng.random() < self._config.false_negative_rate
            ):
                fn_count += 1
                self._engine.bump("perception_det_fn")
                continue

            box_w = box.x2 - box.x1
            if (
                box_w > 0.0
                and self._config.occlusion_split_rate > 0.0
                and self._rng.random() < self._config.occlusion_split_rate
            ):
                gap = box_w * self._config.occlusion_gap_frac
                remaining = box_w - gap
                left_frac = self._rng.uniform(0.3, 0.7)
                left_w = remaining * left_frac
                right_w = remaining - left_w
                candidates = [
                    replace(box, x2=box.x1 + left_w),
                    replace(box, x1=box.x2 - right_w),
                ]
                split_count += 1
                self._engine.bump("perception_det_split")
            else:
                candidates = [box]

            for cand in candidates:
                nx1, ny1, nx2, ny2 = cand.x1, cand.y1, cand.x2, cand.y2
                if self._config.bbox_jitter_px > 0.0:
                    j = self._config.bbox_jitter_px
                    nx1, ny1, nx2, ny2 = _clamp_box(
                        nx1 + self._rng.uniform(-j, j),
                        ny1 + self._rng.uniform(-j, j),
                        nx2 + self._rng.uniform(-j, j),
                        ny2 + self._rng.uniform(-j, j),
                        img_w,
                        img_h,
                    )
                    jitter_count += 1

                cls_name = cand.cls
                if (
                    self._config.class_flip_rate > 0.0
                    and len(self._config.fp_classes) > 1
                    and self._rng.random() < self._config.class_flip_rate
                ):
                    alternatives = [c for c in self._config.fp_classes if c != cls_name]
                    if alternatives:
                        cls_name = self._rng.choice(alternatives)
                        flip_count += 1

                track_id = cand.track_id
                if (
                    self._config.id_reset_rate > 0.0
                    and self._rng.random() < self._config.id_reset_rate
                ):
                    track_id = self._next_track_id
                    self._next_track_id += 1
                    id_reset_count += 1
                    self._engine.bump("perception_det_id_reset")

                out.append(
                    replace(
                        cand,
                        x1=nx1,
                        y1=ny1,
                        x2=nx2,
                        y2=ny2,
                        cls=cls_name,
                        track_id=track_id,
                    )
                )

        if (
            self._config.false_positive_rate > 0.0
            and self._rng.random() < self._config.false_positive_rate
        ):
            fp_w = min(
                float(img_w), self._rng.uniform(max(1.0, img_w * 0.03), max(2.0, img_w * 0.2))
            )
            fp_h = min(
                float(img_h), self._rng.uniform(max(1.0, img_h * 0.03), max(2.0, img_h * 0.2))
            )
            fx1 = self._rng.uniform(0.0, max(0.0, img_w - fp_w))
            fy1 = self._rng.uniform(0.0, max(0.0, img_h - fp_h))
            fx1, fy1, fx2, fy2 = _clamp_box(fx1, fy1, fx1 + fp_w, fy1 + fp_h, img_w, img_h)
            out.append(
                BoundingBox(
                    x1=fx1,
                    y1=fy1,
                    x2=fx2,
                    y2=fy2,
                    cls=self._rng.choice(self._config.fp_classes),
                    score=round(self._rng.uniform(0.3, 0.9), 4),
                    track_id=None,
                )
            )
            fp_count += 1
            self._engine.bump("perception_det_fp")

        if any((fn_count, split_count, jitter_count, flip_count, id_reset_count, fp_count)):
            self._engine.record(
                sim_time_s,
                "perception",
                self._fault_id,
                "mutate",
                {
                    "fn": fn_count,
                    "split": split_count,
                    "jitter": jitter_count,
                    "flip": flip_count,
                    "id_reset": id_reset_count,
                    "fp": fp_count,
                },
            )
            self._engine.bump("perception_det_mutated")

        return out
