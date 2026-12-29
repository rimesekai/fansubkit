"""Multimodal QA and session recovery toolkit for VTuber & radio fansub workflows.

Provides three subcommands under ``fansubkit qa``:
- ``lights``: 5 fps avatar / speaking-indicator pixel brightness verification against subtitle speakers
  using configurable JSON ROI regions (zero hardcoded coordinates or speaker names).
- ``align``: Multi-anchor offset calibration and word-level timestamp mapping from an episode
  ``segments.toml`` (or JSON) onto an extended clip timeline.
- ``resync``: Safe, backup-first media fingerprint & audio metadata resynchronization for ``session.toml``
  after extending or re-cutting clip media without losing manual transcript/translation edits.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_box(spec: str | list[int] | tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if isinstance(spec, (list, tuple)):
        parts = [int(v) for v in spec]
    else:
        parts = [int(x.strip()) for x in str(spec).split(",")]
    if len(parts) != 4:
        raise ValueError(f"ROI box must be x0,x1,y0,y1 (4 integers), got: {spec!r}")
    x0, x1, y0, y1 = parts
    if x1 <= x0 or y1 <= y0 or x0 < 0 or y0 < 0:
        raise ValueError(f"Invalid ROI box bounds (need 0 <= x0 < x1 and 0 <= y0 < y1): {parts}")
    return x0, x1, y0, y1


def _box_luma(buf: bytes, fi: int, frame_size: int, width: int, box: tuple[int, int, int, int]) -> float:
    x0, x1, y0, y1 = box
    base = fi * frame_size
    total = 0
    cnt = 0
    for y in range(y0, y1):
        row = base + y * width * 3
        for x in range(x0, x1):
            p = row + x * 3
            total += buf[p] + buf[p + 1] + buf[p + 2]
            cnt += 3
    return total / max(cnt, 1)


def _load_segments_any(path: Path) -> list[dict[str, Any]]:
    suf = path.suffix.lower()
    if suf == ".toml":
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return list(data.get("segments", []))
    if suf == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        return list(data["segments"] if isinstance(data, dict) and "segments" in data else data)
    raise ValueError(f"Unsupported segments file (expected .toml or .json): {path}")


def load_regions_config(
    regions_config: Path | None,
    inline_regions: list[str] | None,
    *,
    width: int = 320,
    height: int = 180,
    extra_ignore_speakers: list[str] | None = None,
) -> dict[str, Any]:
    """Load ROI region definitions from JSON config and/or ``SPEAKER=x0,x1,y0,y1`` CLI flags."""
    regions: list[dict[str, Any]] = []
    ignore_speakers: set[str] = set(extra_ignore_speakers or [])
    w, h = width, height

    if regions_config is not None:
        cfg = json.loads(regions_config.read_text(encoding="utf-8"))
        w = int(cfg.get("width", w))
        h = int(cfg.get("height", h))
        for spk in cfg.get("ignore_speakers", []):
            ignore_speakers.add(str(spk))
        raw_regions = cfg.get("regions", [])
        if isinstance(raw_regions, dict):
            for spk_name, box_spec in raw_regions.items():
                regions.append(
                    {
                        "speaker": str(spk_name),
                        "label": str(spk_name)[:1].upper() or "?",
                        "box": _parse_box(box_spec),
                    }
                )
        else:
            for idx, entry in enumerate(raw_regions):
                spk_name = str(entry["speaker"])
                regions.append(
                    {
                        "speaker": spk_name,
                        "label": str(entry.get("label") or spk_name[:1].upper() or str(idx + 1)),
                        "box": _parse_box(entry["box"]),
                    }
                )

    for spec in inline_regions or []:
        if "=" not in spec:
            raise ValueError(f"Inline --region must be 'SPEAKER=x0,x1,y0,y1', got: {spec!r}")
        spk_name, box_str = spec.split("=", 1)
        spk_name = spk_name.strip()
        if not spk_name:
            raise ValueError(f"Empty speaker name in --region: {spec!r}")
        regions.append(
            {
                "speaker": spk_name,
                "label": spk_name[:1].upper() or "?",
                "box": _parse_box(box_str),
            }
        )

    if not regions:
        raise ValueError(
            "No ROI regions configured. Provide --regions-config <regions.json> "
            "or at least one --region 'SPEAKER=x0,x1,y0,y1'."
        )

    for r in regions:
        x0, x1, y0, y1 = r["box"]
        if x1 > w or y1 > h:
            raise ValueError(
                f"Region {r['speaker']!r} box {r['box']} exceeds probe frame dimensions {w}x{h}."
            )

    return {
        "width": w,
        "height": h,
        "regions": regions,
        "ignore_speakers": sorted(ignore_speakers),
    }


def verify_lights(
    clip: Path,
    segments_path: Path,
    regions_cfg: dict[str, Any],
    *,
    start: float = 0.0,
    end: float = 1e9,
    fps: int = 5,
    threshold_ratio: float = 0.5,
    show_timeline: bool = False,
) -> dict[str, Any]:
    """Run 5 fps ROI brightness check and cross-validate against subtitle ``speaker`` labels."""
    all_segs = _load_segments_any(segments_path)
    segs = [s for s in all_segs if float(s["end"]) > start and float(s["start"]) < end]
    if not segs:
        return {"frames": 0, "mismatches": 0, "segments": [], "regions": []}

    probe_start = max(0.0, min(start, float(segs[0]["start"])) - 1.0)
    probe_end = min(end, float(segs[-1]["end"])) + 1.0
    duration = max(1.0, probe_end - probe_start)

    w = int(regions_cfg["width"])
    h = int(regions_cfg["height"])
    regions: list[dict[str, Any]] = regions_cfg["regions"]
    ignore_speakers = set(regions_cfg.get("ignore_speakers", []))

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{probe_start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(clip),
        "-vf",
        f"fps={fps},scale={w}:{h}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    ]
    raw_bytes = subprocess.check_output(cmd)
    frame_size = w * h * 3
    n_frames = len(raw_bytes) // frame_size
    if n_frames == 0:
        raise RuntimeError("No video frames extracted; check --clip path and --start/--end range.")

    luma_series: dict[str, list[float]] = {}
    thresholds: dict[str, float] = {}
    region_stats: list[dict[str, Any]] = []
    for r in regions:
        spk = r["speaker"]
        vals = [_box_luma(raw_bytes, i, frame_size, w, r["box"]) for i in range(n_frames)]
        vmin, vmax = min(vals), max(vals)
        thr = vmin + (vmax - vmin) * threshold_ratio
        luma_series[spk] = vals
        thresholds[spk] = thr
        region_stats.append(
            {
                "speaker": spk,
                "label": r["label"],
                "box": list(r["box"]),
                "min_luma": round(vmin, 2),
                "max_luma": round(vmax, 2),
                "threshold": round(thr, 2),
            }
        )

    print(f"Frames: {n_frames} ({probe_start:.2f}s..{probe_start + n_frames / fps:.2f}s @ {fps}fps, {w}x{h})")
    for rs in region_stats:
        print(
            f"  Region[{rs['label']}] {rs['speaker']}: "
            f"luma {rs['min_luma']:.1f}..{rs['max_luma']:.1f} (thr={rs['threshold']:.1f})"
        )

    timeline: list[dict[str, Any]] = []
    if show_timeline:
        print("\n=== LIGHT TIMELINE ===")
        prev, t0 = None, probe_start
        for i in range(n_frames):
            t = probe_start + i / fps
            st = "".join(r["label"] if luma_series[r["speaker"]][i] > thresholds[r["speaker"]] else "-" for r in regions)
            if st != prev:
                if prev is not None:
                    print(f"  {t0:6.2f}-{t:6.2f} ({t - t0:4.1f}s): {prev}")
                    timeline.append({"start": round(t0, 2), "end": round(t, 2), "state": prev})
                prev, t0 = st, t
        if prev is not None:
            t_end = probe_start + n_frames / fps
            print(f"  {t0:6.2f}-{t_end:6.2f}: {prev}")
            timeline.append({"start": round(t0, 2), "end": round(t_end, 2), "state": prev})

    configured_speakers = {r["speaker"] for r in regions}
    print("\n=== SPEAKER CROSS-CHECK ===")
    mismatches = 0
    checked_segments: list[dict[str, Any]] = []
    for s in segs:
        st_s = float(s["start"])
        en_s = float(s["end"])
        i0 = max(0, int(round((st_s - probe_start) * fps)))
        i1 = min(n_frames - 1, int(round((en_s - probe_start) * fps)))
        if i1 < i0:
            i1 = i0
        tot = i1 - i0 + 1
        lit_counts = {
            r["speaker"]: sum(1 for i in range(i0, i1 + 1) if luma_series[r["speaker"]][i] > thresholds[r["speaker"]])
            for r in regions
        }

        spk = str(s.get("speaker", "")).strip()
        if spk in ignore_speakers or not spk:
            ok = True
            status = "INFO"
        elif spk in configured_speakers:
            ok = lit_counts[spk] > 0
            status = "OK" if ok else "MISMATCH"
        elif "," in spk:
            parts = [p.strip() for p in spk.split(",") if p.strip() in configured_speakers]
            ok = any(lit_counts[p] > 0 for p in parts) if parts else True
            status = "OK" if ok else "MISMATCH"
        else:
            # Unlisted speaker (e.g. off-screen staff / narrator)
            ok = True
            status = "INFO"

        if not ok:
            mismatches += 1
        flag = status if ok else "!!MISMATCH!!"
        counts_str = " ".join(f"{r['label']}:{lit_counts[r['speaker']]:2d}/{tot:2d}" for r in regions)
        txt = s.get("zh") or s.get("ja") or s.get("text", "")
        sid = str(s.get("id", ""))
        print(f"{sid:8s} {st_s:6.2f}-{en_s:6.2f} {spk:12s} {counts_str} {flag:12s} | {txt}")

        checked_segments.append(
            {
                "id": sid,
                "start": st_s,
                "end": en_s,
                "speaker": spk,
                "lit_counts": lit_counts,
                "total_frames": tot,
                "status": status,
                "ok": ok,
                "text": txt,
            }
        )

    print(f"\nTotal mismatches: {mismatches}")
    return {
        "frames": n_frames,
        "probe_start": round(probe_start, 3),
        "probe_end": round(probe_start + n_frames / fps, 3),
        "fps": fps,
        "regions": region_stats,
        "timeline": timeline,
        "mismatches": mismatches,
        "segments": checked_segments,
    }


def align_episode_words(
    episode_raw: Path,
    ep_start: float,
    ep_end: float,
    *,
    clip_segments: Path | None = None,
    anchors: list[str] | None = None,
    manual_offset: float | None = None,
) -> dict[str, Any]:
    """Calibrate clip-to-episode offset via anchors and map episode word-level timings onto the clip."""
    ep_segs = _load_segments_any(episode_raw)
    ep_map = {str(s["id"]): s for s in ep_segs if "id" in s}

    anchor_report: list[dict[str, Any]] = []
    offset = manual_offset
    if offset is None:
        if not clip_segments or not anchors:
            raise ValueError("Provide either --offset or both --clip-segments and at least one --anchor clip_id:ep_id.")
        clip_segs = _load_segments_any(clip_segments)
        clip_map = {str(s["id"]): s for s in clip_segs if "id" in s}
        diffs: list[float] = []
        print("=== OFFSET CALIBRATION ===")
        for pair in anchors:
            if ":" not in pair:
                raise ValueError(f"Anchor must be '<clip_id>:<episode_id>', got: {pair!r}")
            cid, eid = pair.split(":", 1)
            if cid not in clip_map or eid not in ep_map:
                raise KeyError(f"Anchor segment not found: {pair}")
            c_start = float(clip_map[cid]["start"])
            e_start = float(ep_map[eid]["start"])
            d = e_start - c_start
            diffs.append(d)
            anchor_report.append({"clip_id": cid, "episode_id": eid, "clip_start": c_start, "episode_start": e_start, "diff": round(d, 4)})
            print(f"  {cid} ({c_start:.3f}) vs {eid} ({e_start:.3f}) -> diff = {d:.3f}s")
        offset = sum(diffs) / len(diffs)
        spread = max(diffs) - min(diffs)
        print(f"  AVG OFFSET = {offset:.3f}s (spread={spread:.3f}s)\n")
        if spread > 0.25:
            print(f"  [WARN] Anchor spread {spread:.3f}s > 0.25s; double-check clip cuts or anchor IDs!\n")
    else:
        print(f"Using manual offset = {offset:.3f}s\n")

    print(f"=== MAPPED WORD-LEVEL TIMINGS (episode {ep_start:.1f}s..{ep_end:.1f}s) ===")
    mapped: list[dict[str, Any]] = []
    for s in ep_segs:
        s_start = float(s["start"])
        s_end = float(s["end"])
        if ep_start <= s_start <= ep_end:
            ks = round(s_start - offset, 3)
            ke = round(s_end - offset, 3)
            txt = s.get("ja") or s.get("text", "")
            print(f"\n[{s.get('id', '')}] {ks:6.2f}-{ke:6.2f} | {txt}")
            mapped_words: list[dict[str, Any]] = []
            for w in s.get("words") or []:
                wt = str(w.get("text") if w.get("text") is not None else w.get("word") or "")
                ws = round(float(w["start"]) - offset, 3)
                we = round(float(w["end"]) - offset, 3)
                mapped_words.append({"text": wt, "start": ws, "end": we})
            if mapped_words:
                w_str = " ".join(f"{w['text']}({w['start']:.2f}-{w['end']:.2f})" for w in mapped_words)
                print("  words:", w_str)
            mapped.append(
                {
                    "episode_id": str(s.get("id", "")),
                    "start": ks,
                    "end": ke,
                    "speaker": s.get("speaker", ""),
                    "text": txt,
                    "words": mapped_words,
                }
            )

    return {
        "offset": round(offset, 4),
        "anchors": anchor_report,
        "ep_start": ep_start,
        "ep_end": ep_end,
        "segments": mapped,
    }


def resync_session(
    session_dir: Path,
    media_path: Path,
    *,
    stage: str = "translation_work",
    reencode_audio: bool = False,
) -> dict[str, Any]:
    """Back up manual work files, re-extract audio/metadata, and resync ``session.toml`` fingerprints."""
    sess = session_dir.resolve()
    media = media_path.resolve()
    if not media.exists():
        raise FileNotFoundError(f"Media file not found: {media}")

    # 1. Mandatory backup before touching anything
    ts = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    bak_dir = sess / "review" / "backups" / ts
    bak_dir.mkdir(parents=True, exist_ok=True)
    backed_up: list[str] = []
    for rel in ("session.toml", "transcript/work/segments.toml", "translation/work/segments.toml"):
        src = sess / rel
        if src.exists():
            dst = bak_dir / rel.replace("/", "_")
            shutil.copy2(src, dst)
            backed_up.append(rel)
    print(f"[fansubkit-qa] Backed up {len(backed_up)} file(s) to: {bak_dir}")

    session_toml_path = sess / "session.toml"
    old_meta = tomllib.loads(session_toml_path.read_text(encoding="utf-8")) if session_toml_path.exists() else {}
    rajio_version = str(old_meta.get("rajio_version", "0.2.1"))
    session_id = str(old_meta.get("session_id", f"{ts}-resync"))
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    created_at = str(old_meta.get("created_at", now_iso))
    old_trans = old_meta.get("transcription", {})
    trans_provider = str(old_trans.get("provider", "openai"))
    trans_model = str(old_trans.get("model", "whisper-1"))
    trans_segmenter = str(old_trans.get("segmenter", "integrated"))

    # 2. Re-extract audio + ffprobe metadata.json
    audio_dir = sess / "audio"
    chunks_dir = audio_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    audio = audio_dir / "extracted.m4a"
    chunk0 = chunks_dir / "chunk-000.m4a"

    if reencode_audio:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(media), "-vn", "-c:a", "aac", "-b:a", "192k", str(audio)],
            check=True,
        )
    else:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(media), "-vn", "-c:a", "copy", str(audio)],
            check=False,
        )
        if proc.returncode != 0:
            print("[fansubkit-qa] Stream copy to .m4a failed; falling back to AAC 192k re-encode...")
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(media), "-vn", "-c:a", "aac", "-b:a", "192k", str(audio)],
                check=True,
            )
    shutil.copy2(audio, chunk0)

    meta_txt = subprocess.check_output(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_streams", "-show_format", str(media)],
        text=True,
        encoding="utf-8",
    )
    (audio_dir / "metadata.json").write_text(meta_txt, encoding="utf-8")
    dur = float(json.loads(meta_txt)["format"]["duration"])

    m_sha = _sha256_file(media)
    a_sha = _sha256_file(audio)
    a_size = audio.stat().st_size
    raw_seg = sess / "transcript" / "raw" / "segments.toml"
    work_seg = sess / "transcript" / "work" / "segments.toml"
    raw_sha = _sha256_file(raw_seg) if raw_seg.exists() else ""
    work_sha = _sha256_file(work_seg) if work_seg.exists() else ""
    media_esc = str(media).replace("\\", "\\\\")

    sep = "\\\\" if sys.platform == "win32" else "/"
    raw_rel = f"transcript{sep}raw{sep}segments.toml"
    work_rel = f"transcript{sep}work{sep}segments.toml"
    trans_rel = f"translation{sep}work{sep}segments.toml"
    ckpt_rel = f"transcript{sep}raw{sep}checkpoints"
    meta_rel = f"audio{sep}metadata.json"
    audio_rel = f"audio{sep}extracted.m4a"
    chunks_rel = f"audio{sep}chunks"
    chunk0_rel = f"audio{sep}chunks{sep}chunk-000.m4a"

    if stage == "translation_work":
        tw_block = (
            f"[stages.transcript_work]\n"
            f'status = "committed"\n'
            f'source_segments = "{raw_rel}"\n'
            f'segments = "{work_rel}"\n'
            f'started_at = "{created_at}"\n'
            f'segments_sha256 = "{work_sha}"\n'
            f'committed_at = "{now_iso}"\n'
            f'completed_at = "{now_iso}"\n\n'
            f"[stages.translation_work]\n"
            f'status = "waiting"\n'
            f'source_segments = "{work_rel}"\n'
            f'segments = "{trans_rel}"\n'
            f'started_at = "{now_iso}"'
        )
    else:
        tw_block = (
            f"[stages.transcript_work]\n"
            f'status = "waiting"\n'
            f'source_segments = "{raw_rel}"\n'
            f'segments = "{work_rel}"\n'
            f'started_at = "{now_iso}"\n\n'
            f"[stages.translation_work]\n"
            f'status = "pending"'
        )

    toml_txt = f'''rajio_version = "{rajio_version}"
session_id = "{session_id}"
created_at = "{created_at}"
updated_at = "{now_iso}"
current_stage = "{stage}"

[input]
description = "description.md"
media = "{media_esc}"
media_sha256 = "{m_sha}"

[stages.audio]
status = "done"
started_at = "{created_at}"
metadata = "{meta_rel}"
audio = "{audio_rel}"
audio_size = {a_size}
audio_sha256 = "{a_sha}"
duration = {dur:.2f}
media_sha256 = "{m_sha}"
strategy = "silence_or_time"
chunks_dir = "{chunks_rel}"
chunk_count = 1
completed_at = "{now_iso}"

[stages.audio.chunking]
strategy = "silence_or_time"
requested_target_seconds = 600
effective_target_seconds = 600
boundary_search_seconds = 90
silence_noise_db = -35
silence_duration_seconds = 0.4
max_seconds = 1350
max_bytes = 25165824

[[stages.audio.chunks]]
audio = "{chunk0_rel}"
start = 0
end = {dur:.2f}
size = {a_size}
sha256 = "{a_sha}"

[stages.transcript_raw]
status = "done"
started_at = "{created_at}"
input_audio = "{audio_rel}"
checkpoints_dir = "{ckpt_rel}"
input_count = 1
segments = "{raw_rel}"
segments_sha256 = "{raw_sha}"
completed_at = "{now_iso}"

{tw_block}

[stages.export]
status = "pending"

[transcription]
provider = "{trans_provider}"
model = "{trans_model}"
segmenter = "{trans_segmenter}"
'''
    session_toml_path.write_text(toml_txt, encoding="utf-8")
    print(f"[fansubkit-qa] Synced {sess.name}/session.toml -> stage={stage}, dur={dur:.2f}s, media_sha256={m_sha[:12]}...")
    return {
        "session": str(sess),
        "backup_dir": str(bak_dir),
        "stage": stage,
        "duration": round(dur, 2),
        "media_sha256": m_sha,
        "audio_sha256": a_sha,
    }


def _handle_lights(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    regions_cfg = load_regions_config(
        args.regions_config,
        args.region,
        width=args.width,
        height=args.height,
        extra_ignore_speakers=args.ignore_speaker,
    )
    report = verify_lights(
        args.clip,
        args.segments,
        regions_cfg,
        start=args.start,
        end=args.end,
        fps=args.fps,
        threshold_ratio=args.threshold_ratio,
        show_timeline=args.show_timeline,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Wrote QA report JSON: {args.json_out}")
    return 2 if report["mismatches"] > 0 else 0


def _handle_align(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    report = align_episode_words(
        args.episode_raw,
        args.ep_start,
        args.ep_end,
        clip_segments=args.clip_segments,
        anchors=args.anchor,
        manual_offset=args.offset,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nWrote alignment JSON: {args.json_out}")
    return 0


def _handle_resync(args: argparse.Namespace) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    resync_session(
        args.session,
        args.media,
        stage=args.stage,
        reencode_audio=args.reencode_audio,
    )
    return 0


def register_qa_subcommand(subparsers: argparse._SubParsersAction) -> None:
    """Register ``fansubkit qa {lights,align,resync}`` on the root CLI parser."""
    qa_parser = subparsers.add_parser(
        "qa",
        help="Multimodal QA & recovery tools (avatar light check, episode word alignment, session resync)",
    )
    qa_sub = qa_parser.add_subparsers(dest="qa_command", required=True)

    # 1. qa lights
    p_lights = qa_sub.add_parser(
        "lights",
        help="5 fps avatar/indicator brightness cross-check against subtitle speakers",
    )
    p_lights.add_argument("--clip", required=True, type=Path, help="Input video file path")
    p_lights.add_argument("--segments", required=True, type=Path, help="Segments file (.toml or .json)")
    p_lights.add_argument(
        "--regions-config",
        type=Path,
        default=None,
        help="JSON config defining probe width/height, speaker ROI boxes, and optional ignore_speakers",
    )
    p_lights.add_argument(
        "--region",
        action="append",
        default=[],
        help="Inline ROI region 'SPEAKER=x0,x1,y0,y1' (repeatable, alternative to --regions-config)",
    )
    p_lights.add_argument("--width", type=int, default=320, help="Probe frame width when not in JSON (default: 320)")
    p_lights.add_argument("--height", type=int, default=180, help="Probe frame height when not in JSON (default: 180)")
    p_lights.add_argument("--start", type=float, default=0.0, help="Start time in seconds")
    p_lights.add_argument("--end", type=float, default=1e9, help="End time in seconds")
    p_lights.add_argument("--fps", type=int, default=5, help="Sampling framerate (default: 5)")
    p_lights.add_argument(
        "--threshold-ratio",
        type=float,
        default=0.5,
        help="Adaptive brightness threshold ratio between min and max luma (default: 0.5)",
    )
    p_lights.add_argument(
        "--ignore-speaker",
        action="append",
        default=[],
        help="Speaker label without an on-screen indicator (repeatable)",
    )
    p_lights.add_argument("--show-timeline", action="store_true", help="Print frame-resolution light state timeline")
    p_lights.add_argument("--json-out", type=Path, default=None, help="Optional JSON report output path")
    p_lights.set_defaults(func=_handle_lights)

    # 2. qa align
    p_align = qa_sub.add_parser(
        "align",
        help="Align extended clip tail from episode word-level segments.toml via multi-anchor calibration",
    )
    p_align.add_argument("--episode-raw", required=True, type=Path, help="Episode transcript/raw/segments.toml (or .json)")
    p_align.add_argument("--clip-segments", type=Path, default=None, help="Clip segments.toml (or .json) for anchor calibration")
    p_align.add_argument(
        "--anchor",
        action="append",
        default=[],
        help="Anchor pair '<clip_id>:<episode_id>' (repeatable for multi-anchor offset averaging)",
    )
    p_align.add_argument("--offset", type=float, default=None, help="Manual offset override (episode_sec - clip_sec)")
    p_align.add_argument("--ep-start", type=float, required=True, help="Episode window start time in seconds")
    p_align.add_argument("--ep-end", type=float, required=True, help="Episode window end time in seconds")
    p_align.add_argument("--json-out", type=Path, default=None, help="Optional mapped timings JSON output path")
    p_align.set_defaults(func=_handle_align)

    # 3. qa resync
    p_resync = qa_sub.add_parser(
        "resync",
        help="Safely resync session.toml media fingerprint & audio metadata without losing manual edits",
    )
    p_resync.add_argument("--session", required=True, type=Path, help="Target session directory")
    p_resync.add_argument("--media", required=True, type=Path, help="Updated/extended clip media path")
    p_resync.add_argument(
        "--stage",
        choices=["transcript_work", "translation_work"],
        default="translation_work",
        help="Manual stage to restore after resync (default: translation_work)",
    )
    p_resync.add_argument(
        "--reencode-audio",
        action="store_true",
        help="Force AAC 192k re-encode instead of stream copy when extracting audio/extracted.m4a",
    )
    p_resync.set_defaults(func=_handle_resync)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fansubkit qa")
    root_sub = parser.add_subparsers(dest="command", required=True)
    register_qa_subcommand(root_sub)
    args = parser.parse_args(["qa", *(argv if argv is not None else [])])
    return int(args.func(args))
