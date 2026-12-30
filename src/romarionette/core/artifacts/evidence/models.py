"""Headless 2D tactical visual evidence, SDF map parsing, SVG sheets, and optional media/video."""

from __future__ import annotations

import itertools
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from romarionette.core.sim.bridge import Pose

MIN_FRAME_DUR_S = 0.05
MAX_MOTION_DUR_S = 0.25
MIN_STEP_HOLD_S = 1.5
FAILURE_HOLD_S = 3.0
EXPECTED_HOLD_S = 3.0
SUMMARY_HOLD_S = 2.0
SLATE_DUR_S = 0.9


@dataclass(frozen=True, slots=True)
class MapShape:
    """2D top-down geometry extracted from a Gazebo ``.sdf`` world model."""

    name: str
    kind: str  # "box" | "cylinder" | "sphere"
    x: float = 0.0
    y: float = 0.0
    yaw: float = 0.0
    width: float = 0.0
    depth: float = 0.0
    radius: float = 0.0
    is_floor: bool = False
    is_static: bool = True


@dataclass(frozen=True, slots=True)
class HudSnapshot:
    """Telemetry snapshot rendered in the evidence tile header and top-right HUD pill."""

    sim_time_s: float = 0.0
    step_idx: int = 0
    step_total: int = 0
    step_title: str = ""
    rtf: float | None = None
    topic_hz: dict[str, float] = field(default_factory=dict)
    expectations_passed: int = 0
    expectations_failed: int = 0
    ros_errors: int = 0
    last_notable: str = ""
    active_chaos: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class FailureCallout:
    """Diagnostic failure overlay highlighting expected vs actual pose or metric."""

    label: str
    expected: str
    actual: str
    delta: str = ""
    entity: str | None = None
    target_pose: dict[str, float] | None = None
    actual_pose: dict[str, float] | None = None
    tol_m: float | None = None


@dataclass(frozen=True, slots=True)
class EvidenceFrame:
    """Lightweight telemetry-backed evidence frame (zero pixel dependency at capture time)."""

    frame_idx: int
    sim_time_s: float
    hud: HudSnapshot
    poses: dict[str, Pose] = field(default_factory=dict)
    pose_history: dict[str, list[dict[str, float]]] = field(default_factory=dict)
    keyframe: bool = False
    hold_s: float = 0.0
    caption: str = ""
    callout: FailureCallout | None = None
    image_relpath: str | None = None
    perception_boxes: dict[str, Any] | None = None
    checks: list[dict[str, Any]] = field(default_factory=list)
    expected_targets: list[dict[str, Any]] = field(default_factory=list)
    dynamic_shapes: list[MapShape] = field(default_factory=list)
    estimated_poses: dict[str, Pose] = field(default_factory=dict)
    chaos_overlays: list[dict[str, Any]] = field(default_factory=list)
    step_event: str = "motion"  # "step_start" | "motion" | "step_end" | "fail" | "perception" | "chaos" | "recovery"

    def to_dict(self) -> dict[str, Any]:
        """Serialize frame metadata to a JSON-compatible dictionary."""
        data: dict[str, Any] = {
            "frame_idx": self.frame_idx,
            "sim_time_s": round(self.sim_time_s, 4),
            "hud": asdict(self.hud),
            "poses": {k: asdict(v) for k, v in self.poses.items()},
            "keyframe": self.keyframe,
            "hold_s": self.hold_s,
            "caption": self.caption,
            "callout": asdict(self.callout) if self.callout is not None else None,
            "image_relpath": self.image_relpath,
            "perception_boxes": self.perception_boxes,
            "checks": self.checks,
            "expected_targets": self.expected_targets,
            "step_event": self.step_event,
        }
        if self.pose_history:
            data["pose_history"] = self.pose_history
        if self.dynamic_shapes:
            data["dynamic_shapes"] = [asdict(s) for s in self.dynamic_shapes]
        if self.estimated_poses:
            data["estimated_poses"] = {k: asdict(v) for k, v in self.estimated_poses.items()}
        if self.chaos_overlays:
            data["chaos_overlays"] = list(self.chaos_overlays)
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvidenceFrame:
        """Deserialize an ``EvidenceFrame`` from JSON metadata."""
        hud_raw = data.get("hud") or {}
        hud = HudSnapshot(
            sim_time_s=float(hud_raw.get("sim_time_s", data.get("sim_time_s", 0.0))),
            step_idx=int(hud_raw.get("step_idx", 0)),
            step_total=int(hud_raw.get("step_total", 0)),
            step_title=str(hud_raw.get("step_title", "")),
            rtf=float(hud_raw["rtf"]) if hud_raw.get("rtf") is not None else None,
            topic_hz={str(k): float(v) for k, v in (hud_raw.get("topic_hz") or {}).items()},
            expectations_passed=int(hud_raw.get("expectations_passed", 0)),
            expectations_failed=int(hud_raw.get("expectations_failed", 0)),
            ros_errors=int(hud_raw.get("ros_errors", 0)),
            last_notable=str(hud_raw.get("last_notable", "")),
            active_chaos=[str(x) for x in (hud_raw.get("active_chaos") or [])],
        )
        poses: dict[str, Pose] = {}
        for entity, raw_pose in (data.get("poses") or {}).items():
            poses[str(entity)] = Pose(
                x=float(raw_pose.get("x", 0.0)),
                y=float(raw_pose.get("y", 0.0)),
                z=float(raw_pose.get("z", 0.0)),
                yaw=float(raw_pose.get("yaw", 0.0)),
            )
        callout_raw = data.get("callout")
        callout = (
            FailureCallout(
                label=str(callout_raw.get("label", "")),
                expected=str(callout_raw.get("expected", "")),
                actual=str(callout_raw.get("actual", "")),
                delta=str(callout_raw.get("delta", "")),
                entity=callout_raw.get("entity"),
                target_pose=callout_raw.get("target_pose"),
                actual_pose=callout_raw.get("actual_pose"),
                tol_m=(
                    float(callout_raw["tol_m"]) if callout_raw.get("tol_m") is not None else None
                ),
            )
            if isinstance(callout_raw, dict)
            else None
        )
        dynamic_shapes = [
            MapShape(
                name=str(s.get("name", "dynamic")),
                kind=str(s.get("kind", "box")),
                x=float(s.get("x", 0.0)),
                y=float(s.get("y", 0.0)),
                yaw=float(s.get("yaw", 0.0)),
                width=float(s.get("width", 0.0)),
                depth=float(s.get("depth", 0.0)),
                radius=float(s.get("radius", 0.0)),
                is_floor=bool(s.get("is_floor", False)),
                is_static=bool(s.get("is_static", True)),
            )
            for s in (data.get("dynamic_shapes") or [])
            if isinstance(s, dict)
        ]
        estimated_poses = {
            str(k): Pose(
                x=float(v.get("x", 0.0)),
                y=float(v.get("y", 0.0)),
                z=float(v.get("z", 0.0)),
                yaw=float(v.get("yaw", 0.0)),
            )
            for k, v in (data.get("estimated_poses") or {}).items()
            if isinstance(v, dict)
        }
        chaos_overlays = [
            dict(item) for item in (data.get("chaos_overlays") or []) if isinstance(item, dict)
        ]
        return cls(
            frame_idx=int(data.get("frame_idx", 0)),
            sim_time_s=float(data.get("sim_time_s", 0.0)),
            hud=hud,
            poses=poses,
            pose_history=dict(data.get("pose_history") or {}),
            keyframe=bool(data.get("keyframe", False)),
            hold_s=float(data.get("hold_s", 0.0)),
            caption=str(data.get("caption", "")),
            callout=callout,
            image_relpath=data.get("image_relpath"),
            perception_boxes=data.get("perception_boxes"),
            checks=list(data.get("checks") or []),
            expected_targets=list(data.get("expected_targets") or []),
            dynamic_shapes=dynamic_shapes,
            estimated_poses=estimated_poses,
            chaos_overlays=chaos_overlays,
            step_event=str(data.get("step_event", "motion")),
        )


def _parse_pose_text(text: str | None) -> tuple[float, float, float]:
    if not text:
        return (0.0, 0.0, 0.0)
    parts = text.strip().split()
    x = float(parts[0]) if len(parts) > 0 else 0.0
    y = float(parts[1]) if len(parts) > 1 else 0.0
    yaw = float(parts[5]) if len(parts) > 5 else 0.0
    return (x, y, yaw)


def load_sdf_map_geometry(world_path: Path) -> list[MapShape]:
    """Extract static arena shapes and robot chassis footprints from a Gazebo ``.sdf`` world."""
    if not world_path.is_file():
        return []
    try:
        tree = ET.parse(world_path)
    except (ET.ParseError, OSError):
        return []

    root = tree.getroot()
    world = root.find("world")
    if world is None:
        return []

    shapes: list[MapShape] = []
    for model in world.findall("model"):
        name = model.attrib.get("name", "model")
        static_el = model.find("static")
        is_static = static_el is not None and (static_el.text or "").strip().lower() == "true"
        pose_el = model.find("pose")
        x, y, yaw = _parse_pose_text(pose_el.text if pose_el is not None else None)
        is_floor = name.lower() in {"floor", "ground", "ground_plane"}

        geom = model.find(".//visual/geometry")
        if geom is None:
            geom = model.find(".//collision/geometry")
        if geom is None:
            continue

        box = geom.find("box/size")
        cyl = geom.find("cylinder/radius")
        sph = geom.find("sphere/radius")
        if box is not None and box.text:
            dims = box.text.strip().split()
            width = float(dims[0]) if len(dims) > 0 else 0.4
            depth = float(dims[1]) if len(dims) > 1 else 0.4
            shapes.append(
                MapShape(
                    name=name,
                    kind="box",
                    x=x,
                    y=y,
                    yaw=yaw,
                    width=width,
                    depth=depth,
                    is_floor=is_floor,
                    is_static=is_static,
                )
            )
        elif cyl is not None and cyl.text:
            shapes.append(
                MapShape(
                    name=name,
                    kind="cylinder",
                    x=x,
                    y=y,
                    yaw=yaw,
                    radius=float(cyl.text.strip()),
                    is_floor=is_floor,
                    is_static=is_static,
                )
            )
        elif sph is not None and sph.text:
            shapes.append(
                MapShape(
                    name=name,
                    kind="sphere",
                    x=x,
                    y=y,
                    yaw=yaw,
                    radius=float(sph.text.strip()),
                    is_floor=is_floor,
                    is_static=is_static,
                )
            )
    return shapes


class EvidenceRecorder:
    """In-memory recorder for telemetry-backed visual evidence frames."""

    def __init__(self, map_shapes: list[MapShape] | None = None) -> None:
        self.frames: list[EvidenceFrame] = []
        self.map_shapes: list[MapShape] = list(map_shapes) if map_shapes else []

    def record(
        self,
        *,
        sim_time_s: float,
        hud: HudSnapshot,
        poses: dict[str, Pose],
        pose_history: dict[str, list[dict[str, float]]] | None = None,
        keyframe: bool = False,
        hold_s: float = 0.0,
        caption: str = "",
        callout: FailureCallout | None = None,
        image_relpath: str | None = None,
        perception_boxes: dict[str, Any] | None = None,
        checks: list[dict[str, Any]] | None = None,
        expected_targets: list[dict[str, Any]] | None = None,
        dynamic_shapes: list[MapShape] | None = None,
        estimated_poses: dict[str, Pose] | None = None,
        chaos_overlays: list[dict[str, Any]] | None = None,
        step_event: str = "motion",
    ) -> EvidenceFrame:
        """Append a new ``EvidenceFrame`` and return it."""
        frame = EvidenceFrame(
            frame_idx=len(self.frames),
            sim_time_s=float(sim_time_s),
            hud=hud,
            poses=dict(poses),
            pose_history={k: list(v) for k, v in (pose_history or {}).items()},
            keyframe=keyframe,
            hold_s=hold_s,
            caption=caption,
            callout=callout,
            image_relpath=image_relpath,
            perception_boxes=perception_boxes,
            checks=list(checks or []),
            expected_targets=list(expected_targets or []),
            dynamic_shapes=list(dynamic_shapes or []),
            estimated_poses=dict(estimated_poses or {}),
            chaos_overlays=[dict(item) for item in (chaos_overlays or [])],
            step_event=step_event,
        )
        self.frames.append(frame)
        return frame

    def write_meta(self, output_dir: Path) -> Path:
        """Write ``raw_frames/frames_meta.json`` into ``output_dir``."""
        raw_dir = output_dir / "raw_frames"
        raw_dir.mkdir(parents=True, exist_ok=True)
        meta_path = raw_dir / "frames_meta.json"
        payload = {
            "frames": [f.to_dict() for f in self.frames],
            "map_shapes": [asdict(s) for s in self.map_shapes],
        }
        meta_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return meta_path


def sample_evidence_frames(
    frames: list[EvidenceFrame],
    max_tiles: int = 16,
) -> list[EvidenceFrame]:
    """Select up to ``max_tiles`` meaningful frames, preserving first/last/transitions/failures."""
    if len(frames) <= max_tiles:
        return list(frames)
    if max_tiles <= 1:
        return [frames[-1]]

    priority: list[int] = []
    for idx, frame in enumerate(frames):
        is_edge = idx == 0 or idx == len(frames) - 1
        is_transition = idx > 0 and frame.hud.step_idx != frames[idx - 1].hud.step_idx
        if (
            is_edge
            or is_transition
            or frame.keyframe
            or frame.callout is not None
            or frame.hold_s > 0
            or frame.step_event in {"step_end", "fail", "perception", "chaos", "recovery"}
        ):
            priority.append(idx)

    if len(priority) >= max_tiles:
        chosen_indices: list[int] = []
        last = len(priority) - 1
        for i in range(max_tiles):
            pick = priority[i * last // (max_tiles - 1)]
            if pick not in chosen_indices:
                chosen_indices.append(pick)
        for idx in priority:
            if len(chosen_indices) >= max_tiles:
                break
            if frames[idx].callout is not None and idx not in chosen_indices:
                chosen_indices.append(idx)
        for idx in priority:
            if len(chosen_indices) >= max_tiles:
                break
            if frames[idx].step_event == "recovery" and idx not in chosen_indices:
                chosen_indices.append(idx)
        for idx in priority:
            if len(chosen_indices) >= max_tiles:
                break
            if frames[idx].step_event == "chaos" and idx not in chosen_indices:
                chosen_indices.append(idx)
        chosen_indices.sort()
        return [frames[i] for i in chosen_indices[:max_tiles]]

    chosen = set(priority)
    remaining = [i for i in range(len(frames)) if i not in chosen]
    need = max_tiles - len(chosen)
    if remaining and need > 0:
        for i in range(need):
            pick = remaining[i * (len(remaining) - 1) // max(1, need - 1)]
            chosen.add(pick)
    return [frames[i] for i in sorted(chosen)]


def _compute_world_bounds(
    frames: list[EvidenceFrame],
    map_shapes: list[MapShape],
) -> tuple[float, float, float, float]:
    """Smart auto-zoom focusing on active robots, trails, targets, and nearby landmarks."""
    xs: list[float] = []
    ys: list[float] = []
    for frame in frames:
        for pose in frame.poses.values():
            xs.append(pose.x)
            ys.append(pose.y)
        for trail in frame.pose_history.values():
            for p in trail:
                xs.append(float(p.get("x", 0.0)))
                ys.append(float(p.get("y", 0.0)))
        for tgt in frame.expected_targets:
            xs.append(float(tgt.get("x", 0.0)))
            ys.append(float(tgt.get("y", 0.0)))
        if frame.callout and frame.callout.target_pose:
            xs.append(float(frame.callout.target_pose.get("x", 0.0)))
            ys.append(float(frame.callout.target_pose.get("y", 0.0)))
        for shape in frame.dynamic_shapes:
            r = shape.radius if shape.kind != "box" else max(shape.width, shape.depth) * 0.5
            xs.extend([shape.x - r, shape.x + r])
            ys.extend([shape.y - r, shape.y + r])

    if not xs or not ys:
        # Fall back to static shapes if there are no active robot poses.
        for shape in map_shapes:
            if shape.is_floor:
                xs.extend([shape.x - shape.width * 0.5, shape.x + shape.width * 0.5])
                ys.extend([shape.y - shape.depth * 0.5, shape.y + shape.depth * 0.5])
            elif shape.is_static:
                r = shape.radius if shape.kind != "box" else max(shape.width, shape.depth) * 0.5
                xs.extend([shape.x - r, shape.x + r])
                ys.extend([shape.y - r, shape.y + r])
        if not xs or not ys:
            return (-2.0, 2.0, -1.5, 1.5)

    cx = (min(xs) + max(xs)) * 0.5
    cy = (min(ys) + max(ys)) * 0.5
    span_x = max(3.0, (max(xs) - min(xs)) + 1.2)
    span_y = max(2.2, (max(ys) - min(ys)) + 1.0)

    # Pull in nearby non-floor static landmarks within 1.5m of the active view.
    for shape in map_shapes:
        if (
            shape.is_static
            and not shape.is_floor
            and abs(shape.x - cx) <= span_x * 0.75
            and abs(shape.y - cy) <= span_y * 0.75
        ):
            xs.append(shape.x)
            ys.append(shape.y)
    cx = (min(xs) + max(xs)) * 0.5
    cy = (min(ys) + max(ys)) * 0.5
    span_x = max(3.0, (max(xs) - min(xs)) + 1.2)
    span_y = max(2.2, (max(ys) - min(ys)) + 1.0)
    return (cx - span_x * 0.5, cx + span_x * 0.5, cy - span_y * 0.5, cy + span_y * 0.5)


def _world_to_screen(
    wx: float,
    wy: float,
    bounds: tuple[float, float, float, float],
    rx: float,
    ry: float,
    rw: float,
    rh: float,
) -> tuple[float, float]:
    min_x, max_x, min_y, max_y = bounds
    span_x = max(1e-6, max_x - min_x)
    span_y = max(1e-6, max_y - min_y)
    scale = min(rw / span_x, rh / span_y)
    cx = rx + rw * 0.5
    cy = ry + rh * 0.5
    mid_x = (min_x + max_x) * 0.5
    mid_y = (min_y + max_y) * 0.5
    return (cx + (wx - mid_x) * scale, cy - (wy - mid_y) * scale)


def _scale_len(
    length_m: float,
    bounds: tuple[float, float, float, float],
    rw: float,
    rh: float,
) -> float:
    min_x, max_x, min_y, max_y = bounds
    scale = min(rw / max(1e-6, max_x - min_x), rh / max(1e-6, max_y - min_y))
    return max(2.0, length_m * scale)


def _status_badge_info(frame: EvidenceFrame) -> tuple[str, str, str]:
    """Return ``(label, hex_color, rgb_tuple_str)`` for high-contrast header badge."""
    if frame.callout is not None:
        return ("FAIL", "#ef4444", "fail")
    if frame.hud.ros_errors > 0 or frame.hud.expectations_failed > 0:
        return (f"ERR:{frame.hud.ros_errors + frame.hud.expectations_failed}", "#ef4444", "fail")
    if frame.step_event == "step_end" or (
        frame.perception_boxes is not None and frame.hud.expectations_failed == 0
    ):
        return ("PASS", "#16a34a", "pass")
    if frame.step_event == "recovery":
        return ("RECOVER", "#10b981", "recovery")
    if frame.step_event == "chaos":
        return ("CHAOS", "#d97706", "chaos")
    if frame.step_event == "step_start":
        return ("START", "#0284c7", "run")
    return ("OK", "#16a34a", "pass")


def build_frame_trails(
    frames: list[EvidenceFrame],
    *,
    max_points: int = 60,
    teleport_jump_m: float = 0.5,
) -> list[dict[str, list[list[tuple[float, float]]]]]:
    """Derive segmented per-entity trajectory trails from sequential frame poses."""
    history: dict[str, list[tuple[float, float]]] = {}
    out: list[dict[str, list[list[tuple[float, float]]]]] = []
    prev_idx: int | None = None
    for frame in frames:
        if prev_idx is not None and frame.frame_idx <= prev_idx:
            history.clear()
        prev_idx = frame.frame_idx
        for entity, pose in frame.poses.items():
            pts = history.setdefault(entity, [])
            pts.append((float(pose.x), float(pose.y)))
            if len(pts) > max_points:
                del pts[: len(pts) - max_points]
        per_entity: dict[str, list[list[tuple[float, float]]]] = {}
        if frame.pose_history:
            for entity, raw_trail in frame.pose_history.items():
                if len(raw_trail) >= 2:
                    per_entity[entity] = [
                        [(float(p.get("x", 0.0)), float(p.get("y", 0.0))) for p in raw_trail]
                    ]
        else:
            for entity, pts in history.items():
                if len(pts) < 2:
                    continue
                segments: list[list[tuple[float, float]]] = [[pts[0]]]
                for prev, cur in itertools.pairwise(pts):
                    if math.hypot(cur[0] - prev[0], cur[1] - prev[1]) > teleport_jump_m:
                        segments.append([cur])
                    else:
                        segments[-1].append(cur)
                per_entity[entity] = [seg for seg in segments if len(seg) >= 2]
        out.append(per_entity)
    return out


def _robot_polygon_points(
    cx: float,
    cy: float,
    rw: float,
    rh: float,
    yaw: float,
) -> list[tuple[float, float]]:
    """Return oriented rectangle corners in screen coordinates (y-down)."""
    cos_y = math.cos(-yaw)
    sin_y = math.sin(-yaw)
    hw, hh = rw * 0.5, rh * 0.5
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    return [(cx + dx * cos_y - dy * sin_y, cy + dx * sin_y + dy * cos_y) for dx, dy in corners]


Rect = tuple[float, float, float, float]


def rects_overlap(a: Rect, b: Rect, pad: float = 2.0) -> bool:
    """Return True when two axis-aligned rectangles intersect (expanded by ``pad``)."""
    return not (
        a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1]
    )


def _overlap_area(a: Rect, b: Rect) -> float:
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return w * h


def _clamp_rect(rect: Rect, viewport: Rect) -> Rect:
    x0, y0, x1, y1 = rect
    vx0, vy0, vx1, vy1 = viewport
    w = x1 - x0
    h = y1 - y0
    nx0 = max(vx0 + 2.0, min(vx1 - 2.0 - w, x0))
    ny0 = max(vy0 + 2.0, min(vy1 - 2.0 - h, y0))
    return (nx0, ny0, nx0 + w, ny0 + h)


def place_label_box(
    anchor_x: float,
    anchor_y: float,
    box_w: float,
    box_h: float,
    occupied: list[Rect],
    viewport: Rect,
    *,
    anchor_half_w: float = 0.0,
    anchor_half_h: float = 0.0,
) -> Rect:
    """Place a label box near ``(anchor_x, anchor_y)`` avoiding ``occupied`` rects."""
    gap = 5.0
    hw = box_w * 0.5
    hh = box_h * 0.5
    candidates: list[Rect] = [
        # top
        (
            anchor_x - hw,
            anchor_y - anchor_half_h - gap - box_h,
            anchor_x + hw,
            anchor_y - anchor_half_h - gap,
        ),
        # bottom
        (
            anchor_x - hw,
            anchor_y + anchor_half_h + gap,
            anchor_x + hw,
            anchor_y + anchor_half_h + gap + box_h,
        ),
        # right
        (
            anchor_x + anchor_half_w + gap,
            anchor_y - hh,
            anchor_x + anchor_half_w + gap + box_w,
            anchor_y + hh,
        ),
        # left
        (
            anchor_x - anchor_half_w - gap - box_w,
            anchor_y - hh,
            anchor_x - anchor_half_w - gap,
            anchor_y + hh,
        ),
        # top-far / bottom-far
        (
            anchor_x - hw,
            anchor_y - anchor_half_h - gap * 4 - box_h,
            anchor_x + hw,
            anchor_y - anchor_half_h - gap * 4,
        ),
        (
            anchor_x - hw,
            anchor_y + anchor_half_h + gap * 4,
            anchor_x + hw,
            anchor_y + anchor_half_h + gap * 4 + box_h,
        ),
        # diagonals
        (
            anchor_x + anchor_half_w + gap,
            anchor_y - anchor_half_h - gap - box_h,
            anchor_x + anchor_half_w + gap + box_w,
            anchor_y - anchor_half_h - gap,
        ),
        (
            anchor_x + anchor_half_w + gap,
            anchor_y + anchor_half_h + gap,
            anchor_x + anchor_half_w + gap + box_w,
            anchor_y + anchor_half_h + gap + box_h,
        ),
        (
            anchor_x - anchor_half_w - gap - box_w,
            anchor_y - anchor_half_h - gap - box_h,
            anchor_x - anchor_half_w - gap,
            anchor_y - anchor_half_h - gap,
        ),
        (
            anchor_x - anchor_half_w - gap - box_w,
            anchor_y + anchor_half_h + gap,
            anchor_x - anchor_half_w - gap,
            anchor_y + anchor_half_h + gap + box_h,
        ),
    ]
    best_rect: Rect | None = None
    best_penalty = float("inf")
    for raw in candidates:
        rect = _clamp_rect(raw, viewport)
        if not any(rects_overlap(rect, occ, pad=2.0) for occ in occupied):
            occupied.append(rect)
            return rect
        penalty = sum(_overlap_area(rect, occ) for occ in occupied)
        if penalty < best_penalty:
            best_penalty = penalty
            best_rect = rect
    chosen = best_rect if best_rect is not None else _clamp_rect(candidates[0], viewport)
    occupied.append(chosen)
    return chosen


def _arrowhead_points(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    length: float = 9.0,
    width: float = 6.0,
) -> list[tuple[float, float]]:
    """Return 3 triangle vertices for a filled arrowhead pointing from ``(x1,y1)`` to ``(x2,y2)``."""
    dx = x2 - x1
    dy = y2 - y1
    mag = math.hypot(dx, dy)
    if mag < 1e-6:
        return [(x2, y2), (x2, y2), (x2, y2)]
    ux, uy = dx / mag, dy / mag
    px, py = -uy, ux
    bx, by = x2 - ux * length, y2 - uy * length
    return [
        (x2, y2),
        (bx + px * width * 0.5, by + py * width * 0.5),
        (bx - px * width * 0.5, by - py * width * 0.5),
    ]
