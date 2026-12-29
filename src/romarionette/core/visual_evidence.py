"""Headless 2D tactical visual evidence, SDF map parsing, SVG sheets, and optional media/video."""

from __future__ import annotations

import html
import importlib.util
import itertools
import json
import math
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from romarionette.core.sim_bridge import Pose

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
    step_event: str = "motion"  # "step_start" | "motion" | "step_end" | "fail" | "perception"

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
            or frame.step_event in {"step_end", "fail", "perception"}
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
    if frame.step_event == "step_start":
        return ("START", "#0284c7", "run")
    return ("OK", "#16a34a", "pass")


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


def _render_perception_tile_svg(
    frame: EvidenceFrame,
    *,
    x: int,
    y: int,
    tile_w: int,
    tile_h: int,
    hdr_h: int,
    cap_h: int,
) -> str:
    pb = frame.perception_boxes or {}
    has_fail = frame.callout is not None or frame.hud.expectations_failed > 0
    status_tag, badge_col, _ = _status_badge_info(frame)
    border_col = "#ef4444" if has_fail else "#16a34a"
    vp_y = y + hdr_h
    vp_h = tile_h - hdr_h - cap_h
    cam_w = int(tile_w * 0.63)
    panel_x = x + cam_w
    panel_w = tile_w - cam_w
    img_w = max(1.0, float(pb.get("width", 640)))
    img_h = max(1.0, float(pb.get("height", 480)))
    sx = cam_w / img_w
    sy = vp_h / img_h

    step_total = max(1, frame.hud.step_total)
    left_lbl = html.escape(
        f"Frame {frame.hud.step_idx}/{step_total}  {frame.hud.step_title}", quote=True
    )
    caption = html.escape((frame.caption or frame.hud.step_title)[:64], quote=True)

    parts = [
        "<g>",
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{tile_h}" fill="#0b1120" stroke="{border_col}" stroke-width="2" rx="4"/>',
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{hdr_h}" fill="#151820"/>',
        f'<text x="{x + 10}" y="{y + 17}" fill="#f8fafc" font-family="monospace" font-size="11">{left_lbl}</text>',
        f'<rect x="{x + tile_w - 58}" y="{y + 4}" width="48" height="16" fill="{badge_col}" rx="3"/>',
        f'<text x="{x + tile_w - 34}" y="{y + 16}" fill="#ffffff" font-family="monospace" font-size="10" font-weight="bold" text-anchor="middle">{html.escape(status_tag, quote=True)}</text>',
        # Sensor grid backdrop
        f'<rect x="{x}" y="{vp_y}" width="{cam_w}" height="{vp_h}" fill="#070d18"/>',
    ]
    for i in range(1, 4):
        gx = x + cam_w * i / 4
        gy = vp_y + vp_h * i / 4
        parts.append(
            f'<line x1="{gx:.1f}" y1="{vp_y}" x2="{gx:.1f}" y2="{vp_y + vp_h}" stroke="#172033" stroke-width="1"/>'
        )
        parts.append(
            f'<line x1="{x}" y1="{gy:.1f}" x2="{x + cam_w}" y2="{gy:.1f}" stroke="#172033" stroke-width="1"/>'
        )

    # Optional raw pre-merge fragments (dotted amber)
    for raw in pb.get("raw_boxes", []):
        bx = x + float(raw.get("x1", 0.0)) * sx
        by = vp_y + float(raw.get("y1", 0.0)) * sy
        bw = max(2.0, (float(raw.get("x2", 0.0)) - float(raw.get("x1", 0.0))) * sx)
        bh = max(2.0, (float(raw.get("y2", 0.0)) - float(raw.get("y1", 0.0))) * sy)
        parts.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'fill="rgba(245,158,11,0.10)" stroke="#f59e0b" stroke-width="1" stroke-dasharray="2,2"/>'
        )

    # GT object silhouettes + dashed green boxes
    for box in pb.get("gt", []):
        bx = x + float(box.get("x1", 0.0)) * sx
        by = vp_y + float(box.get("y1", 0.0)) * sy
        bw = max(2.0, (float(box.get("x2", 0.0)) - float(box.get("x1", 0.0))) * sx)
        bh = max(2.0, (float(box.get("y2", 0.0)) - float(box.get("y1", 0.0))) * sy)
        cx_b, cy_b = bx + bw * 0.5, by + bh * 0.5
        cls_name = str(box.get("cls", "obj"))
        # Draw recognizable object silhouette inside GT region
        if "beacon" in cls_name.lower():
            rad = max(6.0, min(bw, bh) * 0.24)
            parts.append(
                f'<circle cx="{cx_b:.1f}" cy="{cy_b:.1f}" r="{rad * 1.45:.1f}" fill="rgba(245,158,11,0.18)"/>'
            )
            parts.append(
                f'<circle cx="{cx_b:.1f}" cy="{cy_b:.1f}" r="{rad:.1f}" fill="#f59e0b" stroke="#fef3c7" stroke-width="1.2"/>'
            )
        else:
            parts.append(
                f'<rect x="{cx_b - bw * 0.25:.1f}" y="{cy_b - bh * 0.25:.1f}" width="{bw * 0.5:.1f}" height="{bh * 0.5:.1f}" fill="#475569" opacity="0.65" rx="3"/>'
            )
        lbl = html.escape(
            f"GT:{cls_name}" + (f"#{box['track_id']}" if box.get("track_id") is not None else ""),
            quote=True,
        )
        parts.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'fill="rgba(34,197,94,0.08)" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,2"/>'
        )
        parts.append(
            f'<text x="{bx:.1f}" y="{max(vp_y + 11, by - 3):.1f}" fill="#86efac" font-family="monospace" font-size="9">{lbl}</text>'
        )

    # Predictions with IoU & TP/FP badge
    for box in pb.get("pred", []):
        bx = x + float(box.get("x1", 0.0)) * sx
        by = vp_y + float(box.get("y1", 0.0)) * sy
        bw = max(2.0, (float(box.get("x2", 0.0)) - float(box.get("x1", 0.0))) * sx)
        bh = max(2.0, (float(box.get("y2", 0.0)) - float(box.get("y1", 0.0))) * sy)
        match_status = str(box.get("match_status", "TP"))
        p_col = "#ef4444" if match_status == "FP" or has_fail else "#38bdf8"
        iou_val = box.get("iou")
        iou_txt = f" IoU={float(iou_val):.2f}" if iou_val is not None else ""
        lbl = html.escape(
            f"{box.get('cls', 'obj')} {float(box.get('score', 1.0)):.2f}{iou_txt} {match_status}",
            quote=True,
        )
        parts.append(
            f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="none" stroke="{p_col}" stroke-width="1.8"/>'
        )
        parts.append(
            f'<text x="{bx:.1f}" y="{min(vp_y + vp_h - 4, by + bh + 11):.1f}" fill="{p_col}" font-family="monospace" font-size="9" font-weight="bold">{lbl}</text>'
        )

    # Right 35% Detection Inspector Panel
    parts.append(
        f'<rect x="{panel_x}" y="{vp_y}" width="{panel_w}" height="{vp_h}" fill="#0f172a" stroke="#1e293b" stroke-width="1"/>'
    )
    py = vp_y + 16
    parts.append(
        f'<text x="{panel_x + 8}" y="{py}" fill="#e2e8f0" font-family="monospace" font-size="9" font-weight="bold">INSPECTOR</text>'
    )
    py += 15
    parts.append(
        f'<text x="{panel_x + 8}" y="{py}" fill="#86efac" font-family="monospace" font-size="8">-- GT target</text>'
    )
    py += 12
    parts.append(
        f'<text x="{panel_x + 8}" y="{py}" fill="#38bdf8" font-family="monospace" font-size="8">__ Pred TP</text>'
    )
    py += 12
    if pb.get("raw_boxes"):
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#f59e0b" font-family="monospace" font-size="8">.. Raw frag</text>'
        )
        py += 12
    py += 4
    cm = pb.get("class_metrics") or {}
    for cls_name, info in list(cm.items())[:3]:
        p_val = float(info.get("precision", 0.0))
        r_val = float(info.get("recall", 0.0))
        ids = int(info.get("id_switches", 0))
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#f8fafc" font-family="monospace" font-size="8" font-weight="bold">{html.escape(cls_name, quote=True)}</text>'
        )
        py += 12
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#4ade80" font-family="monospace" font-size="8">P={p_val:.2f} R={r_val:.2f}</text>'
        )
        py += 12
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#94a3b8" font-family="monospace" font-size="8">IDsw={ids}</text>'
        )
        py += 14
    if not cm and pb.get("hud_summary"):
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#cbd5e1" font-family="monospace" font-size="8">{html.escape(str(pb["hud_summary"]), quote=True)}</text>'
        )

    cap_y = vp_y + vp_h
    parts.append(f'<rect x="{x}" y="{cap_y}" width="{tile_w}" height="{cap_h}" fill="#020617"/>')
    parts.append(
        f'<text x="{x + 10}" y="{cap_y + 18}" fill="#f4e082" font-family="sans-serif" font-size="11">{caption}</text>'
    )
    parts.append("</g>")
    return "\n".join(parts)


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


def _render_tile_svg(
    frame: EvidenceFrame,
    *,
    x: int,
    y: int,
    tile_w: int,
    tile_h: int,
    hdr_h: int,
    cap_h: int,
    bounds: tuple[float, float, float, float],
    map_shapes: list[MapShape],
    footprint_map: dict[str, MapShape],
    trail_segments: dict[str, list[list[tuple[float, float]]]] | None = None,
) -> str:
    if frame.perception_boxes is not None:
        return _render_perception_tile_svg(
            frame, x=x, y=y, tile_w=tile_w, tile_h=tile_h, hdr_h=hdr_h, cap_h=cap_h
        )

    status_tag, badge_col, kind = _status_badge_info(frame)
    has_fail = kind == "fail"
    border_col = badge_col if kind in {"fail", "pass"} else "#1e293b"
    border_w = 3 if has_fail else (2 if kind == "pass" else 1)

    vp_y = y + hdr_h
    vp_h = tile_h - hdr_h - cap_h
    step_total = max(1, frame.hud.step_total)
    left_lbl = html.escape(
        f"{frame.sim_time_s:.2f}s  Step {frame.hud.step_idx}/{step_total}", quote=True
    )
    caption_raw = frame.callout.label if frame.callout else (frame.caption or frame.hud.step_title)
    caption = html.escape(caption_raw[:64], quote=True)
    rtf_str = f"{frame.hud.rtf:.2f}" if frame.hud.rtf is not None else "-"
    hud_pill = html.escape(
        f"RTF {rtf_str}  P:{frame.hud.expectations_passed}  F:{frame.hud.expectations_failed}",
        quote=True,
    )

    parts: list[str] = [
        "<g>",
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{tile_h}" fill="#0b1120" stroke="{border_col}" stroke-width="{border_w}" rx="4"/>',
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{hdr_h}" fill="#151820"/>',
        f'<text x="{x + 10}" y="{y + 17}" fill="#f8fafc" font-family="monospace" font-size="11">{left_lbl}</text>',
        f'<rect x="{x + tile_w - 58}" y="{y + 4}" width="48" height="16" fill="{badge_col}" rx="3"/>',
        f'<text x="{x + tile_w - 34}" y="{y + 16}" fill="#ffffff" font-family="monospace" font-size="10" font-weight="bold" text-anchor="middle">{html.escape(status_tag, quote=True)}</text>',
    ]

    # 1m coordinate grid
    for gx in range(math.floor(bounds[0]), math.ceil(bounds[1]) + 1):
        sx_g, _ = _world_to_screen(float(gx), 0.0, bounds, x, vp_y, tile_w, vp_h)
        if x <= sx_g <= x + tile_w:
            parts.append(
                f'<line x1="{sx_g:.1f}" y1="{vp_y}" x2="{sx_g:.1f}" y2="{vp_y + vp_h}" stroke="#172033" stroke-width="1"/>'
            )
    for gy in range(math.floor(bounds[2]), math.ceil(bounds[3]) + 1):
        _, sy_g = _world_to_screen(0.0, float(gy), bounds, x, vp_y, tile_w, vp_h)
        if vp_y <= sy_g <= vp_y + vp_h:
            parts.append(
                f'<line x1="{x}" y1="{sy_g:.1f}" x2="{x + tile_w}" y2="{sy_g:.1f}" stroke="#172033" stroke-width="1"/>'
            )

    # Static SDF map shapes
    for shape in map_shapes:
        if not shape.is_static or shape.is_floor:
            continue
        sx_s, sy_s = _world_to_screen(shape.x, shape.y, bounds, x, vp_y, tile_w, vp_h)
        if shape.kind == "box":
            bw = _scale_len(shape.width, bounds, tile_w, vp_h)
            bh = _scale_len(shape.depth, bounds, tile_w, vp_h)
            deg = -math.degrees(shape.yaw)
            parts.append(
                f'<rect x="{sx_s - bw * 0.5:.1f}" y="{sy_s - bh * 0.5:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                f'fill="#334155" stroke="#64748b" stroke-width="1" transform="rotate({deg:.1f} {sx_s:.1f} {sy_s:.1f})"/>'
            )
        else:
            rad = _scale_len(shape.radius, bounds, tile_w, vp_h)
            parts.append(
                f'<circle cx="{sx_s:.1f}" cy="{sy_s:.1f}" r="{rad:.1f}" fill="#475569" stroke="#94a3b8" stroke-width="1"/>'
            )

    # Trajectory trails
    trails_to_draw: list[list[tuple[float, float]]] = []
    if trail_segments is not None:
        for segs in trail_segments.values():
            trails_to_draw.extend(segs)
    else:
        for raw_trail in frame.pose_history.values():
            if len(raw_trail) >= 2:
                trails_to_draw.append(
                    [(float(p.get("x", 0.0)), float(p.get("y", 0.0))) for p in raw_trail]
                )
    for seg in trails_to_draw:
        if len(seg) < 2:
            continue
        pts = " ".join(
            f"{_world_to_screen(px, py, bounds, x, vp_y, tile_w, vp_h)[0]:.1f},"
            f"{_world_to_screen(px, py, bounds, x, vp_y, tile_w, vp_h)[1]:.1f}"
            for px, py in seg
        )
        parts.append(
            f'<polyline points="{pts}" fill="none" stroke="#38bdf8" stroke-width="2" stroke-dasharray="4,2" opacity="0.8"/>'
        )

    # Expected target tolerance rings (shown on PASS and FAIL)
    targets = list(frame.expected_targets)
    if frame.callout and frame.callout.target_pose:
        targets.append(
            {
                "x": frame.callout.target_pose.get("x", 0.0),
                "y": frame.callout.target_pose.get("y", 0.0),
                "tol_m": frame.callout.tol_m or 0.05,
            }
        )
    for tgt in targets:
        tx, ty = float(tgt.get("x", 0.0)), float(tgt.get("y", 0.0))
        tsx, tsy = _world_to_screen(tx, ty, bounds, x, vp_y, tile_w, vp_h)
        tol_r = max(7.0, _scale_len(float(tgt.get("tol_m", 0.05)), bounds, tile_w, vp_h))
        parts.append(
            f'<circle cx="{tsx:.1f}" cy="{tsy:.1f}" r="{tol_r:.1f}" '
            f'fill="rgba(34,197,94,0.14)" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,2"/>'
        )
    if frame.callout and frame.callout.target_pose and frame.callout.actual_pose:
        tsx, tsy = _world_to_screen(
            float(frame.callout.target_pose["x"]),
            float(frame.callout.target_pose["y"]),
            bounds,
            x,
            vp_y,
            tile_w,
            vp_h,
        )
        asx, asy = _world_to_screen(
            float(frame.callout.actual_pose["x"]),
            float(frame.callout.actual_pose["y"]),
            bounds,
            x,
            vp_y,
            tile_w,
            vp_h,
        )
        parts.append(
            f'<line x1="{asx:.1f}" y1="{asy:.1f}" x2="{tsx:.1f}" y2="{tsy:.1f}" stroke="#ef4444" stroke-width="2.5"/>'
        )

    # Oriented robot footprints + heading nose + staggered labels
    for idx_e, (entity, pose) in enumerate(sorted(frame.poses.items())):
        rx, ry = _world_to_screen(pose.x, pose.y, bounds, x, vp_y, tile_w, vp_h)
        fp = footprint_map.get(entity)
        rw = max(14.0, _scale_len(fp.width if fp and fp.width > 0 else 0.4, bounds, tile_w, vp_h))
        rh = max(10.0, _scale_len(fp.depth if fp and fp.depth > 0 else 0.3, bounds, tile_w, vp_h))
        color = "#ef4444" if (frame.callout and frame.callout.entity == entity) else "#38bdf8"
        poly = _robot_polygon_points(rx, ry, rw, rh, pose.yaw)
        poly_str = " ".join(f"{px:.1f},{py:.1f}" for px, py in poly)
        parts.append(
            f'<polygon points="{poly_str}" fill="{color}" fill-opacity="0.40" stroke="{color}" stroke-width="2"/>'
        )
        ax = rx + math.cos(pose.yaw) * max(12.0, rw * 0.72)
        ay = ry - math.sin(pose.yaw) * max(12.0, rw * 0.72)
        parts.append(
            f'<line x1="{rx:.1f}" y1="{ry:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" stroke="#f8fafc" stroke-width="2"/>'
        )
        lbl_y = ry - rh * 0.7 - 5 if idx_e % 2 == 0 else ry + rh * 0.7 + 12
        parts.append(
            f'<text x="{rx:.1f}" y="{lbl_y:.1f}" fill="#e2e8f0" font-family="monospace" font-size="9" text-anchor="middle">{html.escape(entity, quote=True)}</text>'
        )

    # 1m scale bar bottom-left
    bar_px = _scale_len(1.0, bounds, tile_w, vp_h)
    parts.append(
        f'<line x1="{x + 12}" y1="{vp_y + vp_h - 10}" x2="{x + 12 + bar_px:.1f}" y2="{vp_y + vp_h - 10}" stroke="#94a3b8" stroke-width="2"/>'
    )
    parts.append(
        f'<text x="{x + 14 + bar_px:.1f}" y="{vp_y + vp_h - 7}" fill="#94a3b8" font-family="monospace" font-size="8">1m</text>'
    )

    # Floating top-right HUD pill
    parts.append(
        f'<rect x="{x + tile_w - 166}" y="{vp_y + 6}" width="158" height="18" fill="#000000" fill-opacity="0.72" rx="3"/>'
    )
    parts.append(
        f'<text x="{x + tile_w - 14}" y="{vp_y + 18}" fill="#e2e8f0" font-family="monospace" font-size="9" text-anchor="end">{hud_pill}</text>'
    )

    # Failure or Pass diagnostic card
    if frame.callout is not None:
        card_y = vp_y + vp_h - 46
        exp_t = html.escape(f"EXPECTED: {frame.callout.expected}", quote=True)
        act_t = html.escape(
            f"ACTUAL:   {frame.callout.actual}"
            + (f" (Δ={frame.callout.delta})" if frame.callout.delta else ""),
            quote=True,
        )
        parts.append(
            f'<rect x="{x + 8}" y="{card_y}" width="{tile_w - 16}" height="40" fill="#2a0a0a" fill-opacity="0.93" stroke="#ef4444" stroke-width="1.5" rx="3"/>'
        )
        parts.append(
            f'<text x="{x + 14}" y="{card_y + 15}" fill="#fca5a5" font-family="monospace" font-size="9">{exp_t}</text>'
        )
        parts.append(
            f'<text x="{x + 14}" y="{card_y + 30}" fill="#fecaca" font-family="monospace" font-size="9">{act_t}</text>'
        )
    elif frame.checks and frame.step_event == "step_end":
        card_y = vp_y + vp_h - 32
        first = frame.checks[0]
        chk_t = html.escape(
            f"PASS: {first.get('name', '')} ({first.get('actual', '')})", quote=True
        )
        parts.append(
            f'<rect x="{x + 8}" y="{card_y}" width="{tile_w - 16}" height="24" fill="#052e16" fill-opacity="0.92" stroke="#22c55e" stroke-width="1" rx="3"/>'
        )
        parts.append(
            f'<text x="{x + 14}" y="{card_y + 16}" fill="#86efac" font-family="monospace" font-size="9">{chk_t}</text>'
        )

    cap_y = vp_y + vp_h
    parts.append(f'<rect x="{x}" y="{cap_y}" width="{tile_w}" height="{cap_h}" fill="#020617"/>')
    parts.append(
        f'<text x="{x + 10}" y="{cap_y + 18}" fill="#f4e082" font-family="sans-serif" font-size="11">{caption}</text>'
    )
    parts.append("</g>")
    return "\n".join(parts)


def render_evidence_sheet_svg(
    frames: list[EvidenceFrame],
    *,
    suite: str,
    git_commit: str,
    map_shapes: list[MapShape] | None = None,
    max_tiles: int = 16,
) -> str:
    """Render a zero-dependency 4-column timestamped 2D tactical ``evidence_sheet.svg``."""
    selected = sample_evidence_frames(frames, max_tiles=max_tiles)
    shapes = list(map_shapes or [])
    footprint_map = {s.name: s for s in shapes if not s.is_static and not s.is_floor}
    bounds = _compute_world_bounds(selected, shapes)

    cols = 4
    tile_w = 420
    tile_h = 270
    hdr_h = 24
    cap_h = 28
    gap = 12
    banner_h = 38

    actual_cols = max(1, min(cols, len(selected)))
    rows = max(1, (len(selected) + cols - 1) // cols)
    sheet_w = actual_cols * tile_w + (actual_cols + 1) * gap
    sheet_h = banner_h + rows * tile_h + (rows + 1) * gap

    title = html.escape(f"Marionette Evidence Sheet — {suite} ({git_commit})", quote=True)
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{sheet_w}" height="{sheet_h}" viewBox="0 0 {sheet_w} {sheet_h}">',
        f'<rect width="{sheet_w}" height="{sheet_h}" fill="#0b0d12"/>',
        f'<rect x="0" y="0" width="{sheet_w}" height="{banner_h}" fill="#020617"/>',
        f'<text x="{gap}" y="24" fill="#f8fafc" font-family="sans-serif" font-size="14" font-weight="bold">{title}</text>',
    ]
    if not selected:
        parts.append(
            f'<text x="{sheet_w * 0.5:.1f}" y="{sheet_h * 0.5:.1f}" fill="#94a3b8" '
            f'font-family="sans-serif" font-size="13" text-anchor="middle">No evidence frames recorded.</text>'
        )
    else:
        all_trails = build_frame_trails(frames)
        trail_by_frame = {id(f): all_trails[i] for i, f in enumerate(frames)}
        for i, frame in enumerate(selected):
            col = i % cols
            row = i // cols
            tx = gap + col * (tile_w + gap)
            ty = banner_h + gap + row * (tile_h + gap)
            parts.append(
                _render_tile_svg(
                    frame,
                    x=tx,
                    y=ty,
                    tile_w=tile_w,
                    tile_h=tile_h,
                    hdr_h=hdr_h,
                    cap_h=cap_h,
                    bounds=bounds,
                    map_shapes=shapes,
                    footprint_map=footprint_map,
                    trail_segments=trail_by_frame.get(id(frame)),
                )
            )
    parts.append("</svg>\n")
    return "\n".join(parts)


def compute_frame_durations(
    frames: list[EvidenceFrame],
    *,
    final_hold_s: float = 2.0,
) -> list[float]:
    """Calculate smooth VFR frame durations in seconds from sim-time offsets."""
    if not frames:
        return []
    hold = final_hold_s if final_hold_s > 0.0 else 2.0
    durations: list[float] = []
    for i in range(len(frames) - 1):
        cur = frames[i]
        delta = frames[i + 1].sim_time_s - cur.sim_time_s
        if cur.callout is not None or cur.step_event == "fail":
            dur = max(FAILURE_HOLD_S, cur.hold_s)
        elif cur.step_event == "step_end" or cur.step_event == "perception":
            dur = max(MIN_STEP_HOLD_S, cur.hold_s)
        elif cur.step_event == "step_start":
            dur = max(0.5, cur.hold_s)
        else:
            dur = max(
                MIN_FRAME_DUR_S, min(MAX_MOTION_DUR_S, delta if delta > 0 else MIN_FRAME_DUR_S)
            )
        durations.append(dur)
    last = frames[-1]
    if last.callout is not None or last.step_event == "fail":
        durations.append(max(FAILURE_HOLD_S, hold))
    else:
        durations.append(hold)
    return durations


def build_ffmpeg_concat_manifest(frame_files: list[str], durations: list[float]) -> str:
    """Build an FFmpeg concat demuxer manifest using POSIX slashes and repeating the last file."""
    if not frame_files:
        return ""
    lines: list[str] = []
    for idx, fname in enumerate(frame_files):
        posix = fname.replace("\\", "/")
        dur = durations[idx] if idx < len(durations) and durations[idx] > 0.0 else MIN_FRAME_DUR_S
        lines.append(f"file '{posix}'")
        lines.append(f"duration {dur:.3f}")
    last = frame_files[-1].replace("\\", "/")
    lines.append(f"file '{last}'")
    return "\n".join(lines) + "\n"


def _has_pillow() -> bool:
    return importlib.util.find_spec("PIL") is not None


@lru_cache(maxsize=8)
def _load_font(size: int, bold: bool = False) -> Any:
    """Load a crisp TrueType font across Linux/Windows/macOS with safe bitmap fallback."""
    from PIL import ImageFont

    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/consola.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_transition_slate_pillow(
    *,
    size: tuple[int, int],
    step_idx: int,
    step_total: int,
    step_title: str,
    prev_status: str | None,
    sim_time_s: float,
) -> Any:
    """Render a crisp dark step-transition slate for ``evidence.mp4``."""
    from PIL import Image, ImageDraw

    w, h = size
    img = Image.new("RGBA", (w, h), (7, 11, 20, 255))
    draw = ImageDraw.Draw(img)
    f_big = _load_font(max(20, h // 14), bold=True)
    f_mid = _load_font(max(14, h // 24), bold=True)
    f_sm = _load_font(max(12, h // 32), bold=False)

    draw.rectangle([0, 0, w - 1, 6], fill=(56, 189, 248, 255))
    draw.rectangle([0, h - 6, w - 1, h - 1], fill=(56, 189, 248, 255))

    label = f"STEP {step_idx}/{max(1, step_total)}"
    draw.text((w * 0.5, h * 0.34), label, fill=(56, 189, 248, 255), font=f_mid, anchor="mm")
    draw.text(
        (w * 0.5, h * 0.48), step_title[:56], fill=(248, 250, 252, 255), font=f_big, anchor="mm"
    )
    draw.text(
        (w * 0.5, h * 0.62),
        f"sim_time = {sim_time_s:.2f}s",
        fill=(148, 163, 184, 255),
        font=f_sm,
        anchor="mm",
    )

    if prev_status:
        badge_col = (22, 163, 74, 255) if prev_status == "PASS" else (239, 68, 68, 255)
        bw, bh = 220, 34
        bx, by = (w - bw) // 2, int(h * 0.72)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=6, fill=badge_col)
        draw.text(
            (w * 0.5, by + bh * 0.5),
            f"PREVIOUS: {prev_status}",
            fill=(255, 255, 255, 255),
            font=f_sm,
            anchor="mm",
        )
    return img


def _draw_perception_pillow(
    frame: EvidenceFrame,
    *,
    size: tuple[int, int],
) -> Any:
    """Render a 65%/35% camera viewport + Detection Inspector panel with Pillow."""
    from PIL import Image, ImageDraw

    w, h = size
    hdr_h = max(32, h // 11)
    cap_h = max(36, h // 10)
    vp_h = h - hdr_h - cap_h
    cam_w = int(w * 0.65)
    pb = frame.perception_boxes or {}
    img_w = max(1.0, float(pb.get("width", 640)))
    img_h = max(1.0, float(pb.get("height", 480)))
    sx = cam_w / img_w
    sy = vp_h / img_h

    f_bold = _load_font(max(12, h // 28), bold=True)
    f_mono = _load_font(max(11, h // 32), bold=False)
    f_sm = _load_font(max(10, h // 36), bold=False)

    status_tag, _hex_col, kind = _status_badge_info(frame)
    has_fail = kind == "fail"
    border = (239, 68, 68, 255) if has_fail else (22, 163, 74, 255)

    img = Image.new("RGBA", (w, h), (7, 13, 24, 255))
    draw = ImageDraw.Draw(img)

    # Header bar
    draw.rectangle([0, 0, w, hdr_h], fill=(21, 24, 32, 255))
    step_total = max(1, frame.hud.step_total)
    draw.text(
        (12, hdr_h // 2),
        f"Frame {frame.hud.step_idx}/{step_total}  {frame.hud.step_title}",
        fill=(248, 250, 252, 255),
        font=f_bold,
        anchor="lm",
    )
    st_bbox = draw.textbbox((0, 0), status_tag, font=f_bold)
    badge_w = max(68, (st_bbox[2] - st_bbox[0]) + 24)
    badge_x0 = w - 10 - badge_w
    draw.rounded_rectangle([badge_x0, 6, w - 10, hdr_h - 6], radius=4, fill=border)
    draw.text(
        (badge_x0 + badge_w // 2, hdr_h // 2),
        status_tag,
        fill=(255, 255, 255, 255),
        font=f_bold,
        anchor="mm",
    )

    # Sensor grid
    for i in range(1, 4):
        gx = int(cam_w * i / 4)
        gy = hdr_h + int(vp_h * i / 4)
        draw.line([(gx, hdr_h), (gx, hdr_h + vp_h)], fill=(23, 32, 51, 255), width=1)
        draw.line([(0, gy), (cam_w, gy)], fill=(23, 32, 51, 255), width=1)

    # Raw pre-merge fragments (amber)
    for raw in pb.get("raw_boxes", []):
        bx1, by1 = float(raw.get("x1", 0.0)) * sx, hdr_h + float(raw.get("y1", 0.0)) * sy
        bx2, by2 = float(raw.get("x2", 0.0)) * sx, hdr_h + float(raw.get("y2", 0.0)) * sy
        draw.rectangle([bx1, by1, bx2, by2], outline=(245, 158, 11, 255), width=2)
        draw.text((bx1 + 3, by1 + 3), "raw", fill=(251, 191, 36, 255), font=f_sm)

    # GT object silhouettes + green box
    for box in pb.get("gt", []):
        bx1, by1 = float(box.get("x1", 0.0)) * sx, hdr_h + float(box.get("y1", 0.0)) * sy
        bx2, by2 = float(box.get("x2", 0.0)) * sx, hdr_h + float(box.get("y2", 0.0)) * sy
        cx_b, cy_b = (bx1 + bx2) * 0.5, (by1 + by2) * 0.5
        cls_name = str(box.get("cls", "obj"))
        if "beacon" in cls_name.lower():
            rad = max(8.0, min(bx2 - bx1, by2 - by1) * 0.22)
            draw.ellipse(
                [cx_b - rad * 1.4, cy_b - rad * 1.4, cx_b + rad * 1.4, cy_b + rad * 1.4],
                fill=(120, 53, 15, 255),
            )
            draw.ellipse(
                [cx_b - rad, cy_b - rad, cx_b + rad, cy_b + rad],
                fill=(245, 158, 11, 255),
                outline=(254, 243, 199, 255),
                width=2,
            )
        else:
            draw.rectangle(
                [cx_b - 18, cy_b - 18, cx_b + 18, cy_b + 18],
                fill=(71, 85, 105, 255),
                outline=(148, 163, 184, 255),
                width=2,
            )
        draw.rectangle([bx1, by1, bx2, by2], outline=(34, 197, 94, 255), width=2)
        tid = f"#{box['track_id']}" if box.get("track_id") is not None else ""
        draw.text(
            (bx1, max(hdr_h + 2, by1 - 15)),
            f"GT:{cls_name}{tid}",
            fill=(134, 239, 172, 255),
            font=f_mono,
        )

    # Predictions with IoU & TP/FP badge
    for box in pb.get("pred", []):
        bx1, by1 = float(box.get("x1", 0.0)) * sx, hdr_h + float(box.get("y1", 0.0)) * sy
        bx2, by2 = float(box.get("x2", 0.0)) * sx, hdr_h + float(box.get("y2", 0.0)) * sy
        match_status = str(box.get("match_status", "TP"))
        col = (239, 68, 68, 255) if match_status == "FP" or has_fail else (56, 189, 248, 255)
        iou_val = box.get("iou")
        iou_txt = f" IoU={float(iou_val):.2f}" if iou_val is not None else ""
        draw.rectangle([bx1, by1, bx2, by2], outline=col, width=3)
        draw.text(
            (bx1, min(hdr_h + vp_h - 16, by2 + 4)),
            f"{box.get('cls', 'obj')} {float(box.get('score', 1.0)):.2f}{iou_txt} {match_status}",
            fill=col,
            font=f_mono,
        )

    # Inspector panel (right 35%)
    px = cam_w
    draw.rectangle(
        [px, hdr_h, w, hdr_h + vp_h], fill=(15, 23, 42, 255), outline=(30, 41, 59, 255), width=1
    )
    py = hdr_h + 14
    draw.text((px + 12, py), "DETECTION INSPECTOR", fill=(248, 250, 252, 255), font=f_bold)
    py += 26
    draw.text((px + 12, py), "■ GT target (dashed green)", fill=(134, 239, 172, 255), font=f_sm)
    py += 18
    draw.text((px + 12, py), "■ Pred TP (cyan)", fill=(56, 189, 248, 255), font=f_sm)
    py += 18
    if pb.get("raw_boxes"):
        draw.text((px + 12, py), "■ Raw occluded frag (amber)", fill=(251, 191, 36, 255), font=f_sm)
        py += 18
    py += 10
    for cls_name, info in list((pb.get("class_metrics") or {}).items())[:4]:
        draw.text((px + 12, py), f"Class: {cls_name}", fill=(248, 250, 252, 255), font=f_bold)
        py += 20
        p_val = float(info.get("precision", 0.0))
        r_val = float(info.get("recall", 0.0))
        ids = int(info.get("id_switches", 0))
        draw.text(
            (px + 12, py),
            f"Precision: {p_val:.2f}  TP={info.get('tp', 0)} FP={info.get('fp', 0)}",
            fill=(74, 222, 128, 255),
            font=f_sm,
        )
        py += 18
        draw.text(
            (px + 12, py),
            f"Recall:    {r_val:.2f}  FN={info.get('fn', 0)}",
            fill=(74, 222, 128, 255),
            font=f_sm,
        )
        py += 18
        draw.text((px + 12, py), f"ID Switches: {ids}", fill=(148, 163, 184, 255), font=f_sm)
        py += 22

    # Bottom caption bar + border
    draw.rectangle([0, hdr_h + vp_h, w, h], fill=(2, 6, 23, 255))
    draw.text(
        (12, hdr_h + vp_h + cap_h // 2),
        (frame.caption or frame.hud.step_title)[:88],
        fill=(244, 224, 130, 255),
        font=f_mono,
        anchor="lm",
    )
    draw.rectangle([0, 0, w - 1, h - 1], outline=border, width=3 if has_fail else 2)
    return img


def _draw_frame_pillow(
    frame: EvidenceFrame,
    *,
    size: tuple[int, int],
    bounds: tuple[float, float, float, float],
    map_shapes: list[MapShape],
    override_callout_mode: str | None = None,
    trail_segments: dict[str, list[list[tuple[float, float]]]] | None = None,
) -> Any:
    """Render one ``EvidenceFrame`` into a Pillow RGBA image completely headlessly."""
    if frame.perception_boxes is not None:
        return _draw_perception_pillow(frame, size=size)

    from PIL import Image, ImageDraw

    w, h = size
    hdr_h = max(32, h // 12)
    cap_h = max(36, h // 11)
    vp_h = h - hdr_h - cap_h
    img = Image.new("RGBA", (w, h), (11, 17, 32, 255))
    draw = ImageDraw.Draw(img)

    f_bold = _load_font(max(12, h // 28), bold=True)
    f_mono = _load_font(max(11, h // 32), bold=False)
    f_sm = _load_font(max(10, h // 36), bold=False)

    status_tag, _hex, kind = _status_badge_info(frame)
    has_fail = kind == "fail"
    border = (
        (239, 68, 68, 255)
        if has_fail
        else ((22, 163, 74, 255) if kind == "pass" else (30, 41, 59, 255))
    )

    # Header bar + compact step progress pills (measured dynamically)
    draw.rectangle([0, 0, w, hdr_h], fill=(21, 24, 32, 255))
    step_total = max(1, frame.hud.step_total)
    draw.text(
        (12, hdr_h // 2),
        f"t={frame.sim_time_s:.2f}s  Step {frame.hud.step_idx}/{step_total}: {frame.hud.step_title[:34]}",
        fill=(248, 250, 252, 255),
        font=f_bold,
        anchor="lm",
    )
    st_bbox = draw.textbbox((0, 0), status_tag, font=f_bold)
    badge_w = max(72, (st_bbox[2] - st_bbox[0]) + 24)
    badge_x0 = w - 10 - badge_w
    if 2 <= step_total <= 6:
        pill_w = 24
        pill_gap = 4
        strip_w = step_total * pill_w + (step_total - 1) * pill_gap
        sx_p = badge_x0 - 10 - strip_w
        for s_num in range(1, step_total + 1):
            px0 = sx_p + (s_num - 1) * (pill_w + pill_gap)
            if s_num < frame.hud.step_idx:
                p_col = (22, 163, 74, 255)
            elif s_num == frame.hud.step_idx:
                p_col = (2, 132, 199, 255)
            else:
                p_col = (51, 65, 85, 255)
            draw.rounded_rectangle([px0, 9, px0 + pill_w, hdr_h - 9], radius=4, fill=p_col)
            draw.text(
                (px0 + pill_w // 2, hdr_h // 2),
                f"{s_num}",
                fill=(255, 255, 255, 255),
                font=f_sm,
                anchor="mm",
            )
    badge_bg = (
        (239, 68, 68, 255)
        if has_fail
        else ((22, 163, 74, 255) if kind == "pass" else (2, 132, 199, 255))
    )
    draw.rounded_rectangle([badge_x0, 6, w - 10, hdr_h - 6], radius=4, fill=badge_bg)
    draw.text(
        (badge_x0 + badge_w // 2, hdr_h // 2),
        status_tag,
        fill=(255, 255, 255, 255),
        font=f_bold,
        anchor="mm",
    )

    # 1m coordinate grid
    for gx in range(math.floor(bounds[0]), math.ceil(bounds[1]) + 1):
        sx_g, _ = _world_to_screen(float(gx), 0.0, bounds, 0, hdr_h, w, vp_h)
        if 0 <= sx_g <= w:
            draw.line([(sx_g, hdr_h), (sx_g, hdr_h + vp_h)], fill=(23, 32, 51, 255), width=1)
    for gy in range(math.floor(bounds[2]), math.ceil(bounds[3]) + 1):
        _, sy_g = _world_to_screen(0.0, float(gy), bounds, 0, hdr_h, w, vp_h)
        if hdr_h <= sy_g <= hdr_h + vp_h:
            draw.line([(0, sy_g), (w, sy_g)], fill=(23, 32, 51, 255), width=1)

    # Static SDF obstacles (skip huge floor rectangle when auto-zoomed)
    for shape in map_shapes:
        if not shape.is_static or shape.is_floor:
            continue
        sx_s, sy_s = _world_to_screen(shape.x, shape.y, bounds, 0, hdr_h, w, vp_h)
        if shape.kind == "box":
            bw = _scale_len(shape.width, bounds, w, vp_h)
            bh = _scale_len(shape.depth, bounds, w, vp_h)
            draw.rectangle(
                [sx_s - bw * 0.5, sy_s - bh * 0.5, sx_s + bw * 0.5, sy_s + bh * 0.5],
                fill=(51, 65, 85, 255),
                outline=(100, 116, 139, 255),
                width=2,
            )
        else:
            rad = _scale_len(shape.radius, bounds, w, vp_h)
            draw.ellipse(
                [sx_s - rad, sy_s - rad, sx_s + rad, sy_s + rad],
                fill=(71, 85, 105, 255),
                outline=(148, 163, 184, 255),
                width=2,
            )

    # Trajectory trails
    trails_to_draw: list[list[tuple[float, float]]] = []
    if trail_segments is not None:
        for segs in trail_segments.values():
            trails_to_draw.extend(segs)
    else:
        for raw_trail in frame.pose_history.values():
            if len(raw_trail) >= 2:
                trails_to_draw.append(
                    [(float(p.get("x", 0.0)), float(p.get("y", 0.0))) for p in raw_trail]
                )
    for seg in trails_to_draw:
        if len(seg) >= 2:
            pts = [_world_to_screen(px, py, bounds, 0, hdr_h, w, vp_h) for px, py in seg]
            draw.line(pts, fill=(56, 189, 248, 255), width=3)

    # Expected target rings (both PASS and FAIL)
    targets = list(frame.expected_targets)
    if frame.callout and frame.callout.target_pose:
        targets.append(
            {
                "x": frame.callout.target_pose["x"],
                "y": frame.callout.target_pose["y"],
                "tol_m": frame.callout.tol_m or 0.05,
            }
        )
    for tgt in targets:
        tsx, tsy = _world_to_screen(
            float(tgt.get("x", 0.0)), float(tgt.get("y", 0.0)), bounds, 0, hdr_h, w, vp_h
        )
        tol_r = max(10.0, _scale_len(float(tgt.get("tol_m", 0.05)), bounds, w, vp_h))
        draw.ellipse(
            [tsx - tol_r, tsy - tol_r, tsx + tol_r, tsy + tol_r],
            outline=(34, 197, 94, 255),
            width=2,
        )
        if override_callout_mode == "expected":
            draw.text(
                (tsx + tol_r + 8, tsy),
                "EXPECTED TARGET",
                fill=(134, 239, 172, 255),
                font=f_bold,
                anchor="lm",
            )

    # Oriented robot footprints + heading nose + staggered labels
    footprint_map = {s.name: s for s in map_shapes if not s.is_static and not s.is_floor}
    if override_callout_mode != "expected":
        for idx_e, (entity, pose) in enumerate(sorted(frame.poses.items())):
            rx, ry = _world_to_screen(pose.x, pose.y, bounds, 0, hdr_h, w, vp_h)
            fp = footprint_map.get(entity)
            rw = max(24.0, _scale_len(fp.width if fp and fp.width > 0 else 0.4, bounds, w, vp_h))
            rh = max(18.0, _scale_len(fp.depth if fp and fp.depth > 0 else 0.3, bounds, w, vp_h))
            col = (
                (239, 68, 68, 255)
                if (frame.callout and frame.callout.entity == entity)
                else (56, 189, 248, 255)
            )
            poly = _robot_polygon_points(rx, ry, rw, rh, pose.yaw)
            draw.polygon(poly, fill=col, outline=(248, 250, 252, 255), width=2)
            ax = rx + math.cos(pose.yaw) * max(16.0, rw * 0.72)
            ay = ry - math.sin(pose.yaw) * max(16.0, rw * 0.72)
            draw.line([(rx, ry), (ax, ay)], fill=(248, 250, 252, 255), width=3)
            lbl_y = ry - rh * 0.7 - 10 if idx_e % 2 == 0 else ry + rh * 0.7 + 12
            draw.text((rx, lbl_y), entity, fill=(226, 232, 240, 255), font=f_mono, anchor="mm")

    # 1m scale bar bottom-left
    bar_px = _scale_len(1.0, bounds, w, vp_h)
    draw.line(
        [(16, hdr_h + vp_h - 14), (16 + bar_px, hdr_h + vp_h - 14)],
        fill=(148, 163, 184, 255),
        width=2,
    )
    draw.text(
        (22 + bar_px, hdr_h + vp_h - 14), "1.0m", fill=(148, 163, 184, 255), font=f_sm, anchor="lm"
    )

    # Top-right HUD pill (measured dynamically)
    rtf_str = f"{frame.hud.rtf:.2f}" if frame.hud.rtf is not None else "-"
    hud_txt = f"RTF {rtf_str} | P:{frame.hud.expectations_passed} F:{frame.hud.expectations_failed}"
    hud_bbox = draw.textbbox((0, 0), hud_txt, font=f_sm)
    hud_w = max(140, (hud_bbox[2] - hud_bbox[0]) + 20)
    draw.rounded_rectangle(
        [w - 10 - hud_w, hdr_h + 8, w - 10, hdr_h + 32], radius=4, fill=(0, 0, 0, 200)
    )
    draw.text((w - 20, hdr_h + 20), hud_txt, fill=(226, 232, 240, 255), font=f_sm, anchor="rm")

    # PASS or FAIL card
    if frame.callout is not None:
        cy = hdr_h + vp_h - 70
        draw.rounded_rectangle(
            [14, cy, w - 14, cy + 56],
            radius=5,
            fill=(42, 10, 10, 235),
            outline=(239, 68, 68, 255),
            width=2,
        )
        draw.text(
            (24, cy + 16),
            f"EXPECTED: {frame.callout.expected}"[:86],
            fill=(252, 165, 165, 255),
            font=f_mono,
            anchor="lm",
        )
        draw.text(
            (24, cy + 38),
            f"ACTUAL:   {frame.callout.actual}  {frame.callout.delta}"[:86],
            fill=(254, 202, 202, 255),
            font=f_mono,
            anchor="lm",
        )
    elif frame.checks and frame.step_event == "step_end":
        first = frame.checks[0]
        cy = hdr_h + vp_h - 46
        draw.rounded_rectangle(
            [14, cy, w - 14, cy + 32],
            radius=5,
            fill=(5, 46, 22, 230),
            outline=(34, 197, 94, 255),
            width=1,
        )
        draw.text(
            (24, cy + 16),
            f"PASS: {first.get('name', '')} -> {first.get('actual', '')} (exp {first.get('expected', '')})"[
                :86
            ],
            fill=(134, 239, 172, 255),
            font=f_sm,
            anchor="lm",
        )

    # Bottom caption bar + crisp frame border
    draw.rectangle([0, hdr_h + vp_h, w, h], fill=(2, 6, 23, 255))
    cap_text = frame.caption or frame.hud.step_title
    if override_callout_mode == "actual" and frame.callout:
        cap_text = f"ACTUAL: {frame.callout.actual} ({frame.callout.label})"
    elif override_callout_mode == "expected" and frame.callout:
        cap_text = f"EXPECTED: {frame.callout.expected}"
    elif override_callout_mode == "summary" and frame.callout:
        cap_text = f"SUMMARY: {frame.callout.expected} vs {frame.callout.actual}"
    draw.text(
        (12, hdr_h + vp_h + cap_h // 2),
        cap_text[:90],
        fill=(244, 224, 130, 255),
        font=f_mono,
        anchor="lm",
    )
    draw.rectangle([0, 0, w - 1, h - 1], outline=border, width=3 if has_fail else 2)
    return img


def _draw_step_ribbon_overlay(
    base_img: Any,
    *,
    step_idx: int,
    step_total: int,
    step_title: str,
    prev_status: str | None,
    y_offset: int,
    alpha: float,
) -> Any:
    """Composite a non-blocking semi-transparent step transition ribbon over the live scene."""
    from PIL import Image, ImageDraw

    w, h = base_img.size
    hdr_h = max(32, h // 12)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    f_bold = _load_font(max(13, h // 32), bold=True)
    f_sm = _load_font(max(11, h // 40), bold=False)

    # Subtle cyan header accent sweep so the step change catches the eye without blocking the map.
    sweep_a = max(0, min(255, int(230 * alpha)))
    od.rectangle([0, hdr_h - 3, w, hdr_h], fill=(56, 189, 248, sweep_a))

    main_text = f"STEP {step_idx}/{max(1, step_total)}  {step_title[:42]}"
    main_bbox = od.textbbox((0, 0), main_text, font=f_bold)
    main_w = main_bbox[2] - main_bbox[0]

    pill_text = f"PREV: {prev_status}" if prev_status else ""
    pill_w = 0
    if pill_text:
        p_bbox = od.textbbox((0, 0), pill_text, font=f_sm)
        pill_w = (p_bbox[2] - p_bbox[0]) + 18

    rx0 = 14
    ry0 = hdr_h + y_offset
    pad_left = 18
    gap_pill = 14 if pill_w else 0
    pad_right = 14
    rw = min(w - 240, pad_left + main_w + gap_pill + pill_w + pad_right)
    rh = 38
    bg_a = max(0, min(230, int(218 * alpha)))
    bd_a = max(0, min(255, int(255 * alpha)))
    tx_a = max(0, min(255, int(255 * alpha)))
    od.rounded_rectangle(
        [rx0, ry0, rx0 + rw, ry0 + rh],
        radius=6,
        fill=(15, 23, 42, bg_a),
        outline=(56, 189, 248, bd_a),
        width=2,
    )
    od.rectangle([rx0 + 2, ry0 + 6, rx0 + 6, ry0 + rh - 6], fill=(56, 189, 248, bd_a))
    od.text(
        (rx0 + pad_left, ry0 + rh // 2),
        main_text,
        fill=(248, 250, 252, tx_a),
        font=f_bold,
        anchor="lm",
    )
    if pill_text:
        p_col = (22, 163, 74, tx_a) if prev_status == "PASS" else (239, 68, 68, tx_a)
        px1 = rx0 + rw - pad_right
        px0 = px1 - pill_w
        od.rounded_rectangle([px0, ry0 + 8, px1, ry0 + rh - 8], radius=4, fill=p_col)
        od.text(
            (px0 + pill_w // 2, ry0 + rh // 2),
            pill_text,
            fill=(255, 255, 255, tx_a),
            font=f_sm,
            anchor="mm",
        )
    return Image.alpha_composite(base_img.convert("RGBA"), overlay)


def render_bundle_media(
    bundle_dir: Path,
    *,
    formats: tuple[str, ...] = ("png", "mp4"),
    ffmpeg_bin: str = "ffmpeg",
    max_tiles: int = 16,
) -> dict[str, Any]:
    """Render ``evidence_sheet.png`` and/or ``evidence.mp4`` from ``raw_frames/frames_meta.json``."""
    status_path = bundle_dir / "media_status.json"
    meta_path = bundle_dir / "raw_frames" / "frames_meta.json"
    if not meta_path.is_file():
        status = {
            "status": "skipped",
            "reason": "raw_frames/frames_meta.json not found",
            "outputs": [],
        }
        status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
        return status

    want_png = "png" in formats or "all" in formats
    want_mp4 = "mp4" in formats or "all" in formats
    missing: list[str] = []
    if (want_png or want_mp4) and not _has_pillow():
        missing.append("pillow (install romarionette[media])")
    if want_mp4 and shutil.which(ffmpeg_bin) is None:
        missing.append("ffmpeg binary not found in PATH")

    if missing and (want_png and not _has_pillow()):
        status = {"status": "skipped", "reason": "; ".join(missing), "outputs": []}
        status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
        return status

    raw = json.loads(meta_path.read_text(encoding="utf-8"))
    frames = [EvidenceFrame.from_dict(item) for item in raw.get("frames", [])]
    shapes = [MapShape(**item) for item in raw.get("map_shapes", [])]
    if not frames:
        status = {"status": "skipped", "reason": "zero frames in frames_meta.json", "outputs": []}
        status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
        return status

    bounds = _compute_world_bounds(frames, shapes)
    all_trails = build_frame_trails(frames)
    trail_by_frame = {id(f): all_trails[i] for i, f in enumerate(frames)}
    outputs: list[str] = []
    notes: list[str] = list(missing)

    if want_png and _has_pillow():
        from PIL import Image

        selected = sample_evidence_frames(frames, max_tiles=max_tiles)
        cols = min(4, len(selected))
        rows = (len(selected) + 3) // 4
        tile_w, tile_h, gap = 560, 360, 12
        sheet = Image.new(
            "RGBA",
            (cols * tile_w + (cols + 1) * gap, rows * tile_h + (rows + 1) * gap),
            (7, 11, 20, 255),
        )
        for idx, frame in enumerate(selected):
            tile = _draw_frame_pillow(
                frame,
                size=(tile_w, tile_h),
                bounds=bounds,
                map_shapes=shapes,
                trail_segments=trail_by_frame.get(id(frame)),
            )
            sheet.paste(tile, (gap + (idx % 4) * (tile_w + gap), gap + (idx // 4) * (tile_h + gap)))
        png_path = bundle_dir / "evidence_sheet.png"
        sheet.save(png_path, format="PNG")
        outputs.append(str(png_path.name))

    if want_mp4 and _has_pillow() and shutil.which(ffmpeg_bin) is not None:
        with tempfile.TemporaryDirectory(prefix="marionette_vid_") as tmp:
            tmp_dir = Path(tmp)
            frame_files: list[str] = []
            durations = compute_frame_durations(frames, final_hold_s=2.0)
            out_durs: list[float] = []
            prev_step: tuple[int, str] | None = None
            prev_status: str | None = None

            for idx, frame in enumerate(frames):
                cur_step = (frame.hud.step_idx, frame.hud.step_title)
                img = _draw_frame_pillow(
                    frame,
                    size=(960, 600),
                    bounds=bounds,
                    map_shapes=shapes,
                    trail_segments=all_trails[idx],
                )
                if (
                    frame.perception_boxes is None
                    and prev_step != cur_step
                    and frame.hud.step_idx > 0
                ):
                    # Smooth 5-frame non-blocking ribbon transition over the LIVE arena (~0.65s total).
                    ribbon_steps = (
                        (-10, 0.45, 0.08),
                        (4, 0.90, 0.08),
                        (8, 0.95, 0.35),
                        (8, 0.50, 0.07),
                        (8, 0.15, 0.07),
                    )
                    for y_off, alpha, dur in ribbon_steps:
                        r_img = _draw_step_ribbon_overlay(
                            img,
                            step_idx=frame.hud.step_idx,
                            step_total=frame.hud.step_total,
                            step_title=frame.hud.step_title,
                            prev_status=prev_status,
                            y_offset=y_off,
                            alpha=alpha,
                        )
                        r_name = f"frame_{len(frame_files) + 1:05d}.png"
                        r_img.save(tmp_dir / r_name, format="PNG")
                        frame_files.append(r_name)
                        out_durs.append(dur)

                name = f"frame_{len(frame_files) + 1:05d}.png"
                img.save(tmp_dir / name, format="PNG")
                frame_files.append(name)
                out_durs.append(durations[idx])

                prev_step = cur_step
                if frame.callout is not None or frame.step_event == "fail":
                    prev_status = "FAIL"
                elif frame.step_event == "step_end":
                    prev_status = "PASS"

            last = frames[-1]
            if last.callout is not None and last.callout.target_pose is not None:
                for mode, hold in (
                    ("actual", FAILURE_HOLD_S),
                    ("expected", EXPECTED_HOLD_S),
                    ("summary", SUMMARY_HOLD_S),
                ):
                    img = _draw_frame_pillow(
                        last,
                        size=(960, 600),
                        bounds=bounds,
                        map_shapes=shapes,
                        override_callout_mode=mode,
                        trail_segments=all_trails[-1],
                    )
                    name = f"frame_{len(frame_files) + 1:05d}.png"
                    img.save(tmp_dir / name, format="PNG")
                    frame_files.append(name)
                    out_durs.append(hold)

            manifest = build_ffmpeg_concat_manifest(frame_files, out_durs)
            (tmp_dir / "frames.txt").write_text(manifest, encoding="utf-8")
            mp4_path = bundle_dir / "evidence.mp4"
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    "frames.txt",
                    "-vf",
                    "fps=30",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    "20",
                    "-movflags",
                    "+faststart",
                    str(mp4_path.resolve()),
                ],
                cwd=tmp_dir,
                check=False,
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                outputs.append(str(mp4_path.name))
            else:
                notes.append(f"ffmpeg failed (rc={proc.returncode}): {proc.stderr.strip()[:200]}")

    overall = "rendered" if outputs and not notes else ("partial" if outputs else "skipped")
    status = {"status": overall, "outputs": outputs, "reason": "; ".join(notes) if notes else "ok"}
    status_path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    return status


def stitch_comparison_video(
    cand_mp4: Path,
    base_mp4: Path,
    *,
    slate_title: str,
    out_mp4: Path,
    ffmpeg_bin: str = "ffmpeg",
    no_slate: bool = False,
) -> dict[str, Any]:
    """Concatenate candidate and baseline MP4 reels (with optional transition slate)."""
    if shutil.which(ffmpeg_bin) is None:
        return {"status": "skipped", "reason": "ffmpeg binary not found in PATH", "output": None}
    if not cand_mp4.is_file() or not base_mp4.is_file():
        return {"status": "skipped", "reason": "candidate or baseline mp4 missing", "output": None}

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="marionette_cmp_") as tmp:
        tmp_dir = Path(tmp)
        clips: list[str] = [f"file '{cand_mp4.resolve().as_posix()}'"]
        if not no_slate and slate_title and _has_pillow():
            slate = _draw_transition_slate_pillow(
                size=(960, 600),
                step_idx=2,
                step_total=2,
                step_title=slate_title,
                prev_status=None,
                sim_time_s=0.0,
            )
            slate_png = tmp_dir / "slate.png"
            slate.save(slate_png, format="PNG")
            slate_mp4 = tmp_dir / "slate.mp4"
            sp = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(slate_png),
                    "-t",
                    "1.5",
                    "-vf",
                    "fps=30",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:v",
                    "libx264",
                    str(slate_mp4),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if sp.returncode == 0:
                clips.append(f"file '{slate_mp4.resolve().as_posix()}'")
        clips.append(f"file '{base_mp4.resolve().as_posix()}'")
        concat_file = tmp_dir / "concat.txt"
        concat_file.write_text("\n".join(clips) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-c",
                "copy",
                str(out_mp4.resolve()),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            return {"status": "failed", "reason": proc.stderr.strip()[:200], "output": None}
    return {"status": "rendered", "reason": "ok", "output": str(out_mp4)}


__all__ = [
    "EXPECTED_HOLD_S",
    "FAILURE_HOLD_S",
    "MAX_MOTION_DUR_S",
    "MIN_FRAME_DUR_S",
    "MIN_STEP_HOLD_S",
    "SLATE_DUR_S",
    "SUMMARY_HOLD_S",
    "EvidenceFrame",
    "EvidenceRecorder",
    "FailureCallout",
    "HudSnapshot",
    "MapShape",
    "build_ffmpeg_concat_manifest",
    "build_frame_trails",
    "compute_frame_durations",
    "load_sdf_map_geometry",
    "render_bundle_media",
    "render_evidence_sheet_svg",
    "sample_evidence_frames",
    "stitch_comparison_video",
]
