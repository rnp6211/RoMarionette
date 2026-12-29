"""Pure-Python 2D object detection and multi-object tracking evaluation."""

from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class BoundingBox:
    """Axis-aligned 2D bounding box with class label, confidence score, and optional track ID."""

    x1: float
    y1: float
    x2: float
    y2: float
    cls: str
    score: float = 1.0
    track_id: int | None = None


@dataclass(frozen=True, slots=True)
class ClassMetrics:
    """Per-class detection precision, recall, counts, and tracker ID switch metrics."""

    tp: int
    fp: int
    fn: int
    precision: float
    recall: float
    id_switches: int


def compute_iou(a: BoundingBox, b: BoundingBox) -> float:
    """Compute intersection-over-union (IoU) between two bounding boxes in [0.0, 1.0]."""
    inter_w = max(0.0, min(a.x2, b.x2) - max(a.x1, b.x1))
    inter_h = max(0.0, min(a.y2, b.y2) - max(a.y1, b.y1))
    inter = inter_w * inter_h
    if inter <= 0.0:
        return 0.0

    area_a = max(0.0, a.x2 - a.x1) * max(0.0, a.y2 - a.y1)
    area_b = max(0.0, b.x2 - b.x1) * max(0.0, b.y2 - b.y1)
    union = area_a + area_b - inter
    if union <= 0.0:
        return 0.0

    return max(0.0, min(1.0, inter / union))


def _group_by_class(boxes: list[BoundingBox]) -> dict[str, list[BoundingBox]]:
    """Group bounding boxes by their class label."""
    grouped: dict[str, list[BoundingBox]] = defaultdict(list)
    for box in boxes:
        grouped[box.cls].append(box)
    return grouped


def _match_frame_class(
    gts: list[BoundingBox],
    preds: list[BoundingBox],
    *,
    iou_threshold: float,
    last_pred_tracks: dict[int, int],
) -> tuple[int, int, int, int]:
    """Greedily match predictions (highest score first) to ground truth for one class/frame."""
    sorted_preds = sorted(preds, key=lambda box: box.score, reverse=True)
    matched_gt: set[int] = set()
    tp = 0
    fp = 0
    id_switches = 0

    for pred in sorted_preds:
        best_idx: int | None = None
        best_iou = 0.0
        for idx, gt in enumerate(gts):
            if idx in matched_gt:
                continue
            iou = compute_iou(pred, gt)
            if iou >= iou_threshold and iou > best_iou:
                best_iou = iou
                best_idx = idx

        if best_idx is None:
            fp += 1
            continue

        matched_gt.add(best_idx)
        tp += 1

        gt_box = gts[best_idx]
        if gt_box.track_id is not None and pred.track_id is not None:
            prev_track_id = last_pred_tracks.get(gt_box.track_id)
            if prev_track_id is not None and prev_track_id != pred.track_id:
                id_switches += 1
            last_pred_tracks[gt_box.track_id] = pred.track_id

    fn = len(gts) - len(matched_gt)
    return tp, fp, fn, id_switches


def evaluate_detections(
    frames: list[tuple[list[BoundingBox], list[BoundingBox]]],
    *,
    iou_threshold: float = 0.5,
) -> dict[str, ClassMetrics]:
    """Evaluate per-class detection and tracking metrics across a sequence of frames.

    Each element of ``frames`` is a ``(ground_truth_boxes, predicted_boxes)`` tuple.
    Predictions are greedily matched per class in descending ``score`` order against
    unmatched ground-truth boxes with IoU >= ``iou_threshold``.
    """
    if not 0.0 <= iou_threshold <= 1.0:
        raise ValueError(f"iou_threshold must be in [0.0, 1.0], got {iou_threshold!r}.")

    totals: dict[str, list[int]] = {}
    last_tracks_by_cls: dict[str, dict[int, int]] = defaultdict(dict)

    for gt_boxes, pred_boxes in frames:
        gt_by_cls = _group_by_class(gt_boxes)
        pred_by_cls = _group_by_class(pred_boxes)

        for cls_name in set(gt_by_cls) | set(pred_by_cls):
            tp, fp, fn, id_switches = _match_frame_class(
                gt_by_cls.get(cls_name, []),
                pred_by_cls.get(cls_name, []),
                iou_threshold=iou_threshold,
                last_pred_tracks=last_tracks_by_cls[cls_name],
            )
            if cls_name not in totals:
                totals[cls_name] = [0, 0, 0, 0]
            acc = totals[cls_name]
            acc[0] += tp
            acc[1] += fp
            acc[2] += fn
            acc[3] += id_switches

    results: dict[str, ClassMetrics] = {}
    for cls_name in sorted(totals):
        tp, fp, fn, id_switches = totals[cls_name]
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        results[cls_name] = ClassMetrics(
            tp=tp,
            fp=fp,
            fn=fn,
            precision=precision,
            recall=recall,
            id_switches=id_switches,
        )
    return results


@dataclass(frozen=True, slots=True)
class CameraIntrinsics:
    """Pinhole camera intrinsic parameters for 3D-to-2D ground-truth projection."""

    fx: float
    fy: float
    cx: float
    cy: float
    width: int
    height: int


def project_3d_box_to_2d(
    center_cam: tuple[float, float, float],
    size_xyz: tuple[float, float, float],
    intrinsics: CameraIntrinsics,
    *,
    cls: str = "object",
) -> BoundingBox | None:
    """Project an axis-aligned 3D box in camera coordinates into a clipped 2D ``BoundingBox``."""
    x, y, z = center_cam
    sx, sy, _sz = size_xyz
    if z <= 0.0:
        return None
    u_min = (intrinsics.fx * (x - sx * 0.5) / z) + intrinsics.cx
    u_max = (intrinsics.fx * (x + sx * 0.5) / z) + intrinsics.cx
    v_min = (intrinsics.fy * (y - sy * 0.5) / z) + intrinsics.cy
    v_max = (intrinsics.fy * (y + sy * 0.5) / z) + intrinsics.cy
    x1 = max(0.0, min(float(intrinsics.width), u_min))
    x2 = max(0.0, min(float(intrinsics.width), u_max))
    y1 = max(0.0, min(float(intrinsics.height), v_min))
    y2 = max(0.0, min(float(intrinsics.height), v_max))
    if x2 <= x1 or y2 <= y1:
        return None
    return BoundingBox(x1=x1, y1=y1, x2=x2, y2=y2, cls=cls)


def render_annotated_snapshot_svg(
    width: int,
    height: int,
    gt_boxes: list[BoundingBox],
    pred_boxes: list[BoundingBox],
    *,
    sim_time: float,
    title: str = "",
) -> str:
    """Render a lightweight pure-Python SVG snapshot comparing GT (green) vs pred (red) boxes."""
    parts = [
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">'
        ),
        f'<rect width="{width}" height="{height}" fill="#111827"/>',
        (
            f'<text x="8" y="18" fill="#f9fafb" font-size="12" font-family="monospace">'
            f"sim_time={sim_time:.3f}s {title}</text>"
        ),
    ]
    for box in gt_boxes:
        w = max(0.0, box.x2 - box.x1)
        h = max(0.0, box.y2 - box.y1)
        parts.append(
            f'<rect x="{box.x1:.1f}" y="{box.y1:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'fill="none" stroke="#22c55e" stroke-width="2"/>'
        )
    for box in pred_boxes:
        w = max(0.0, box.x2 - box.x1)
        h = max(0.0, box.y2 - box.y1)
        parts.append(
            f'<rect x="{box.x1:.1f}" y="{box.y1:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'fill="none" stroke="#ef4444" stroke-width="2"/>'
        )
    parts.append("</svg>")
    return "\n".join(parts)
