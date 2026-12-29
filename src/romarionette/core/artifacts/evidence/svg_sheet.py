"""Zero-dependency 2D tactical and perception SVG evidence sheet renderer."""

from __future__ import annotations

import html
import math

from romarionette.core.artifacts.evidence.models import (
    EvidenceFrame,
    MapShape,
    _compute_world_bounds,
    _robot_polygon_points,
    _scale_len,
    _status_badge_info,
    _world_to_screen,
    build_frame_trails,
    sample_evidence_frames,
)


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

    if frame.hud.active_chaos:
        chaos_raw = f"[CHAOS: {', '.join(frame.hud.active_chaos)}]"
        if len(chaos_raw) > 40:
            chaos_raw = chaos_raw[:37] + "...]"
        pill_w = min(cam_w - 16, max(108, len(chaos_raw) * 6 + 14))
        parts.append(
            f'<rect x="{x + 8}" y="{vp_y + 6}" width="{pill_w}" height="18" '
            f'fill="#451a03" fill-opacity="0.92" stroke="#f59e0b" stroke-width="1.2" rx="3"/>'
        )
        parts.append(
            f'<text x="{x + 15}" y="{vp_y + 18}" fill="#fbbf24" font-family="monospace" '
            f'font-size="9" font-weight="bold">{html.escape(chaos_raw, quote=True)}</text>'
        )

    cap_y = vp_y + vp_h
    parts.append(f'<rect x="{x}" y="{cap_y}" width="{tile_w}" height="{cap_h}" fill="#020617"/>')
    parts.append(
        f'<text x="{x + 10}" y="{cap_y + 18}" fill="#f4e082" font-family="sans-serif" font-size="11">{caption}</text>'
    )
    parts.append("</g>")
    return "\n".join(parts)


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

    # Dynamic chaos-injected shapes (dashed amber highlight)
    for shape in frame.dynamic_shapes:
        sx_s, sy_s = _world_to_screen(shape.x, shape.y, bounds, x, vp_y, tile_w, vp_h)
        if shape.kind == "box":
            bw = _scale_len(shape.width, bounds, tile_w, vp_h)
            bh = _scale_len(shape.depth, bounds, tile_w, vp_h)
            deg = -math.degrees(shape.yaw)
            parts.append(
                f'<rect x="{sx_s - bw * 0.5:.1f}" y="{sy_s - bh * 0.5:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                f'fill="rgba(245,158,11,0.22)" stroke="#f59e0b" stroke-width="2" stroke-dasharray="5,3" '
                f'transform="rotate({deg:.1f} {sx_s:.1f} {sy_s:.1f})"/>'
            )
        else:
            rad = _scale_len(shape.radius, bounds, tile_w, vp_h)
            parts.append(
                f'<circle cx="{sx_s:.1f}" cy="{sy_s:.1f}" r="{rad:.1f}" '
                f'fill="rgba(245,158,11,0.22)" stroke="#f59e0b" stroke-width="2" stroke-dasharray="5,3"/>'
            )
        parts.append(
            f'<text x="{sx_s:.1f}" y="{sy_s - 4:.1f}" fill="#fde68a" font-family="monospace" '
            f'font-size="8" text-anchor="middle">{html.escape(shape.name, quote=True)}</text>'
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
    if frame.hud.active_chaos:
        chaos_raw = f"[CHAOS: {', '.join(frame.hud.active_chaos)}]"
        if len(chaos_raw) > 54:
            chaos_raw = chaos_raw[:51] + "...]"
        pill_w = min(tile_w - 16, max(120, len(chaos_raw) * 6 + 14))
        pill_x = x + tile_w - 8 - pill_w
        parts.append(
            f'<rect x="{pill_x}" y="{vp_y + 28}" width="{pill_w}" height="18" '
            f'fill="#451a03" fill-opacity="0.92" stroke="#f59e0b" stroke-width="1.2" rx="3"/>'
        )
        parts.append(
            f'<text x="{pill_x + 7}" y="{vp_y + 40}" fill="#fbbf24" font-family="monospace" '
            f'font-size="9" font-weight="bold">{html.escape(chaos_raw, quote=True)}</text>'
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
