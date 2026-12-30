"""SVG perception inspector tile renderer."""

from __future__ import annotations

import html

from romarionette.core.artifacts.evidence.models import EvidenceFrame, _status_badge_info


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

    # Optional chaos occlusion masks (cutouts/bars) drawn directly on camera viewport
    for mask in pb.get("chaos_masks", []):
        mx1 = x + float(mask.get("x1", 0.0)) * sx
        my1 = vp_y + float(mask.get("y1", 0.0)) * sy
        mw = max(2.0, (float(mask.get("x2", 0.0)) - float(mask.get("x1", 0.0))) * sx)
        mh = max(2.0, (float(mask.get("y2", 0.0)) - float(mask.get("y1", 0.0))) * sy)
        mkind = html.escape(str(mask.get("kind", "OCCLUSION")).upper(), quote=True)
        parts.append(
            f'<rect x="{mx1:.1f}" y="{my1:.1f}" width="{mw:.1f}" height="{mh:.1f}" '
            f'fill="url(#chaos-hatch)" stroke="#f59e0b" stroke-width="1.5" stroke-dasharray="3,2"/>'
        )
        parts.append(
            f'<text x="{mx1 + mw * 0.5:.1f}" y="{my1 + mh * 0.5 + 3:.1f}" fill="#fde68a" '
            f'font-family="monospace" font-size="8" font-weight="bold" text-anchor="middle">{mkind}</text>'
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
        py += 14
    if pb.get("chaos_summary"):
        parts.append(
            f'<text x="{panel_x + 8}" y="{py}" fill="#fbbf24" font-family="monospace" font-size="8" font-weight="bold">{html.escape(str(pb["chaos_summary"])[:28], quote=True)}</text>'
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


__all__ = ["_render_perception_tile_svg"]
