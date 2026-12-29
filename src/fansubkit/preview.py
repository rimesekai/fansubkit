"""Instant single-frame or multi-timestamp ASS subtitle preview (``fansubkit preview``).

Encapsulates the PTS-safe ``-ss <t-2> -copyts -i <video> -ss <t>`` FFmpeg pattern
so subtitles stay frame-accurate without burning the whole video.
"""

from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

from fansubkit.ass import build_ass
from fansubkit.clip import _safe_rel_or_escaped, parse_timestamp
from fansubkit.fonts import default_fonts_dir


def _require_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise FileNotFoundError("`ffmpeg` not found on PATH. Install FFmpeg to render previews.")
    return exe


def render_preview_frames(
    video: Path,
    ass_path: Path,
    timestamps: list[float],
    out_path: Path,
    *,
    fonts_dir: Path,
    width: int | None = None,
    columns: int = 2,
) -> Path:
    """Render one or more exact-PTS subtitle preview frames; stitch into a grid if >1 timestamp."""
    if not timestamps:
        raise ValueError("At least one timestamp is required for preview.")
    ffmpeg_bin = _require_ffmpeg()
    video_abs = video.resolve()
    ass_abs = ass_path.resolve()
    fonts_abs = fonts_dir.resolve()
    out_abs = out_path.resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

    run_cwd = ass_abs.parent
    ass_arg = _safe_rel_or_escaped(ass_abs, run_cwd)
    fonts_arg = _safe_rel_or_escaped(fonts_abs, run_cwd)
    vf_parts = [f"ass={ass_arg}:fontsdir={fonts_arg}"]
    if width and width > 0:
        vf_parts.append(f"scale={width}:-2")
    vf = ",".join(vf_parts)

    if len(timestamps) == 1:
        t = max(0.0, float(timestamps[0]))
        pre = max(0.0, t - 2.0)
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{pre:.3f}",
            "-copyts",
            "-i",
            str(video_abs),
            "-ss",
            f"{t:.3f}",
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_abs),
        ]
        subprocess.run(cmd, cwd=run_cwd, check=True, timeout=120)
        return out_abs

    # Multi-timestamp: render each frame accurately then stitch with xstack
    with tempfile.TemporaryDirectory(prefix="fansubkit_preview_") as tmp_dir:
        tmp = Path(tmp_dir)
        frame_paths: list[Path] = []
        for idx, raw_t in enumerate(timestamps):
            t = max(0.0, float(raw_t))
            pre = max(0.0, t - 2.0)
            frame_out = tmp / f"f_{idx:03d}.png"
            cmd = [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-ss",
                f"{pre:.3f}",
                "-copyts",
                "-i",
                str(video_abs),
                "-ss",
                f"{t:.3f}",
                "-vf",
                vf,
                "-frames:v",
                "1",
                str(frame_out),
            ]
            subprocess.run(cmd, cwd=run_cwd, check=True, timeout=120)
            frame_paths.append(frame_out)

        n = len(frame_paths)
        cols = max(1, min(columns, n))
        rows = math.ceil(n / cols)
        # Pad incomplete grid slots by repeating the last frame with black overlay? Better: use ffmpeg tile filter
        stitch_cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
        for fp in frame_paths:
            stitch_cmd += ["-i", str(fp)]
        concat_in = "".join(f"[{i}:v]" for i in range(n))
        fc = f"{concat_in}concat=n={n}:v=1:a=0,tile={cols}x{rows}:margin=8:padding=8:color=0x11141B[grid]"
        stitch_cmd += [
            "-filter_complex",
            fc,
            "-map",
            "[grid]",
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_abs),
        ]
        subprocess.run(stitch_cmd, check=True, timeout=120)
    return out_abs


def _parse_at_list(raw: str) -> list[float]:
    items = [tok.strip() for tok in raw.split(",") if tok.strip()]
    if not items:
        raise ValueError("`--at` must contain at least one timestamp (e.g. `01:25` or `12.5,45.0`).")
    return [parse_timestamp(tok) for tok in items]


def _handle_preview(args: argparse.Namespace) -> int:
    timestamps = _parse_at_list(args.at)
    fonts_dir = Path(args.fonts_dir)

    if args.ass:
        ass_path = Path(args.ass)
        render_preview_frames(
            Path(args.video),
            ass_path,
            timestamps,
            Path(args.out),
            fonts_dir=fonts_dir,
            width=args.width,
            columns=args.columns,
        )
    else:
        if not args.srt:
            raise SystemExit("Provide either `--ass <file.ass>` or `--srt <file.srt>` to compile on the fly.")
        with tempfile.TemporaryDirectory(prefix="fansubkit_preview_ass_") as tmp_dir:
            tmp_ass = Path(tmp_dir) / "preview.ass"
            build_ass(
                srt_path=Path(args.srt),
                out_path=tmp_ass,
                ja_srt_path=Path(args.ja_srt) if args.ja_srt else None,
                events_path=Path(args.events) if args.events else None,
                notes_path=Path(args.notes) if args.notes else None,
                preset=args.preset,
                fonts_dir=fonts_dir,
            )
            render_preview_frames(
                Path(args.video),
                tmp_ass,
                timestamps,
                Path(args.out),
                fonts_dir=fonts_dir,
                width=args.width,
                columns=args.columns,
            )

    print(f"[preview] Saved {len(timestamps)} frame(s) -> {Path(args.out).resolve()}")
    return 0


def register_preview_subcommand(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "preview",
        help="Render instant exact-PTS subtitle preview frames (single image or contact grid) without full burn.",
    )
    p.add_argument("--video", required=True, help="Source video file")
    p.add_argument("--ass", default=None, help="Existing ASS subtitle file (or pass --srt to compile on the fly)")
    p.add_argument("--srt", default=None, help="Optional SRT file to compile via `fansubkit ass` before preview")
    p.add_argument("--ja-srt", default=None, help="Optional secondary Japanese SRT when compiling from --srt")
    p.add_argument("--events", default=None, help="Optional events.json when compiling from --srt")
    p.add_argument("--notes", default=None, help="Optional notes.json when compiling from --srt")
    p.add_argument("--preset", default="horizontal", help="Built-in preset or JSON path when compiling from --srt")
    p.add_argument(
        "--at",
        required=True,
        help="Comma-separated timestamps to inspect (seconds or MM:SS / HH:MM:SS, e.g. `01:25,02:49`)",
    )
    p.add_argument("--out", required=True, help="Output preview image path (.jpg / .png)")
    p.add_argument(
        "--fonts-dir",
        default=str(default_fonts_dir()),
        help="Fonts directory for libass (default: $FANSUBKIT_FONTS_DIR or ./fonts)",
    )
    p.add_argument("--width", type=int, default=None, help="Optional per-frame scale width in pixels (e.g. 960)")
    p.add_argument("--columns", type=int, default=2, help="Grid columns when previewing multiple timestamps (default: 2)")
    p.set_defaults(func=_handle_preview)
