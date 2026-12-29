"""Frame-accurate clipping, cross-platform ASS burning + 2x2 QA sheets, and clip session initialization.

Subcommands under ``fansubkit clip``:
- ``cut``: Frame-accurate multi-segment cutting & concatenation from a generic ``plan.json`` or ``--parts``.
- ``burn``: Cross-platform safe FFmpeg ``ass=...:fontsdir=...`` burning + 4-input leading ``-ss`` ``xstack`` 2x2 QA sheet.
- ``init``: Initialize a clip workspace / rajio-compatible ``description.md`` + mapped diarization & word-level timestamps.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    import tomllib
except ImportError:  # Python 3.10 fallback
    import tomli as tomllib  # type: ignore[no-redef]

from fansubkit.ass import build_ass, load_preset, resolve_fonts_dir


def _require_bin(name: str) -> str:
    exe = shutil.which(name)
    if not exe:
        raise RuntimeError(f"Required executable not found on PATH: {name}")
    return exe


def probe_duration(path: Path) -> float:
    """Return media duration in seconds via ffprobe."""
    exe = _require_bin("ffprobe")
    res = subprocess.run(
        [
            exe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=True,
    )
    return float(res.stdout.strip())


def probe_dimensions(path: Path) -> tuple[int, int]:
    """Return (width, height) of the first video stream via ffprobe."""
    exe = _require_bin("ffprobe")
    res = subprocess.run(
        [
            exe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "csv=s=x:p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=True,
    )
    line = res.stdout.strip().splitlines()[0]
    w, h = line.split("x")
    return int(w), int(h)


def parse_timestamp(val: float | int | str) -> float:
    """Parse seconds (float/int/str) or MM:SS(.ms) / HH:MM:SS(.ms) into float seconds."""
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip()
    if ":" not in text:
        return float(text)
    parts = text.split(":")
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    raise ValueError(f"Invalid timestamp format: {val!r}")


def parse_parts_spec(spec: str) -> list[list[float]]:
    """Parse a comma-separated parts string like ``12.5-45.0,1:02:10-1:03:05``."""
    out: list[list[float]] = []
    for raw_seg in spec.split(","):
        seg = raw_seg.strip()
        if not seg:
            continue
        if "-" not in seg:
            raise ValueError(f"Invalid part range (expected start-end): {seg!r}")
        s_str, e_str = seg.split("-", 1)
        s, e = parse_timestamp(s_str), parse_timestamp(e_str)
        if e <= s:
            raise ValueError(f"Part end must be greater than start: {seg!r}")
        out.append([s, e])
    if not out:
        raise ValueError("No valid time ranges provided in --parts")
    return out


def normalize_parts(raw_parts: list[Any]) -> list[list[float]]:
    """Normalize a list of [start, end] pairs (numbers or HMS strings) into float pairs."""
    result: list[list[float]] = []
    for pair in raw_parts:
        s, e = parse_timestamp(pair[0]), parse_timestamp(pair[1])
        if e <= s:
            raise ValueError(f"Part end must be greater than start: {pair!r}")
        result.append([s, e])
    return result


def load_plan(plan_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Load a generic plan.json (either a list of clips or {meta..., clips: [...]})."""
    raw = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    if isinstance(raw, list):
        return {}, raw
    if isinstance(raw, dict) and isinstance(raw.get("clips"), list):
        meta = {k: v for k, v in raw.items() if k != "clips"}
        return meta, raw["clips"]
    raise ValueError(f"plan.json must be a list of clips or an object with a 'clips' list: {plan_path}")


def escape_ffmpeg_filter_path(path: Path | str) -> str:
    """Escape a filesystem path for FFmpeg libass filter arguments (two-level Windows-safe)."""
    s = Path(path).as_posix()
    # Inside FFmpeg filter options, wrap in single quotes and escape colons/brackets/quotes:
    # Level 1 (filtergraph) strips single quotes; Level 2 (filter option) unescapes \: -> :
    s = (
        s.replace("\\", "/")
        .replace("'", r"\'")
        .replace(":", r"\:")
        .replace("[", r"\[")
        .replace("]", r"\]")
    )
    return f"'{s}'"


def _safe_rel_or_escaped(target: Path, base_dir: Path) -> str:
    """Prefer POSIX relative path from base_dir; fall back to FFmpeg-escaped absolute path if cross-drive."""
    try:
        rel = os.path.relpath(str(target.resolve()), str(base_dir.resolve()))
        return escape_ffmpeg_filter_path(Path(rel))
    except ValueError:
        return escape_ffmpeg_filter_path(target.resolve())


# ---------------------------------------------------------------------------
# 1. fansubkit clip cut
# ---------------------------------------------------------------------------

def cut_segments(
    src: Path,
    parts: list[list[float]],
    out: Path,
    *,
    fade: float = 0.6,
    crf: int = 14,
    preset: str = "veryfast",
    audio_bitrate: str = "192k",
) -> Path:
    """Frame-accurately cut and concatenate one or more segments with optional audio fade-out."""
    ffmpeg_bin = _require_bin("ffmpeg")
    norm_parts = normalize_parts(parts)
    n = len(norm_parts)
    args = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    for s, e in norm_parts:
        args += ["-ss", f"{s:.3f}", "-t", f"{e - s:.3f}", "-i", str(src)]

    fc: list[str] = []
    for i in range(n):
        fc.append(f"[{i}:v]setpts=PTS-STARTPTS[v{i}]")
        fc.append(f"[{i}:a]asetpts=PTS-STARTPTS[a{i}]")

    total = sum(e - s for s, e in norm_parts)
    if n == 1:
        v_map = "[v0]"
        a_src = "[a0]"
    else:
        fc.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
        v_map = "[v]"
        a_src = "[a]"

    if fade > 0 and total > fade + 0.1:
        fc.append(f"{a_src}afade=t=out:st={total - fade:.3f}:d={fade:.3f}[aout]")
        a_map = "[aout]"
    else:
        a_map = a_src

    out.parent.mkdir(parents=True, exist_ok=True)
    args += [
        "-filter_complex",
        ";".join(fc),
        "-map",
        v_map,
        "-map",
        a_map,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        audio_bitrate,
        "-ar",
        "44100",
        "-movflags",
        "+faststart",
        str(out),
    ]
    subprocess.run(args, check=True, timeout=1800)
    return out


def _cmd_cut(args: argparse.Namespace) -> int:
    if args.parts:
        if not args.src or not args.out:
            print("Error: --src and --out are required when using --parts.", file=sys.stderr)
            return 2
        if not args.src.is_file():
            print(f"Error: source video not found: {args.src}", file=sys.stderr)
            return 1
        parts = parse_parts_spec(args.parts)
        want = sum(e - s for s, e in parts)
        cut_segments(
            args.src,
            parts,
            args.out,
            fade=args.fade,
            crf=args.crf,
            preset=args.preset,
            audio_bitrate=args.audio_bitrate,
        )
        got = probe_duration(args.out)
        flag = "OK" if abs(got - want) < 0.25 else "WARN: duration drift"
        print(f"[cut] {args.out.name}: expected={want:.2f}s actual={got:.2f}s ({flag}) {args.out.stat().st_size / 1e6:.1f}MB")
        return 0

    if not args.plan:
        print("Error: provide either --plan <plan.json> or --parts <start-end,...>.", file=sys.stderr)
        return 2

    plan_meta, clips = load_plan(args.plan)
    only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else set()
    if only:
        clips = [c for c in clips if c.get("id") in only]

    out_dir = Path(args.out_dir or plan_meta.get("out_dir") or "clips")
    out_dir.mkdir(parents=True, exist_ok=True)
    default_src = args.src or (Path(plan_meta["src"]) if plan_meta.get("src") else None)

    grand = 0.0
    for c in clips:
        clip_src = Path(c["src"]) if c.get("src") else default_src
        if not clip_src or not clip_src.is_file():
            print(f"Error: source video missing for clip {c.get('id')}: {clip_src}", file=sys.stderr)
            return 1
        parts = normalize_parts(c["parts"])
        out_file = out_dir / f"{c['id']}.mp4"
        want = sum(e - s for s, e in parts)
        if not args.force and out_file.is_file() and abs(probe_duration(out_file) - want) < 0.25:
            print(f"[cut] {c['id']}: already exists and duration matches ({want:.1f}s), skipping")
        else:
            cut_segments(
                clip_src,
                parts,
                out_file,
                fade=args.fade,
                crf=args.crf,
                preset=args.preset,
                audio_bitrate=args.audio_bitrate,
            )
            got = probe_duration(out_file)
            flag = "OK" if abs(got - want) < 0.25 else "WARN: duration drift"
            print(f"[cut] {c['id']}: expected={want:.2f}s actual={got:.2f}s ({flag}) {out_file.stat().st_size / 1e6:.1f}MB")
        grand += want

    print(f"[cut] Total duration: {grand:.1f}s ({int(grand // 60)}:{grand % 60:04.1f})")
    return 0


# ---------------------------------------------------------------------------
# 2. fansubkit clip burn + 2x2 QA sheet
# ---------------------------------------------------------------------------

def build_speakers_map_from_session(session_dir: Path, stage: str = "translation") -> Path | None:
    """Convert reviewed speaker fields in segments.toml to output/speakers_map.json."""
    rel_work = "transcript/work/segments.toml" if stage == "transcript" else "translation/work/segments.toml"
    work = session_dir / rel_work
    if not work.is_file():
        return None
    segs = tomllib.loads(work.read_text(encoding="utf-8")).get("segments", [])
    rows = []
    for s in segs:
        rows.append(
            {
                "id": s["id"],
                "start": float(s["start"]),
                "end": float(s["end"]),
                "speaker": (s.get("speaker") or "").strip(),
            }
        )
    out = session_dir / "output" / "speakers_map.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {"meta": {"source": "reviewed speaker field", "stage": stage}, "segments": rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return out


def make_qa_contact_sheet(video_path: Path, out_image: Path, tile_width: int = 960) -> Path:
    """Generate a 2x2 QA contact sheet using 4 leading ``-ss`` inputs + ``xstack`` (never ``select=eq``)."""
    ffmpeg_bin = _require_bin("ffmpeg")
    dur = probe_duration(video_path)
    w, h = probe_dimensions(video_path)
    if dur < 6.0:
        stamps = [dur * 0.15, dur * 0.40, dur * 0.65, max(0.0, dur * 0.88)]
    else:
        stamps = [min(1.5, dur * 0.1), dur * 0.33, dur * 0.66, max(dur - 2.5, dur * 0.85)]

    scale_expr = f"scale=-2:{tile_width}" if h > w else f"scale={tile_width}:-2"
    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y"]
    for t in stamps:
        cmd += ["-ss", f"{max(0.0, t):.2f}", "-i", str(video_path)]
    cmd += [
        "-filter_complex",
        (
            f"[0:v]{scale_expr}[v0];[1:v]{scale_expr}[v1];"
            f"[2:v]{scale_expr}[v2];[3:v]{scale_expr}[v3];"
            "[v0][v1][v2][v3]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0[v]"
        ),
        "-map",
        "[v]",
        "-frames:v",
        "1",
        str(out_image),
    ]
    out_image.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if res.returncode != 0:
        raise RuntimeError(f"QA contact sheet generation failed:\n{res.stderr[-600:]}")
    return out_image


def burn_video(
    video_path: Path,
    ass_path: Path,
    out_path: Path,
    *,
    fonts_dir: Path | str | None = None,
    crf: int = 18,
    preset: str = "medium",
    fade_in: float = 0.0,
    fade_out: float = 0.0,
    copy_audio: bool = True,
    qa_out: Path | None = None,
) -> tuple[Path, Path | None]:
    """Burn ASS subtitles into video with Windows-safe libass path handling and optional 2x2 QA sheet."""
    ffmpeg_bin = _require_bin("ffmpeg")
    video_abs = video_path.resolve()
    ass_abs = ass_path.resolve()
    out_abs = out_path.resolve()
    out_abs.parent.mkdir(parents=True, exist_ok=True)

    resolved_fonts = resolve_fonts_dir(fonts_dir)
    ass_dir = ass_abs.parent

    # Run FFmpeg in ass_dir so the ASS path is a clean local filename (zero Windows drive-colon issues)
    ass_filter = f"ass={escape_ffmpeg_filter_path(ass_abs.name)}"
    if resolved_fonts.is_dir():
        fonts_arg = _safe_rel_or_escaped(resolved_fonts, ass_dir)
        ass_filter += f":fontsdir={fonts_arg}"

    vf_parts = [ass_filter]
    dur = probe_duration(video_abs)
    if fade_in > 0:
        vf_parts.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0 and dur > fade_out + 0.1:
        vf_parts.append(f"fade=t=out:st={dur - fade_out:.3f}:d={fade_out:.3f}")

    audio_args = ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "192k"]
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(video_abs),
        "-vf",
        ",".join(vf_parts),
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        *audio_args,
        "-movflags",
        "+faststart",
        str(out_abs),
    ]
    res = subprocess.run(
        cmd,
        cwd=str(ass_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=3600,
    )
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg burn failed:\n{res.stderr[-800:]}")

    qa_path: Path | None = None
    if qa_out is not None:
        qa_path = make_qa_contact_sheet(out_abs, qa_out)
    return out_abs, qa_path


def _cmd_burn(args: argparse.Namespace) -> int:
    if args.plan:
        plan_meta, clips = load_plan(args.plan)
        only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else set()
        if only:
            clips = [c for c in clips if c.get("id") in only]
        sessions_root = Path(args.sessions_root or plan_meta.get("sessions_root") or "sessions")
        media_dir = Path(args.media_dir or plan_meta.get("media_dir") or "clips")
        exports_dir = Path(args.exports_dir or plan_meta.get("exports_dir") or "exports")
        exports_dir.mkdir(parents=True, exist_ok=True)

        for c in clips:
            sess = sessions_root / c.get("dir", c["id"])
            out_dir = sess / "output"
            media = Path(c["media"]) if c.get("media") else (media_dir / f"{c['id']}.mp4")
            if not media.is_file():
                print(f"Error: clip media not found for {c['id']}: {media}", file=sys.stderr)
                return 1
            srts = sorted(out_dir.glob("*.zh.srt")) or sorted(out_dir.glob("*.srt"))
            if not srts:
                print(f"Error: no .srt found under {out_dir}", file=sys.stderr)
                return 1

            diarize_map = build_speakers_map_from_session(sess, stage="translation")
            if diarize_map is None:
                diarize_map = build_speakers_map_from_session(sess, stage="transcript")

            ass_out = out_dir / "styled.ass"
            events_file = sess / "events.json" if (sess / "events.json").is_file() else args.events
            notes_file = sess / "notes.json" if (sess / "notes.json").is_file() else args.notes
            build_ass(
                srt_path=srts[0],
                out_path=ass_out,
                notes_path=notes_file,
                events_path=events_file,
                diarize_path=diarize_map or args.diarize,
                layout=c.get("layout", args.layout),
                preset=c.get("preset", args.preset),
                title=c.get("out_name", c["id"]),
                fonts_dir=args.fonts_dir,
            )

            exp = exports_dir / f"{c.get('out_name', c['id'])}.mp4"
            qa_img = None if args.no_qa else (out_dir / "qa" / "frames.jpg")
            burned, qa_done = burn_video(
                media,
                ass_out,
                exp,
                fonts_dir=args.fonts_dir,
                crf=args.crf,
                preset=args.ffmpeg_preset,
                fade_in=args.fade_in,
                fade_out=args.fade_out,
                copy_audio=not args.reencode_audio,
                qa_out=qa_img,
            )
            got = probe_duration(burned)
            print(
                f"[burn] {c['id']}: {burned.name} ({got:.2f}s, {burned.stat().st_size / 1e6:.1f}MB)"
                + (f" | QA: {qa_done}" if qa_done else "")
            )
        return 0

    # Single-file burn mode
    if not args.video or not args.out:
        print("Error: provide --plan <plan.json>, or --video + (--ass|--srt) + --out.", file=sys.stderr)
        return 2
    if not args.video.is_file():
        print(f"Error: input video not found: {args.video}", file=sys.stderr)
        return 1

    ass_path = args.ass
    if ass_path is None:
        if not args.srt:
            print("Error: provide either --ass or --srt.", file=sys.stderr)
            return 2
        ass_path = args.out.with_suffix(".ass")
        build_ass(
            srt_path=args.srt,
            out_path=ass_path,
            ja_srt_path=args.ja_srt,
            notes_path=args.notes,
            events_path=args.events,
            diarize_path=args.diarize,
            layout=args.layout,
            preset=args.preset,
            fonts_dir=args.fonts_dir,
        )

    qa_img = None if args.no_qa else (args.qa_out or args.out.with_name(f"{args.out.stem}_qa_2x2.jpg"))
    burned, qa_done = burn_video(
        args.video,
        ass_path,
        args.out,
        fonts_dir=args.fonts_dir,
        crf=args.crf,
        preset=args.ffmpeg_preset,
        fade_in=args.fade_in,
        fade_out=args.fade_out,
        copy_audio=not args.reencode_audio,
        qa_out=qa_img,
    )
    got = probe_duration(burned)
    print(
        f"[burn] {burned} ({got:.2f}s, {burned.stat().st_size / 1e6:.1f}MB)"
        + (f" | QA: {qa_done}" if qa_done else "")
    )
    return 0


# ---------------------------------------------------------------------------
# 3. fansubkit clip init
# ---------------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _toml_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _fmt_num(val: float) -> str:
    s = f"{float(val):.3f}".rstrip("0").rstrip(".")
    return s if s else "0"


def _fmt_hms(t: float) -> str:
    m, s = divmod(float(t), 60)
    return f"{int(m // 60)}:{int(m) % 60:02d}:{s:05.2f}"


def map_diarize(ep_dia: Path, parts: list[list[float]], out: Path) -> int:
    """Map episode-level diarization segments onto a multi-part clip timeline."""
    if not ep_dia.is_file():
        return 0
    raw = json.loads(ep_dia.read_text(encoding="utf-8-sig"))
    segs = raw.get("segments", []) if isinstance(raw, dict) else raw
    rows = []
    off = 0.0
    for s, e in normalize_parts(parts):
        for d in segs:
            a, b = max(float(d["start"]), s), min(float(d["end"]), e)
            if b - a < 0.12:
                continue
            r = dict(d)
            r["start"] = round(a - s + off, 3)
            r["end"] = round(b - s + off, 3)
            r["orig_start"] = d["start"]
            rows.append(r)
        off += e - s
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {"meta": {"source": "episode diarize mapped to clip timeline"}, "segments": rows},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return len(rows)


def slice_episode_transcript(ep_raw_toml: Path, parts: list[list[float]]) -> list[dict[str, Any]]:
    """Slice an episode's word-level segments.toml into a multi-part clip timeline."""
    if not ep_raw_toml.is_file():
        return []
    data = tomllib.loads(ep_raw_toml.read_text(encoding="utf-8"))
    ep_segs = data.get("segments", [])
    out: list[dict[str, Any]] = []
    off = 0.0
    prev_end = 0.0
    for s, e in normalize_parts(parts):
        for seg in ep_segs:
            st = float(seg["start"])
            en = float(seg["end"])
            ov = min(en, e) - max(st, s)
            if ov <= 0:
                continue
            mid = 0.5 * (st + en)
            if not (s <= mid <= e) and ov < 0.35 * max(0.01, en - st):
                continue
            ns = max(prev_end, round(max(st, s) - s + off, 3))
            ne = max(round(ns + 0.05, 3), round(min(en, e) - s + off, 3))
            words = []
            w_prev = ns
            for w in seg.get("words", []) or []:
                wst = float(w["start"])
                wen = float(w["end"])
                if wen <= s or wst >= e:
                    continue
                nws = min(ne, max(w_prev, round(max(wst, s) - s + off, 3)))
                nwe = min(ne, max(nws, round(min(wen, e) - s + off, 3)))
                words.append(
                    {
                        "text": str(w.get("text", "")),
                        "start": nws,
                        "end": nwe,
                        "speaker": str(w.get("speaker", seg.get("speaker", "speaker_0"))),
                        "type": str(w.get("type", "word")),
                    }
                )
                w_prev = nwe
            out.append(
                {
                    "id": f"1-s{len(out) + 1}",
                    "start": ns,
                    "end": ne,
                    "speaker": str(seg.get("speaker", "speaker_0")),
                    "ja": str(seg.get("ja", "")).strip(),
                    "words": words,
                }
            )
            prev_end = ne
        off += e - s
    return [x for x in out if x["ja"]]


def write_segments_toml(
    path: Path,
    segs: list[dict[str, Any]],
    generated_at: str,
    include_words: bool,
) -> None:
    """Write rajio-compatible segments.toml (raw with words or work without words)."""
    lines = [
        "version = 1",
        "",
        "[source]",
        'kind = "transcript"',
        f'generated_at = "{generated_at}"',
        "",
    ]
    for seg in segs:
        lines.append("[[segments]]")
        lines.append(f'id = "{_toml_escape(seg["id"])}"')
        lines.append(f"start = {_fmt_num(seg['start'])}")
        lines.append(f"end = {_fmt_num(seg['end'])}")
        lines.append(f'speaker = "{_toml_escape(seg["speaker"])}"')
        lines.append(f'ja = "{_toml_escape(seg["ja"])}"')
        lines.append("")
        if include_words:
            for w in seg.get("words") or []:
                if not w["text"]:
                    continue
                lines.append("[[segments.words]]")
                lines.append(f'text = "{_toml_escape(w["text"])}"')
                lines.append(f"start = {_fmt_num(w['start'])}")
                lines.append(f"end = {_fmt_num(w['end'])}")
                lines.append(f'speaker = "{_toml_escape(w["speaker"])}"')
                lines.append(f'type = "{_toml_escape(w["type"])}"')
                lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _update_session_toml_to_work(session_dir: Path, raw_toml: Path, generated_at: str) -> None:
    st_path = session_dir / "session.toml"
    if not st_path.is_file():
        return
    data = tomllib.loads(st_path.read_text(encoding="utf-8"))
    raw_sha = _sha256_file(raw_toml)
    audio_stage = data.get("stages", {}).get("audio", {})
    input_audio = audio_stage.get("audio", "audio/extracted.m4a")
    chunk_count = int(audio_stage.get("chunk_count", 1))

    txt = st_path.read_text(encoding="utf-8")
    txt = re.sub(r'^updated_at\s*=\s*"[^"]*"', f'updated_at = "{generated_at}"', txt, flags=re.M)
    txt = re.sub(r'^current_stage\s*=\s*"[^"]*"', 'current_stage = "transcript_work"', txt, flags=re.M)
    marker = "[stages.transcript_raw]"
    idx = txt.find(marker)
    prefix = txt[:idx].rstrip() if idx != -1 else txt.rstrip()

    sep = "\\\\" if "\\" in input_audio else "/"
    raw_rel = f"transcript{sep}raw{sep}segments.toml"
    work_rel = f"transcript{sep}work{sep}segments.toml"
    ckpt_rel = f"transcript{sep}raw{sep}checkpoints"

    tail = f"""
[stages.transcript_raw]
status = "done"
started_at = "{generated_at}"
input_audio = "{_toml_escape(input_audio)}"
checkpoints_dir = "{ckpt_rel}"
input_count = {chunk_count}
segments = "{raw_rel}"
segments_sha256 = "{raw_sha}"
completed_at = "{generated_at}"

[stages.transcript_work]
status = "waiting"
source_segments = "{raw_rel}"
segments = "{work_rel}"
started_at = "{generated_at}"

[stages.translation_work]
status = "pending"

[stages.export]
status = "pending"

[transcription]
provider = "openai"
model = "whisper-1"
segmenter = "integrated"
"""
    st_path.write_text(prefix + "\n" + tail, encoding="utf-8")


def _extract_frontmatter_field(md_text: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}:\s*\"?([^\"\r\n]+)\"?\s*$", md_text, flags=re.M)
    return m.group(1).strip() if m else ""


def _extract_markdown_section(md_text: str, heading: str) -> str:
    pattern = rf"(^{re.escape(heading)}\s*$.*?)(?=^#{{1,3}}\s|\Z)"
    m = re.search(pattern, md_text, flags=re.M | re.S)
    return m.group(1).strip() if m else ""


def build_clip_description(
    clip: dict[str, Any],
    media: Path,
    ep_desc_text: str = "",
    episode_session_name: str = "",
) -> str:
    """Generate a generic, zero-hardcoding rajio-compatible description.md for a clip."""
    parts = normalize_parts(clip["parts"])
    timeline: list[str] = []
    off = 0.0
    for i, (s, e) in enumerate(parts, start=1):
        timeline.append(
            f"  - Part {i}: source {_fmt_hms(s)}-{_fmt_hms(e)} -> clip {_fmt_hms(off)}-{_fmt_hms(off + e - s)}"
        )
        off += e - s

    title = clip.get("out_name") or clip.get("title") or clip["id"]
    url = clip.get("url") or _extract_frontmatter_field(ep_desc_text, "url") or ""
    published_at = clip.get("published_at") or _extract_frontmatter_field(ep_desc_text, "published_at") or ""

    ctx_lines = [f"- {line}" for line in (clip.get("context") or [])]
    if not ctx_lines:
        ctx_lines = ["- (Add brief clip context here.)"]

    term_lines = [f"- {t}" for t in (clip.get("terms") or [])]
    ep_cast = _extract_markdown_section(ep_desc_text, "### Cast / Speakers")
    ep_glossary = _extract_markdown_section(ep_desc_text, "## Glossary And Fixed Terms")
    ep_style = _extract_markdown_section(ep_desc_text, "## Style Requirements")

    cast_block = ep_cast or (
        "### Cast / Speakers\n\n"
        "| speaker | Notes |\n"
        "| --- | --- |\n"
        "| `SpeakerA` | Primary speaker |\n"
        "| `SpeakerB` | Secondary speaker |\n"
    )

    if ep_glossary:
        ep_glossary_body = ep_glossary.split("\n", 1)[1].strip() if "\n" in ep_glossary else ""
        glossary_block = "## Glossary And Fixed Terms\n\n"
        if term_lines:
            glossary_block += "### Clip-Specific Terms\n\n" + "\n".join(term_lines) + "\n\n"
        if ep_glossary_body:
            glossary_block += "### Episode Glossary\n\n" + ep_glossary_body + "\n"
    else:
        glossary_block = "## Glossary And Fixed Terms\n\n" + (
            "\n".join(term_lines) if term_lines else "- (Add proper nouns & ASR recovery terms here.)"
        ) + "\n"

    style_block = ep_style or (
        "## Style Requirements\n\n"
        "- Translate into natural Simplified Chinese subtitles matching each speaker's persona.\n"
        "- Keep lines concise (<= 16 CJK chars per line when possible) and omit trailing commas/periods.\n"
    )

    src_note = (
        f"- Source episode session: `../{episode_session_name}/description.md`"
        if episode_session_name
        else "- Source: multi-segment clip"
    )

    fm_lines = [
        "---",
        f'media: "{media.as_posix()}"',
        f'title: "{title}"',
    ]
    if url:
        fm_lines.append(f'url: "{url}"')
    if published_at:
        fm_lines.append(f"published_at: {published_at}")
    fm_lines.append("---")

    return (
        "\n".join(fm_lines)
        + "\n\n## Context\n\n"
        + f"{src_note}\n"
        + f"- Clip timeline ({len(parts)} part(s), total ~{off:.1f}s; subtitle timestamps = clip time):\n"
        + "\n".join(timeline)
        + "\n- Clip summary:\n"
        + "\n".join(ctx_lines)
        + "\n\n"
        + cast_block
        + "\n\n"
        + glossary_block
        + "\n"
        + style_block
        + "\n"
    )


def _cmd_init(args: argparse.Namespace) -> int:
    plan_meta: dict[str, Any] = {}
    if args.plan:
        plan_meta, clips = load_plan(args.plan)
        only = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else set()
        if only:
            clips = [c for c in clips if c.get("id") in only]
    elif args.parts and args.clip_id:
        clips = [
            {
                "id": args.clip_id,
                "dir": args.clip_id,
                "parts": parse_parts_spec(args.parts),
            }
        ]
    else:
        print("Error: provide either --plan <plan.json> or --clip-id + --parts.", file=sys.stderr)
        return 2

    sessions_root = Path(args.sessions_root or plan_meta.get("sessions_root") or "sessions")
    media_dir = Path(args.media_dir or plan_meta.get("media_dir") or "clips")
    default_ep = args.episode_session or (
        Path(plan_meta["episode_session"]) if plan_meta.get("episode_session") else None
    )

    rajio_bin = shutil.which("rajio") if args.run_rajio else None
    if args.run_rajio and not rajio_bin:
        print("Error: --run-rajio requested, but `rajio` CLI was not found on PATH.", file=sys.stderr)
        return 1

    preset_obj = load_preset(preset=args.preset) if args.preset else None

    for c in clips:
        sess = sessions_root / c.get("dir", c["id"])
        media = Path(c["media"]) if c.get("media") else (media_dir / f"{c['id']}.mp4")
        ep = Path(c["episode_session"]) if c.get("episode_session") else default_ep

        (sess / "review").mkdir(parents=True, exist_ok=True)
        ep_desc_text = ""
        ep_name = ""
        if ep and ep.is_dir():
            ep_name = ep.name
            ep_desc = ep / "description.md"
            if ep_desc.is_file():
                ep_desc_text = ep_desc.read_text(encoding="utf-8")

        # Write or copy events.json
        events_dst = sess / "events.json"
        if not events_dst.is_file() or args.force:
            if preset_obj is not None:
                events_dst.write_text(json.dumps(preset_obj, ensure_ascii=False, indent=2), encoding="utf-8")
            elif ep and (ep / "events.json").is_file():
                shutil.copy2(ep / "events.json", events_dst)

        # Write description.md
        desc_path = sess / "description.md"
        if not desc_path.is_file() or args.force_desc or args.force:
            desc_path.write_text(
                build_clip_description(c, media, ep_desc_text=ep_desc_text, episode_session_name=ep_name),
                encoding="utf-8",
            )

        # Map diarization if available
        n_dia = 0
        if ep and (ep / "review" / "diarize.json").is_file():
            n_dia = map_diarize(ep / "review" / "diarize.json", c["parts"], sess / "review" / "diarize.json")

        # Optionally run rajio audio stage
        if args.run_rajio and rajio_bin and not (sess / "session.toml").is_file():
            if not media.is_file():
                print(f"Error: cannot run rajio audio stage; missing clip media: {media}", file=sys.stderr)
                return 1
            subprocess.run([rajio_bin, str(sess), "--continue", "step"], check=True)

        # Slice episode word-level raw transcript if available
        n_segs = 0
        ep_raw = ep / "transcript" / "raw" / "segments.toml" if ep else None
        if ep_raw and ep_raw.is_file():
            segs = slice_episode_transcript(ep_raw, c["parts"])
            n_segs = len(segs)
            gen_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
            raw_toml = sess / "transcript" / "raw" / "segments.toml"
            work_toml = sess / "transcript" / "work" / "segments.toml"
            (sess / "transcript" / "raw" / "checkpoints").mkdir(parents=True, exist_ok=True)
            (sess / "transcript" / "work" / "suggested-patches").mkdir(parents=True, exist_ok=True)
            write_segments_toml(raw_toml, segs, gen_at, include_words=True)
            write_segments_toml(work_toml, segs, gen_at, include_words=False)
            _update_session_toml_to_work(sess, raw_toml, gen_at)

        print(
            f"[init] {c['id']} -> {sess} | media={'OK' if media.is_file() else 'MISSING'} "
            f"| segs={n_segs} | diarize={n_dia}"
        )
    return 0


def register_clip_subcommand(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``fansubkit clip`` subcommand group (cut / burn / init)."""
    clip_parser = subparsers.add_parser(
        "clip",
        help="Frame-accurate clip cutting, ASS burning + 2x2 QA sheets, and clip session init.",
    )
    clip_sub = clip_parser.add_subparsers(dest="clip_cmd", required=True)

    # --- clip cut ---
    p_cut = clip_sub.add_parser(
        "cut",
        help="Frame-accurate multi-segment cutting and concatenation via FFmpeg.",
    )
    p_cut.add_argument("--plan", type=Path, default=None, help="Path to clips plan.json")
    p_cut.add_argument("--src", type=Path, default=None, help="Source video path")
    p_cut.add_argument("--parts", default=None, help='Comma-separated ranges, e.g. "12.5-45.0,1:02:10-1:03:05"')
    p_cut.add_argument("--out", type=Path, default=None, help="Output mp4 path (when using --parts)")
    p_cut.add_argument("--out-dir", type=Path, default=None, help="Output directory (when using --plan)")
    p_cut.add_argument("--only", default="", help="Comma-separated clip IDs to process from plan.json")
    p_cut.add_argument("--fade", type=float, default=0.6, help="Audio fade-out duration in seconds (default: 0.6)")
    p_cut.add_argument("--crf", type=int, default=14, help="Intermediate video CRF (default: 14)")
    p_cut.add_argument("--preset", default="veryfast", help="x264 preset (default: veryfast)")
    p_cut.add_argument("--audio-bitrate", default="192k", help="AAC audio bitrate (default: 192k)")
    p_cut.add_argument("--force", action="store_true", help="Re-cut even if existing clip duration matches")
    p_cut.set_defaults(func=_cmd_cut)

    # --- clip burn ---
    p_burn = clip_sub.add_parser(
        "burn",
        help="Cross-platform safe FFmpeg ASS burning + 4-frame leading -ss xstack QA sheet.",
    )
    p_burn.add_argument("--plan", type=Path, default=None, help="Batch burn from plan.json")
    p_burn.add_argument("--only", default="", help="Comma-separated clip IDs (with --plan)")
    p_burn.add_argument("--sessions-root", type=Path, default=None, help="Sessions directory (with --plan)")
    p_burn.add_argument("--media-dir", type=Path, default=None, help="Cut clips directory (with --plan)")
    p_burn.add_argument("--exports-dir", type=Path, default=None, help="Exported videos directory (with --plan)")
    p_burn.add_argument("--video", type=Path, default=None, help="Single-file mode: input video path")
    p_burn.add_argument("--ass", type=Path, default=None, help="Single-file mode: prebuilt ASS path")
    p_burn.add_argument("--srt", type=Path, default=None, help="Single-file mode: compile SRT to ASS before burning")
    p_burn.add_argument("--ja-srt", type=Path, default=None, help="Optional Japanese SRT (with --srt)")
    p_burn.add_argument("--events", type=Path, default=None, help="Optional events.json")
    p_burn.add_argument("--notes", type=Path, default=None, help="Optional notes.json")
    p_burn.add_argument("--diarize", type=Path, default=None, help="Optional speakers/diarize JSON")
    p_burn.add_argument("--layout", default="horizontal", help="Built-in ASS layout (default: horizontal)")
    p_burn.add_argument("--preset", default=None, help="Built-in preset name or custom preset JSON path")
    p_burn.add_argument("--out", type=Path, default=None, help="Single-file mode: output mp4 path")
    p_burn.add_argument("--fonts-dir", type=Path, default=None, help="Fonts directory (default: $FANSUBKIT_FONTS_DIR or ./fonts)")
    p_burn.add_argument("--crf", type=int, default=18, help="Output x264 CRF (default: 18)")
    p_burn.add_argument("--ffmpeg-preset", default="medium", help="Output x264 preset (default: medium)")
    p_burn.add_argument("--fade-in", type=float, default=0.0, help="Optional video fade-in seconds")
    p_burn.add_argument("--fade-out", type=float, default=0.0, help="Optional video fade-out seconds")
    p_burn.add_argument("--reencode-audio", action="store_true", help="Re-encode audio to AAC 192k instead of stream copy")
    p_burn.add_argument("--qa-out", type=Path, default=None, help="Path for 2x2 QA contact sheet image")
    p_burn.add_argument("--no-qa", action="store_true", help="Skip 2x2 QA contact sheet generation")
    p_burn.set_defaults(func=_cmd_burn)

    # --- clip init ---
    p_init = clip_sub.add_parser(
        "init",
        help="Initialize clip workspace, description.md, mapped diarization, and word-level segments.",
    )
    p_init.add_argument("--plan", type=Path, default=None, help="Path to clips plan.json")
    p_init.add_argument("--clip-id", default=None, help="Single-clip mode: clip ID")
    p_init.add_argument("--parts", default=None, help="Single-clip mode: comma-separated start-end ranges")
    p_init.add_argument("--episode-session", type=Path, default=None, help="Source full-episode session directory")
    p_init.add_argument("--sessions-root", type=Path, default=None, help="Target sessions directory (default: ./sessions)")
    p_init.add_argument("--media-dir", type=Path, default=None, help="Directory holding cut clip mp4 files (default: ./clips)")
    p_init.add_argument("--preset", default=None, help="Optional preset name or JSON path to seed events.json")
    p_init.add_argument("--only", default="", help="Comma-separated clip IDs (with --plan)")
    p_init.add_argument("--run-rajio", action="store_true", help="Run `rajio <session> --continue step` for audio stage")
    p_init.add_argument("--force-desc", action="store_true", help="Overwrite existing description.md")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing description.md and events.json")
    p_init.set_defaults(func=_cmd_init)
