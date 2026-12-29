"""FFmpeg VFR MP4 compositor, offline bundle renderer, and A/B video stitcher."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence.models import (
    EXPECTED_HOLD_S,
    FAILURE_HOLD_S,
    MAX_MOTION_DUR_S,
    MIN_FRAME_DUR_S,
    MIN_STEP_HOLD_S,
    SUMMARY_HOLD_S,
    EvidenceFrame,
    MapShape,
    _compute_world_bounds,
    build_frame_trails,
    sample_evidence_frames,
)
from romarionette.core.artifacts.evidence.raster import (
    _draw_frame_pillow,
    _draw_step_ribbon_overlay,
    _draw_transition_slate_pillow,
    _has_pillow,
)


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
