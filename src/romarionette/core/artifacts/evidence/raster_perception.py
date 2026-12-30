"""Pillow TrueType font loading and perception inspector panel rasterizer."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence.models import EvidenceFrame, _status_badge_info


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

    # Chaos occlusion masks (cutouts/bars) drawn directly on Pillow camera viewport
    for mask in pb.get("chaos_masks", []):
        mx1, my1 = float(mask.get("x1", 0.0)) * sx, hdr_h + float(mask.get("y1", 0.0)) * sy
        mx2, my2 = float(mask.get("x2", 0.0)) * sx, hdr_h + float(mask.get("y2", 0.0)) * sy
        draw.rectangle(
            [mx1, my1, mx2, my2], fill=(69, 26, 3, 185), outline=(245, 158, 11, 255), width=2
        )
        step_px = 10
        x_cur = mx1
        while x_cur < mx2:
            draw.line(
                [(x_cur, my1), (min(mx2, x_cur + (my2 - my1)), min(my2, my1 + (mx2 - x_cur)))],
                fill=(245, 158, 11, 140),
                width=1,
            )
            x_cur += step_px
        draw.text(
            ((mx1 + mx2) * 0.5, (my1 + my2) * 0.5),
            str(mask.get("kind", "OCCLUSION")).upper(),
            fill=(253, 230, 138, 255),
            font=f_sm,
            anchor="mm",
        )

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
    if pb.get("chaos_summary"):
        draw.text(
            (px + 12, py),
            str(pb["chaos_summary"])[:28],
            fill=(251, 191, 36, 255),
            font=f_sm,
        )
    if frame.hud.active_chaos:
        chaos_raw = f"[CHAOS: {', '.join(frame.hud.active_chaos)}]"[:40]
        c_bbox = draw.textbbox((0, 0), chaos_raw, font=f_sm)
        cw = min(cam_w - 16, max(110, (c_bbox[2] - c_bbox[0]) + 18))
        draw.rounded_rectangle(
            [10, hdr_h + 8, 10 + cw, hdr_h + 30],
            radius=4,
            fill=(69, 26, 3, 235),
            outline=(245, 158, 11, 255),
            width=1,
        )
        draw.text((18, hdr_h + 19), chaos_raw, fill=(251, 191, 36, 255), font=f_sm, anchor="lm")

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


__all__ = ["_draw_perception_pillow", "_load_font"]
