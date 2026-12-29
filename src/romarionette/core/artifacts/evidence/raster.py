"""Optional Pillow frame rasterizer, TrueType HUD, step ribbon, and perception inspector."""

from __future__ import annotations

import importlib.util
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence.models import (
    EvidenceFrame,
    MapShape,
    _robot_polygon_points,
    _scale_len,
    _status_badge_info,
    _world_to_screen,
)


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
