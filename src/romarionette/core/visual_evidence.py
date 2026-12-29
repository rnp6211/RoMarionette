"""Headless 2D tactical visual evidence, SDF map parsing, SVG sheets, and optional media/video."""

from __future__ import annotations

import html
import importlib.util
import json
import math
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from romarionette.core.sim_bridge import Pose

MIN_FRAME_DUR_S = 0.033
MIN_STEP_HOLD_S = 1.5
FAILURE_HOLD_S = 4.0
EXPECTED_HOLD_S = 4.0
SUMMARY_HOLD_S = 2.0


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

    def to_dict(self) -> dict[str, Any]:
        """Serialize frame metadata to a JSON-compatible dictionary."""
        return {
            "frame_idx": self.frame_idx,
            "sim_time_s": round(self.sim_time_s, 4),
            "hud": asdict(self.hud),
            "poses": {k: asdict(v) for k, v in self.poses.items()},
            "pose_history": self.pose_history,
            "keyframe": self.keyframe,
            "hold_s": self.hold_s,
            "caption": self.caption,
            "callout": asdict(self.callout) if self.callout is not None else None,
            "image_relpath": self.image_relpath,
            "perception_boxes": self.perception_boxes,
        }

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
        )


def _parse_pose_text(text: str | None) -> tuple[float, float, float]:
    """Parse SDF ``<pose>x y z r p y</pose>`` into ``(x, y, yaw)``."""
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
        ):
            priority.append(idx)

    if len(priority) >= max_tiles:
        chosen_indices: list[int] = []
        last = len(priority) - 1
        for i in range(max_tiles):
            pick = priority[i * last // (max_tiles - 1)]
            if pick not in chosen_indices:
                chosen_indices.append(pick)
        # Guarantee any failure frame stays included even under extreme downsampling.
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
    """Return square-ish ``(min_x, max_x, min_y, max_y)`` covering shapes, poses, and targets."""
    xs: list[float] = []
    ys: list[float] = []
    for shape in map_shapes:
        if shape.is_floor:
            xs.extend([shape.x - shape.width * 0.5, shape.x + shape.width * 0.5])
            ys.extend([shape.y - shape.depth * 0.5, shape.y + shape.depth * 0.5])
        elif shape.is_static:
            r = shape.radius if shape.kind != "box" else max(shape.width, shape.depth) * 0.5
            xs.extend([shape.x - r, shape.x + r])
            ys.extend([shape.y - r, shape.y + r])
    for frame in frames:
        for pose in frame.poses.values():
            xs.append(pose.x)
            ys.append(pose.y)
        if frame.callout and frame.callout.target_pose:
            xs.append(float(frame.callout.target_pose.get("x", 0.0)))
            ys.append(float(frame.callout.target_pose.get("y", 0.0)))
    if not xs or not ys:
        return (-2.5, 2.5, -2.5, 2.5)
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    pad_x = max(0.8, (max_x - min_x) * 0.15)
    pad_y = max(0.8, (max_y - min_y) * 0.15)
    return (min_x - pad_x, max_x + pad_x, min_y - pad_y, max_y + pad_y)


def _world_to_svg(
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
    sx = cx + (wx - mid_x) * scale
    sy = cy - (wy - mid_y) * scale
    return (sx, sy)


def _scale_len(
    length_m: float,
    bounds: tuple[float, float, float, float],
    rw: float,
    rh: float,
) -> float:
    min_x, max_x, min_y, max_y = bounds
    scale = min(rw / max(1e-6, max_x - min_x), rh / max(1e-6, max_y - min_y))
    return max(2.0, length_m * scale)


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
) -> str:
    has_fail = frame.callout is not None
    has_err = frame.hud.ros_errors > 0 or frame.hud.expectations_failed > 0
    border_col = "#ef4444" if (has_fail or has_err) else "#1e293b"
    border_w = 3 if (has_fail or has_err) else 1
    status_tag = (
        "FAIL"
        if has_fail
        else (f"ERR:{frame.hud.ros_errors + frame.hud.expectations_failed}" if has_err else "OK")
    )
    status_col = "#ef4444" if (has_fail or has_err) else "#f4e082"

    vp_y = y + hdr_h
    vp_h = tile_h - hdr_h - cap_h
    step_total = max(1, frame.hud.step_total)
    left_lbl = html.escape(
        f"{frame.sim_time_s:.2f}s  Step {frame.hud.step_idx}/{step_total}", quote=True
    )
    caption_raw = frame.callout.label if frame.callout else (frame.caption or frame.hud.step_title)
    caption = html.escape(caption_raw[:68], quote=True)
    rtf_str = f"{frame.hud.rtf:.2f}" if frame.hud.rtf is not None else "-"
    hud_pill = html.escape(
        f"t {frame.sim_time_s:.2f}s  RTF {rtf_str}  P:{frame.hud.expectations_passed}  F:{frame.hud.expectations_failed}",
        quote=True,
    )

    parts: list[str] = [
        "<g>",
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{tile_h}" fill="#0f172a" stroke="{border_col}" stroke-width="{border_w}" rx="4"/>',
        f'<rect x="{x}" y="{y}" width="{tile_w}" height="{hdr_h}" fill="#151820"/>',
        f'<text x="{x + 10}" y="{y + 17}" fill="#f8fafc" font-family="monospace" font-size="11">{left_lbl}</text>',
        f'<text x="{x + tile_w - 10}" y="{y + 17}" fill="{status_col}" font-family="monospace" font-size="11" font-weight="bold" text-anchor="end">{html.escape(status_tag, quote=True)}</text>',
    ]

    if frame.perception_boxes is not None:
        pb = frame.perception_boxes
        img_w = max(1.0, float(pb.get("width", 640)))
        img_h = max(1.0, float(pb.get("height", 480)))
        sx_scale = tile_w / img_w
        sy_scale = vp_h / img_h
        for box in pb.get("gt", []):
            bx1 = x + float(box.get("x1", 0.0)) * sx_scale
            by1 = vp_y + float(box.get("y1", 0.0)) * sy_scale
            bw = max(2.0, (float(box.get("x2", 0.0)) - float(box.get("x1", 0.0))) * sx_scale)
            bh = max(2.0, (float(box.get("y2", 0.0)) - float(box.get("y1", 0.0))) * sy_scale)
            lbl = html.escape(
                f"GT:{box.get('cls', 'obj')}"
                + (f"#{box['track_id']}" if box.get("track_id") is not None else ""),
                quote=True,
            )
            parts.append(
                f'<rect x="{bx1:.1f}" y="{by1:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                f'fill="rgba(34,197,94,0.12)" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,2"/>'
            )
            parts.append(
                f'<text x="{bx1:.1f}" y="{max(vp_y + 11, by1 - 3):.1f}" fill="#86efac" font-family="monospace" font-size="9">{lbl}</text>'
            )
        for box in pb.get("pred", []):
            bx1 = x + float(box.get("x1", 0.0)) * sx_scale
            by1 = vp_y + float(box.get("y1", 0.0)) * sy_scale
            bw = max(2.0, (float(box.get("x2", 0.0)) - float(box.get("x1", 0.0))) * sx_scale)
            bh = max(2.0, (float(box.get("y2", 0.0)) - float(box.get("y1", 0.0))) * sy_scale)
            p_col = "#ef4444" if has_fail else "#38bdf8"
            lbl = html.escape(
                f"{box.get('cls', 'obj')} {float(box.get('score', 1.0)):.2f}", quote=True
            )
            parts.append(
                f'<rect x="{bx1:.1f}" y="{by1:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                f'fill="none" stroke="{p_col}" stroke-width="1.5"/>'
            )
            parts.append(
                f'<text x="{bx1:.1f}" y="{min(vp_y + vp_h - 4, by1 + bh + 10):.1f}" fill="{p_col}" font-family="monospace" font-size="9">{lbl}</text>'
            )
        hud_text_p = html.escape(str(pb.get("hud_summary") or hud_pill), quote=True)
        parts.append(
            f'<rect x="{x + tile_w - 224}" y="{vp_y + 6}" width="216" height="18" fill="#000000" fill-opacity="0.72" rx="3"/>'
        )
        parts.append(
            f'<text x="{x + tile_w - 14}" y="{vp_y + 18}" fill="#e2e8f0" font-family="monospace" font-size="9" text-anchor="end">{hud_text_p}</text>'
        )
        cap_y = vp_y + vp_h
        parts.append(
            f'<rect x="{x}" y="{cap_y}" width="{tile_w}" height="{cap_h}" fill="#000000"/>'
        )
        parts.append(
            f'<text x="{x + 10}" y="{cap_y + 18}" fill="#f4e082" font-family="sans-serif" font-size="11">{caption}</text>'
        )
        parts.append("</g>")
        return "\n".join(parts)

    # 1m coordinate grid
    gx_start = math.floor(bounds[0])
    gx_end = math.ceil(bounds[1])
    gy_start = math.floor(bounds[2])
    gy_end = math.ceil(bounds[3])
    for gx in range(gx_start, gx_end + 1):
        sx, _ = _world_to_svg(float(gx), 0.0, bounds, x, vp_y, tile_w, vp_h)
        parts.append(
            f'<line x1="{sx:.1f}" y1="{vp_y}" x2="{sx:.1f}" y2="{vp_y + vp_h}" stroke="#1e293b" stroke-width="1"/>'
        )
    for gy in range(gy_start, gy_end + 1):
        _, sy = _world_to_svg(0.0, float(gy), bounds, x, vp_y, tile_w, vp_h)
        parts.append(
            f'<line x1="{x}" y1="{sy:.1f}" x2="{x + tile_w}" y2="{sy:.1f}" stroke="#1e293b" stroke-width="1"/>'
        )

    # Static SDF map shapes
    for shape in map_shapes:
        if not shape.is_static:
            continue
        sx, sy = _world_to_svg(shape.x, shape.y, bounds, x, vp_y, tile_w, vp_h)
        if shape.is_floor and shape.kind == "box":
            fw = _scale_len(shape.width, bounds, tile_w, vp_h)
            fh = _scale_len(shape.depth, bounds, tile_w, vp_h)
            parts.append(
                f'<rect x="{sx - fw * 0.5:.1f}" y="{sy - fh * 0.5:.1f}" width="{fw:.1f}" height="{fh:.1f}" fill="#111827" stroke="#334155" stroke-width="1"/>'
            )
        elif shape.kind == "box":
            bw = _scale_len(shape.width, bounds, tile_w, vp_h)
            bh = _scale_len(shape.depth, bounds, tile_w, vp_h)
            deg = -math.degrees(shape.yaw)
            parts.append(
                f'<rect x="{sx - bw * 0.5:.1f}" y="{sy - bh * 0.5:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="#334155" stroke="#64748b" stroke-width="1" transform="rotate({deg:.1f} {sx:.1f} {sy:.1f})"/>'
            )
        else:
            rad = _scale_len(shape.radius, bounds, tile_w, vp_h)
            parts.append(
                f'<circle cx="{sx:.1f}" cy="{sy:.1f}" r="{rad:.1f}" fill="#475569" stroke="#94a3b8" stroke-width="1"/>'
            )

    # Trajectory trails
    for entity, trail in frame.pose_history.items():
        if len(trail) < 2:
            continue
        pts = " ".join(
            f"{_world_to_svg(float(p.get('x', 0.0)), float(p.get('y', 0.0)), bounds, x, vp_y, tile_w, vp_h)[0]:.1f},"
            f"{_world_to_svg(float(p.get('x', 0.0)), float(p.get('y', 0.0)), bounds, x, vp_y, tile_w, vp_h)[1]:.1f}"
            for p in trail
        )
        parts.append(
            f'<polyline points="{pts}" fill="none" stroke="#38bdf8" stroke-width="1.5" stroke-dasharray="3,2" opacity="0.75"/>'
        )

    # Expected target tolerance circle + error vector on callout
    if frame.callout and frame.callout.target_pose:
        tx = float(frame.callout.target_pose.get("x", 0.0))
        ty = float(frame.callout.target_pose.get("y", 0.0))
        tsx, tsy = _world_to_svg(tx, ty, bounds, x, vp_y, tile_w, vp_h)
        tol_r = _scale_len(frame.callout.tol_m or 0.05, bounds, tile_w, vp_h)
        parts.append(
            f'<circle cx="{tsx:.1f}" cy="{tsy:.1f}" r="{max(6.0, tol_r):.1f}" '
            f'fill="rgba(34,197,94,0.12)" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,2"/>'
        )
        if frame.callout.actual_pose:
            ax = float(frame.callout.actual_pose.get("x", 0.0))
            ay = float(frame.callout.actual_pose.get("y", 0.0))
            asx, asy = _world_to_svg(ax, ay, bounds, x, vp_y, tile_w, vp_h)
            parts.append(
                f'<line x1="{asx:.1f}" y1="{asy:.1f}" x2="{tsx:.1f}" y2="{tsy:.1f}" stroke="#ef4444" stroke-width="2"/>'
            )

    # Robot footprints + heading arrows
    for entity, pose in frame.poses.items():
        rx, ry = _world_to_svg(pose.x, pose.y, bounds, x, vp_y, tile_w, vp_h)
        fp = footprint_map.get(entity)
        rw = _scale_len(fp.width if fp and fp.width > 0 else 0.4, bounds, tile_w, vp_h)
        rh = _scale_len(fp.depth if fp and fp.depth > 0 else 0.3, bounds, tile_w, vp_h)
        deg = -math.degrees(pose.yaw)
        color = "#ef4444" if (frame.callout and frame.callout.entity == entity) else "#38bdf8"
        parts.append(
            f'<rect x="{rx - rw * 0.5:.1f}" y="{ry - rh * 0.5:.1f}" width="{rw:.1f}" height="{rh:.1f}" '
            f'fill="{color}" fill-opacity="0.35" stroke="{color}" stroke-width="1.5" rx="2" '
            f'transform="rotate({deg:.1f} {rx:.1f} {ry:.1f})"/>'
        )
        ax = rx + math.cos(pose.yaw) * max(10.0, rw * 0.8)
        ay = ry - math.sin(pose.yaw) * max(10.0, rw * 0.8)
        parts.append(
            f'<line x1="{rx:.1f}" y1="{ry:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" stroke="#f8fafc" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{rx:.1f}" y="{ry - rh * 0.5 - 4:.1f}" fill="#cbd5e1" font-family="monospace" font-size="9" text-anchor="middle">{html.escape(entity, quote=True)}</text>'
        )

    # Floating top-right HUD pill
    parts.append(
        f'<rect x="{x + tile_w - 224}" y="{vp_y + 6}" width="216" height="18" fill="#000000" fill-opacity="0.72" rx="3"/>'
    )
    parts.append(
        f'<text x="{x + tile_w - 14}" y="{vp_y + 18}" fill="#e2e8f0" font-family="monospace" font-size="9" text-anchor="end">{hud_pill}</text>'
    )

    # Failure diagnostic card
    if frame.callout is not None:
        card_y = vp_y + vp_h - 46
        exp_t = html.escape(f"EXPECTED: {frame.callout.expected}", quote=True)
        act_t = html.escape(
            f"ACTUAL:   {frame.callout.actual}"
            + (f" (Δ={frame.callout.delta})" if frame.callout.delta else ""),
            quote=True,
        )
        parts.append(
            f'<rect x="{x + 8}" y="{card_y}" width="{tile_w - 16}" height="40" fill="#1f0a0a" fill-opacity="0.92" stroke="#ef4444" stroke-width="1" rx="3"/>'
        )
        parts.append(
            f'<text x="{x + 14}" y="{card_y + 15}" fill="#fca5a5" font-family="monospace" font-size="9">{exp_t}</text>'
        )
        parts.append(
            f'<text x="{x + 14}" y="{card_y + 30}" fill="#fecaca" font-family="monospace" font-size="9">{act_t}</text>'
        )

    # Bottom caption bar
    cap_y = vp_y + vp_h
    parts.append(f'<rect x="{x}" y="{cap_y}" width="{tile_w}" height="{cap_h}" fill="#000000"/>')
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
    tile_w = 400
    tile_h = 260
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
                )
            )
    parts.append("</svg>\n")
    return "\n".join(parts)


def compute_frame_durations(
    frames: list[EvidenceFrame],
    *,
    final_hold_s: float = 2.0,
) -> list[float]:
    """Calculate VFR frame durations in seconds from sim-time offsets."""
    if not frames:
        return []
    hold = final_hold_s if final_hold_s > 0.0 else 2.0
    durations: list[float] = []
    for i in range(len(frames) - 1):
        delta = frames[i + 1].sim_time_s - frames[i].sim_time_s
        min_dur = MIN_FRAME_DUR_S
        if frames[i].keyframe or frames[i].hud.step_idx != frames[i + 1].hud.step_idx:
            min_dur = MIN_STEP_HOLD_S
        min_dur = max(min_dur, frames[i].hold_s)
        durations.append(max(min_dur, delta))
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


def _draw_frame_pillow(
    frame: EvidenceFrame,
    *,
    size: tuple[int, int],
    bounds: tuple[float, float, float, float],
    map_shapes: list[MapShape],
    override_callout_mode: str | None = None,
) -> Any:
    """Render one ``EvidenceFrame`` into a Pillow RGBA image completely headlessly."""
    from PIL import Image, ImageDraw

    w, h = size
    hdr_h = 34
    cap_h = 44
    vp_h = h - hdr_h - cap_h
    img = Image.new("RGBA", (w, h), (11, 13, 18, 255))
    draw = ImageDraw.Draw(img)

    has_fail = frame.callout is not None
    border = (239, 68, 68, 255) if has_fail else (30, 41, 59, 255)
    draw.rectangle([0, 0, w - 1, hdr_h], fill=(21, 24, 32, 255))
    draw.rectangle([0, hdr_h + vp_h, w - 1, h - 1], fill=(0, 0, 0, 255))
    draw.rectangle([0, 0, w - 1, h - 1], outline=border, width=3 if has_fail else 1)

    step_total = max(1, frame.hud.step_total)
    draw.text(
        (12, 10),
        f"t={frame.sim_time_s:.2f}s  Step {frame.hud.step_idx}/{step_total}: {frame.hud.step_title}",
        fill=(248, 250, 252, 255),
    )
    draw.text(
        (w - 60, 10),
        "FAIL" if has_fail else "OK",
        fill=(239, 68, 68, 255) if has_fail else (244, 224, 130, 255),
    )

    if frame.perception_boxes is not None:
        pb = frame.perception_boxes
        img_w = max(1.0, float(pb.get("width", 640)))
        img_h = max(1.0, float(pb.get("height", 480)))
        sx_scale = w / img_w
        sy_scale = vp_h / img_h
        for box in pb.get("gt", []):
            bx1 = float(box.get("x1", 0.0)) * sx_scale
            by1 = hdr_h + float(box.get("y1", 0.0)) * sy_scale
            bx2 = float(box.get("x2", 0.0)) * sx_scale
            by2 = hdr_h + float(box.get("y2", 0.0)) * sy_scale
            draw.rectangle([bx1, by1, bx2, by2], outline=(34, 197, 94, 255), width=2)
            draw.text(
                (bx1, max(hdr_h, by1 - 12)),
                f"GT:{box.get('cls', 'obj')}",
                fill=(134, 239, 172, 255),
            )
        for box in pb.get("pred", []):
            bx1 = float(box.get("x1", 0.0)) * sx_scale
            by1 = hdr_h + float(box.get("y1", 0.0)) * sy_scale
            bx2 = float(box.get("x2", 0.0)) * sx_scale
            by2 = hdr_h + float(box.get("y2", 0.0)) * sy_scale
            col = (239, 68, 68, 255) if has_fail else (56, 189, 248, 255)
            draw.rectangle([bx1, by1, bx2, by2], outline=col, width=2)
            draw.text(
                (bx1, min(hdr_h + vp_h - 14, by2 + 2)),
                f"{box.get('cls', 'obj')} {float(box.get('score', 1.0)):.2f}",
                fill=col,
            )
        draw.text(
            (12, hdr_h + vp_h + 14),
            (frame.caption or frame.hud.step_title)[:96],
            fill=(244, 224, 130, 255),
        )
        return img

    # Draw static map shapes
    for shape in map_shapes:
        if not shape.is_static:
            continue
        sx, sy = _world_to_svg(shape.x, shape.y, bounds, 0, hdr_h, w, vp_h)
        if shape.is_floor and shape.kind == "box":
            fw = _scale_len(shape.width, bounds, w, vp_h)
            fh = _scale_len(shape.depth, bounds, w, vp_h)
            draw.rectangle(
                [sx - fw * 0.5, sy - fh * 0.5, sx + fw * 0.5, sy + fh * 0.5],
                fill=(17, 24, 39, 255),
                outline=(51, 65, 85, 255),
            )
        elif shape.kind == "box":
            bw = _scale_len(shape.width, bounds, w, vp_h)
            bh = _scale_len(shape.depth, bounds, w, vp_h)
            draw.rectangle(
                [sx - bw * 0.5, sy - bh * 0.5, sx + bw * 0.5, sy + bh * 0.5],
                fill=(51, 65, 85, 255),
                outline=(100, 116, 139, 255),
            )
        else:
            rad = _scale_len(shape.radius, bounds, w, vp_h)
            draw.ellipse(
                [sx - rad, sy - rad, sx + rad, sy + rad],
                fill=(71, 85, 105, 255),
                outline=(148, 163, 184, 255),
            )

    # Target tolerance ring for expected view or failure
    if frame.callout and frame.callout.target_pose:
        tx = float(frame.callout.target_pose.get("x", 0.0))
        ty = float(frame.callout.target_pose.get("y", 0.0))
        tsx, tsy = _world_to_svg(tx, ty, bounds, 0, hdr_h, w, vp_h)
        tol_r = max(8.0, _scale_len(frame.callout.tol_m or 0.05, bounds, w, vp_h))
        draw.ellipse(
            [tsx - tol_r, tsy - tol_r, tsx + tol_r, tsy + tol_r],
            outline=(34, 197, 94, 255),
            width=2,
        )
        if override_callout_mode == "expected":
            draw.text((tsx + tol_r + 6, tsy - 6), "EXPECTED", fill=(34, 197, 94, 255))

    # Robots (hide actual pose briefly on "expected" beat for clear A/B visual pop)
    if override_callout_mode != "expected":
        for entity, pose in frame.poses.items():
            rx, ry = _world_to_svg(pose.x, pose.y, bounds, 0, hdr_h, w, vp_h)
            col = (
                (239, 68, 68, 255)
                if (frame.callout and frame.callout.entity == entity)
                else (56, 189, 248, 255)
            )
            draw.rectangle(
                [rx - 10, ry - 8, rx + 10, ry + 8], fill=col, outline=(248, 250, 252, 255)
            )
            draw.text((rx - 18, ry - 22), entity, fill=(203, 213, 225, 255))

    cap_text = frame.caption or frame.hud.step_title
    if override_callout_mode == "actual" and frame.callout:
        cap_text = f"ACTUAL: {frame.callout.actual} ({frame.callout.label})"
    elif override_callout_mode == "expected" and frame.callout:
        cap_text = f"EXPECTED: {frame.callout.expected}"
    elif override_callout_mode == "summary" and frame.callout:
        cap_text = f"SUMMARY: {frame.callout.expected} vs {frame.callout.actual}"
    draw.text((12, hdr_h + vp_h + 14), cap_text[:96], fill=(244, 224, 130, 255))
    return img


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
    outputs: list[str] = []
    notes: list[str] = list(missing)

    if want_png and _has_pillow():
        from PIL import Image

        selected = sample_evidence_frames(frames, max_tiles=max_tiles)
        cols = min(4, len(selected))
        rows = (len(selected) + 3) // 4
        tile_w, tile_h, gap = 480, 320, 12
        sheet = Image.new(
            "RGBA",
            (cols * tile_w + (cols + 1) * gap, rows * tile_h + (rows + 1) * gap),
            (11, 13, 18, 255),
        )
        for idx, frame in enumerate(selected):
            tile = _draw_frame_pillow(
                frame, size=(tile_w, tile_h), bounds=bounds, map_shapes=shapes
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
            for idx, frame in enumerate(frames):
                img = _draw_frame_pillow(frame, size=(960, 600), bounds=bounds, map_shapes=shapes)
                name = f"frame_{idx + 1:05d}.png"
                img.save(tmp_dir / name, format="PNG")
                frame_files.append(name)
                out_durs.append(durations[idx])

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
    status = {
        "status": overall,
        "outputs": outputs,
        "reason": "; ".join(notes) if notes else "ok",
    }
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
            from PIL import Image, ImageDraw

            slate = Image.new("RGBA", (960, 600), (0, 0, 0, 255))
            d = ImageDraw.Draw(slate)
            d.text((60, 280), slate_title[:80], fill=(248, 250, 252, 255))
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
    "MIN_FRAME_DUR_S",
    "MIN_STEP_HOLD_S",
    "SUMMARY_HOLD_S",
    "EvidenceFrame",
    "EvidenceRecorder",
    "FailureCallout",
    "HudSnapshot",
    "MapShape",
    "build_ffmpeg_concat_manifest",
    "compute_frame_durations",
    "load_sdf_map_geometry",
    "render_bundle_media",
    "render_evidence_sheet_svg",
    "sample_evidence_frames",
    "stitch_comparison_video",
]
