"""Source-caption visual style sampler (``fansubkit sample``).

Samples fill color, stroke/outline color, approximate glyph height, stroke width,
and a safe non-overlapping Y-offset directly above or below baked-in captions so
translated subtitles visually match the original video's telops/hardsubs.

All heavy imaging libraries (Pillow / NumPy) are imported lazily inside handlers.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from fansubkit.clip import parse_timestamp


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = (max(0, min(255, int(v))) for v in rgb)
    return f"{r:02X}{g:02X}{b:02X}"


def _luminance(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _color_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _saturation(rgb: tuple[int, int, int]) -> float:
    mx = max(rgb)
    mn = min(rgb)
    if mx == 0:
        return 0.0
    return (mx - mn) / float(mx)


def _parse_roi(raw: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise ValueError("`--roi` must have 4 integers: x,y,w,h (e.g. `420,860,1080,140`).")
    x, y, w, h = (int(p) for p in parts)
    if w <= 8 or h <= 8:
        raise ValueError("ROI width and height must be greater than 8 pixels.")
    return x, y, w, h


def _extract_frame_png(video: Path, timestamp: float, out_png: Path) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError("`ffmpeg` not found on PATH. Install FFmpeg to sample frames.")
    t = max(0.0, float(timestamp))
    pre = max(0.0, t - 2.0)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{pre:.3f}",
        "-copyts",
        "-i",
        str(video.resolve()),
        "-ss",
        f"{t:.3f}",
        "-frames:v",
        "1",
        str(out_png.resolve()),
    ]
    subprocess.run(cmd, check=True, timeout=60)
    return out_png


def _quantize_color(rgb: tuple[int, int, int], step: int = 16) -> tuple[int, int, int]:
    return (
        min(255, ((rgb[0] + step // 2) // step) * step),
        min(255, ((rgb[1] + step // 2) // step) * step),
        min(255, ((rgb[2] + step // 2) // step) * step),
    )


def _dominant_color(pixels: list[tuple[int, int, int]], default: tuple[int, int, int]) -> tuple[int, int, int]:
    if not pixels:
        return default
    buckets: dict[tuple[int, int, int], list[tuple[int, int, int]]] = {}
    for px in pixels:
        key = _quantize_color(px, step=16)
        buckets.setdefault(key, []).append(px)
    best_group = max(buckets.values(), key=len)
    n = len(best_group)
    return (
        round(sum(p[0] for p in best_group) / n),
        round(sum(p[1] for p in best_group) / n),
        round(sum(p[2] for p in best_group) / n),
    )


def _auto_detect_caption_roi(arr: Any, region: str = "bottom") -> tuple[int, int, int, int]:
    """Detect the tightest high-contrast horizontal caption band in the lower or upper frame."""
    import numpy as np

    h, w, _ = arr.shape
    if region == "top":
        y0_band, y1_band = 0, max(16, int(h * 0.25))
    else:
        y0_band, y1_band = int(h * 0.65), h

    band = arr[y0_band:y1_band, int(w * 0.05) : int(w * 0.95)]
    luma = 0.2126 * band[:, :, 0] + 0.7152 * band[:, :, 1] + 0.0722 * band[:, :, 2]
    # Horizontal gradient picks up sharp glyph strokes & outlines cleanly
    grad = np.abs(np.diff(luma, axis=1))
    strong = grad > 38.0
    row_density = strong.mean(axis=1)
    thresh = max(0.035, float(row_density.max()) * 0.28) if row_density.size else 0.05
    active_rows = np.where(row_density >= thresh)[0]
    if active_rows.size == 0:
        # Fallback to centered lower/upper strip
        x = int(w * 0.15)
        rw = int(w * 0.70)
        rh = int(h * 0.14)
        ry = int(h * 0.76) if region != "top" else int(h * 0.05)
        return x, ry, rw, rh

    # Pick the tallest/strongest contiguous band of active rows
    runs: list[tuple[int, int]] = []
    start = int(active_rows[0])
    prev = start
    for r in active_rows[1:]:
        ri = int(r)
        if ri <= prev + 6:
            prev = ri
        else:
            runs.append((start, prev))
            start = prev = ri
    runs.append((start, prev))
    best_r0, best_r1 = max(runs, key=lambda ab: float(row_density[ab[0] : ab[1] + 1].sum()) * (ab[1] - ab[0] + 1))

    sub_strong = strong[best_r0 : best_r1 + 1, :]
    col_density = sub_strong.mean(axis=0)
    active_cols = np.where(col_density > 0.04)[0]
    if active_cols.size == 0:
        x_pad_left = int(w * 0.15)
        rw = int(w * 0.70)
    else:
        x_offset = int(w * 0.05)
        cx0 = max(0, int(active_cols[0]) + x_offset - 20)
        cx1 = min(w, int(active_cols[-1]) + x_offset + 20)
        x_pad_left = cx0
        rw = max(24, cx1 - cx0)

    ry0 = max(0, y0_band + best_r0 - 12)
    ry1 = min(h, y0_band + best_r1 + 12)
    return x_pad_left, ry0, rw, max(24, ry1 - ry0)


def sample_image_caption_style(
    image_path: Path,
    *,
    roi: tuple[int, int, int, int] | None = None,
    region: str = "bottom",
    placement: str = "above",
    scale_ratio: float = 0.88,
) -> dict[str, Any]:
    """Sample fill/outline colors, glyph height, stroke width, and safe position from an image frame."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            'Visual sampling requires `numpy` and `pillow`. Install with: pip install "fansubkit[qa]"'
        ) from exc

    img = Image.open(image_path).convert("RGB")
    arr = np.asarray(img, dtype=np.float32)
    frame_h, frame_w, _ = arr.shape

    if roi is None:
        rx, ry, rw, rh = _auto_detect_caption_roi(arr, region=region)
        auto_detected = True
    else:
        rx, ry, rw, rh = roi
        rx = max(0, min(frame_w - 1, rx))
        ry = max(0, min(frame_h - 1, ry))
        rw = max(8, min(frame_w - rx, rw))
        rh = max(8, min(frame_h - ry, rh))
        auto_detected = False

    patch = arr[ry : ry + rh, rx : rx + rw]
    luma = 0.2126 * patch[:, :, 0] + 0.7152 * patch[:, :, 1] + 0.0722 * patch[:, :, 2]

    # Estimate background luminance from the ROI perimeter ring
    border_pixels = np.concatenate(
        [patch[0, :], patch[-1, :], patch[:, 0], patch[:, -1]], axis=0
    )
    bg_rgb_arr = np.median(border_pixels, axis=0)
    bg_rgb = (int(bg_rgb_arr[0]), int(bg_rgb_arr[1]), int(bg_rgb_arr[2]))
    bg_luma = _luminance(bg_rgb)

    # Interior fill pixels are the high-luminance text core (or dark core if background is bright)
    bg_dist = np.linalg.norm(patch - bg_rgb_arr[None, None, :], axis=2)
    p92 = float(np.percentile(luma, 92))
    p08 = float(np.percentile(luma, 8))

    if p92 >= 180 and (p92 - bg_luma >= 35 or p92 - p08 >= 110):
        fill_mask = (luma >= max(175.0, p92 - 42.0)) & (bg_dist >= 22.0)
    elif bg_luma >= 165 and bg_luma - p08 >= 60:
        fill_mask = (luma <= min(95.0, p08 + 42.0)) & (bg_dist >= 25.0)
    else:
        fill_mask = (luma >= max(160.0, float(np.percentile(luma, 88)))) & (bg_dist >= 25.0)

    if int(fill_mask.sum()) < 16:
        fill_mask = bg_dist >= max(25.0, float(np.percentile(bg_dist, 80)))

    fill_coords = np.argwhere(fill_mask)
    fill_samples = [
        (int(patch[y, x, 0]), int(patch[y, x, 1]), int(patch[y, x, 2]))
        for y, x in fill_coords[:: max(1, len(fill_coords) // 4000)]
    ]
    fill_rgb = _dominant_color(fill_samples, default=(255, 255, 255))

    # Build a morphological dilation ring around fill_mask to detect the caption's stroke/outline color
    ph, pw = fill_mask.shape
    ring = np.zeros_like(fill_mask)
    # 1..5 px dilation approximation via shifted OR slices (no scipy dependency needed)
    for step in (1, 2, 3, 4, 5):
        if step >= ph or step >= pw:
            continue
        ring[step:, :] |= fill_mask[:-step, :]
        ring[:-step, :] |= fill_mask[step:, :]
        ring[:, step:] |= fill_mask[:, :-step]
        ring[:, :-step] |= fill_mask[:, step:]
    outline_ring = ring & (~fill_mask)

    # Filter out pixels identical to background so we capture actual stroke ink
    stroke_mask = outline_ring & (bg_dist >= 28.0)
    # If ring is mostly dark or saturated against bright text, prefer it explicitly
    ring_coords = np.argwhere(stroke_mask if int(stroke_mask.sum()) >= 20 else outline_ring)
    stroke_samples = [
        (int(patch[y, x, 0]), int(patch[y, x, 1]), int(patch[y, x, 2]))
        for y, x in ring_coords[:: max(1, len(ring_coords) // 4000)]
    ]
    outline_rgb = _dominant_color(stroke_samples, default=(0, 0, 0))

    # If the detected outline is essentially identical to fill, fall back to a high-contrast dark stroke
    if _color_dist(fill_rgb, outline_rgb) < 42.0:
        outline_rgb = (18, 20, 26) if _luminance(fill_rgb) > 128 else (255, 255, 255)

    # Measure vertical bounding box of fill pixels inside ROI -> approximate glyph height
    row_hits = fill_mask.sum(axis=1)
    hit_rows = np.where(row_hits >= max(2, int(pw * 0.01)))[0]
    if hit_rows.size >= 2:
        glyph_px_h = int(hit_rows[-1] - hit_rows[0] + 1)
        cap_top = ry + int(hit_rows[0])
        cap_bot = ry + int(hit_rows[-1])
    else:
        glyph_px_h = max(24, int(rh * 0.65))
        cap_top = ry + int(rh * 0.15)
        cap_bot = ry + int(rh * 0.85)

    # Rough stroke thickness estimate from outline ring area vs fill perimeter pixels
    fill_edge = fill_mask & (
        ~np.roll(fill_mask, 1, axis=0)
        | ~np.roll(fill_mask, -1, axis=0)
        | ~np.roll(fill_mask, 1, axis=1)
        | ~np.roll(fill_mask, -1, axis=1)
    )
    edge_count = max(1, int(fill_edge.sum()))
    stroke_density = int(stroke_mask.sum()) / float(edge_count)
    est_outline = round(max(2.0, min(6.5, 1.8 + stroke_density * 0.85)), 1)

    # Suggest matched ASS fontsize (ASS fontsize is ~1.12x capital glyph height on Resource Han Rounded)
    matched_fs = max(28, min(140, round(glyph_px_h * 1.12 * scale_ratio)))
    gap = max(14, round(glyph_px_h * 0.25))
    center_x = frame_w // 2
    if placement == "below":
        align = 8
        pos_y = min(frame_h - 24, cap_bot + gap)
    elif placement == "overlay":
        align = 5
        pos_y = (cap_top + cap_bot) // 2
    else:  # above (default safe non-overlapping placement)
        align = 2
        pos_y = max(24, cap_top - gap)

    # Heuristic font role suggestion based on stroke/color vibe
    sat = _saturation(outline_rgb)
    if sat >= 0.45 and _luminance(fill_rgb) >= 210:
        suggested_role = "round"
        reason = "bright fill with colorful stroke (typical variety/VTuber rounded telop)"
    elif _luminance(fill_rgb) >= 210 and _luminance(outline_rgb) <= 55:
        suggested_role = "round"
        reason = "classic high-contrast white fill with dark outline"
    else:
        suggested_role = "round_bold"
        reason = "balanced bold caption contrast"

    snippet = {
        "role": suggested_role,
        "fontsize": matched_fs,
        "align": align,
        "pos": [center_x, pos_y],
        "color": _rgb_to_hex(fill_rgb),
        "outline_color": _rgb_to_hex(outline_rgb),
        "outline": est_outline,
        "outer_outline": {"color": "000000", "width": round(est_outline + 1.8, 1)},
        "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 6, "blur": 5, "x": 0, "y": 2},
    }

    return {
        "frame_size": [frame_w, frame_h],
        "roi": [rx, ry, rw, rh],
        "auto_detected_roi": auto_detected,
        "caption_bounds_y": [cap_top, cap_bot],
        "sampled": {
            "fill_hex": f"#{_rgb_to_hex(fill_rgb)}",
            "outline_hex": f"#{_rgb_to_hex(outline_rgb)}",
            "background_hex": f"#{_rgb_to_hex(bg_rgb)}",
            "glyph_height_px": glyph_px_h,
            "estimated_outline_px": est_outline,
            "role_hint": suggested_role,
            "role_reason": reason,
        },
        "events_override_snippet": snippet,
    }


def sample_video_caption_style(
    video: Path,
    timestamp: float,
    *,
    roi: tuple[int, int, int, int] | None = None,
    region: str = "bottom",
    placement: str = "above",
    scale_ratio: float = 0.88,
) -> dict[str, Any]:
    """Extract a frame from ``video`` at ``timestamp`` and sample caption styling."""
    with tempfile.TemporaryDirectory(prefix="fansubkit_sample_") as tmp_dir:
        frame_png = Path(tmp_dir) / "frame.png"
        _extract_frame_png(video, timestamp, frame_png)
        result = sample_image_caption_style(
            frame_png,
            roi=roi,
            region=region,
            placement=placement,
            scale_ratio=scale_ratio,
        )
        result["timestamp"] = round(float(timestamp), 3)
        return result


def _handle_sample(args: argparse.Namespace) -> int:
    roi = _parse_roi(args.roi) if args.roi else None
    if args.image:
        result = sample_image_caption_style(
            Path(args.image),
            roi=roi,
            region=args.region,
            placement=args.placement,
            scale_ratio=args.scale_ratio,
        )
    elif args.video:
        ts = parse_timestamp(args.at)
        result = sample_video_caption_style(
            Path(args.video),
            ts,
            roi=roi,
            region=args.region,
            placement=args.placement,
            scale_ratio=args.scale_ratio,
        )
    else:
        raise SystemExit("Provide either `--video <file>` or `--image <file>`.")

    rendered = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        print(f"[sample] Saved style match report -> {out_path.resolve()}")
    print(rendered)
    return 0


def register_sample_subcommand(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "sample",
        help="Sample fill/outline colors, height, and safe Y-position from a baked-in source caption.",
        description=(
            "Inspect a video frame (or image) containing hardsubbed Japanese captions and emit a "
            "ready-to-paste `events.json` override snippet for visually matched translations."
        ),
    )
    p.add_argument("--video", default=None, help="Source video file")
    p.add_argument("--image", default=None, help="Still image file (alternative to --video)")
    p.add_argument("--at", default="0", help="Timestamp in seconds or MM:SS / HH:MM:SS (with --video)")
    p.add_argument(
        "--roi",
        default=None,
        help="Optional caption bounding box `x,y,w,h` (auto-detected if omitted)",
    )
    p.add_argument(
        "--region",
        choices=("bottom", "top"),
        default="bottom",
        help="Search region when auto-detecting caption ROI (default: bottom)",
    )
    p.add_argument(
        "--placement",
        choices=("above", "below", "overlay"),
        default="above",
        help="Where to place the matched Chinese subtitle relative to the source caption (default: above)",
    )
    p.add_argument(
        "--scale-ratio",
        type=float,
        default=0.88,
        help="Chinese fontsize ratio relative to sampled source caption height (default: 0.88)",
    )
    p.add_argument("--out", default=None, help="Optional JSON output path")
    p.set_defaults(func=_handle_sample)
