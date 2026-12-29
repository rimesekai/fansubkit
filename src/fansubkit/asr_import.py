"""Convert word-level Whisper JSON into natural subtitle segments (SRT or rajio session).

Key features:
1. Natural segmentation from word-level timestamps using sentence-ending punctuation,
   breath pauses (>= 0.45 s), soft punctuation, and max character/duration caps.
2. Two output targets so users are never locked into a single downstream workflow:
   - ``--format srt``: writes clean ``.srt`` (plus optional speaker-labeled ``.txt``).
   - ``--format rajio``: writes ``transcript/raw/segments.toml`` (with ``[[segments.words]]``),
     ``transcript/work/segments.toml``, and updates ``session.toml`` (backing up existing work first).
3. Optional ``--diarize`` integration with ``fansubkit.diarize`` (or pre-computed ``--diarize-json``).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

END_PUNCT = ("。", "！", "？", "!", "?", "♪")
SOFT_PUNCT = ("、", ",", "…")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def toml_escape(s: str) -> str:
    return (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def fmt_num(val: float) -> str:
    s = f"{float(val):.3f}".rstrip("0").rstrip(".")
    return s if s else "0"


def fmt_ts(sec: float) -> str:
    total = int(max(0.0, sec))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def fmt_srt_time(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000)))
    h = ms_total // 3_600_000
    m = (ms_total % 3_600_000) // 60_000
    s = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _word_text(w: dict[str, Any]) -> str:
    return str(w.get("text") if w.get("text") is not None else w.get("word") or "").strip()


def _join_words(words: list[dict[str, Any]]) -> str:
    """Join CJK/Japanese and Latin tokens, preserving spaces only between adjacent ASCII words."""
    out = ""
    for w in words:
        t = _word_text(w)
        if not t:
            continue
        if out and re.match(r"^[A-Za-z0-9]", t) and re.search(r"[A-Za-z0-9]$", out):
            out += " " + t
        else:
            out += t
    return out.strip()


def normalize_whisper_payload(payload: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize Colab pipeline JSON, OpenAI verbose_json, or bare segment lists."""
    if isinstance(payload, list):
        return payload
    segments = list(payload.get("segments") or [])
    top_words = payload.get("words") or []
    # OpenAI verbose_json may carry top-level `words` without nesting them inside each segment
    if segments and top_words and not any(s.get("words") for s in segments):
        return [
            {
                "start": float(top_words[0]["start"]),
                "end": float(top_words[-1]["end"]),
                "text": str(payload.get("text") or ""),
                "words": top_words,
            }
        ]
    return segments


def split_into_natural_segments(
    raw_segments: list[dict[str, Any]],
    *,
    pause_threshold: float = 0.45,
    soft_pause_threshold: float = 0.25,
    max_chars: int = 26,
    max_duration: float = 6.5,
) -> list[dict[str, Any]]:
    """Split long Whisper VAD blocks into natural subtitle-length segments using word timestamps."""
    out: list[dict[str, Any]] = []

    def emit(buf_words: list[dict[str, Any]]) -> None:
        if not buf_words:
            return
        text = _join_words(buf_words)
        if not text:
            return
        start = float(buf_words[0]["start"])
        end = float(buf_words[-1]["end"])
        if end <= start:
            end = round(start + 0.05, 3)
        out.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "text": text,
                "words": [
                    {
                        "text": _word_text(w),
                        "start": round(float(w["start"]), 3),
                        "end": round(max(float(w["end"]), float(w["start"])), 3),
                    }
                    for w in buf_words
                    if _word_text(w)
                ],
            }
        )

    for seg in raw_segments:
        words = [w for w in (seg.get("words") or []) if _word_text(w)]
        if not words:
            txt = (seg.get("text") or "").strip()
            if txt:
                st = float(seg["start"])
                en = max(float(seg["end"]), st + 0.05)
                out.append({"start": round(st, 3), "end": round(en, 3), "text": txt, "words": []})
            continue

        buf: list[dict[str, Any]] = []
        buf_len = 0
        for i, w in enumerate(words):
            t = _word_text(w)
            buf.append(w)
            buf_len += len(t)
            nxt = words[i + 1] if i + 1 < len(words) else None
            gap = (float(nxt["start"]) - float(w["end"])) if nxt else 999.0
            dur = float(w["end"]) - float(buf[0]["start"])

            should_split = False
            if nxt is None:
                should_split = True
            elif t.endswith(END_PUNCT):
                should_split = True
            elif gap >= pause_threshold:
                should_split = True
            elif (buf_len >= 12 and t.endswith(SOFT_PUNCT)) or (buf_len >= 14 and gap >= soft_pause_threshold):
                should_split = True
            elif buf_len >= max_chars or dur >= max_duration:
                should_split = True

            if should_split:
                emit(buf)
                buf = []
                buf_len = 0

    cleaned: list[dict[str, Any]] = []
    prev_end = 0.0
    for seg in out:
        st = max(seg["start"], prev_end)
        en = max(seg["end"], round(st + 0.04, 3))
        w_clean = []
        w_prev = st
        for w in seg["words"]:
            ws = min(max(w["start"], w_prev), en)
            we = min(max(w["end"], ws), en)
            w_clean.append({"text": w["text"], "start": round(ws, 3), "end": round(we, 3)})
            w_prev = we
        cleaned.append(
            {
                "id": f"1-s{len(cleaned) + 1}",
                "start": round(st, 3),
                "end": round(en, 3),
                "text": seg["text"],
                "words": w_clean,
            }
        )
        prev_end = en
    return cleaned


def build_srt(
    segments: list[dict[str, Any]],
    speaker_map: dict[str, str] | None = None,
    *,
    include_speaker: bool = False,
) -> str:
    """Render natural segments into standard SubRip (``.srt``) text."""
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        sid = str(seg.get("id", idx))
        text = str(seg["text"]).strip()
        if include_speaker and speaker_map and speaker_map.get(sid):
            text = f"[{speaker_map[sid]}] {text}"
        blocks.append(f"{idx}\n{fmt_srt_time(seg['start'])} --> {fmt_srt_time(seg['end'])}\n{text}\n")
    return "\n".join(blocks)


def build_readable_txt(
    segments: list[dict[str, Any]],
    speaker_map: dict[str, str] | None = None,
    uncertain_map: dict[str, bool] | None = None,
) -> str:
    """Render a compact timestamped transcript for quick browsing and clip selection."""
    lines: list[str] = []
    for seg in segments:
        sid = str(seg["id"])
        spk = (speaker_map or {}).get(sid, "")
        flag = "?" if (uncertain_map or {}).get(sid) else ""
        prefix = f"[{fmt_ts(seg['start'])}] ({sid})"
        if spk:
            lines.append(f"{prefix} {spk}{flag}: {seg['text']}")
        else:
            lines.append(f"{prefix} {seg['text']}")
    return "\n".join(lines) + ("\n" if lines else "")


def build_raw_toml(segments: list[dict[str, Any]], speaker_map: dict[str, str], generated_at: str) -> str:
    lines = [
        "version = 1",
        "",
        "[source]",
        'kind = "transcript"',
        f'generated_at = "{generated_at}"',
        "",
    ]
    for seg in segments:
        sid = str(seg["id"])
        spk = speaker_map.get(sid, "speaker_0")
        lines.append("[[segments]]")
        lines.append(f'id = "{toml_escape(sid)}"')
        lines.append(f"start = {fmt_num(seg['start'])}")
        lines.append(f"end = {fmt_num(seg['end'])}")
        lines.append(f'speaker = "{toml_escape(spk)}"')
        lines.append(f'ja = "{toml_escape(seg["text"])}"')
        lines.append("")
        for w in seg.get("words") or []:
            w_text = _word_text(w)
            if not w_text:
                continue
            lines.append("[[segments.words]]")
            lines.append(f'text = "{toml_escape(w_text)}"')
            lines.append(f"start = {fmt_num(w['start'])}")
            lines.append(f"end = {fmt_num(w['end'])}")
            lines.append(f'speaker = "{toml_escape(spk)}"')
            lines.append('type = "word"')
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_work_toml(segments: list[dict[str, Any]], speaker_map: dict[str, str], generated_at: str) -> str:
    lines = [
        "version = 1",
        "",
        "[source]",
        'kind = "transcript"',
        f'generated_at = "{generated_at}"',
        "",
    ]
    for seg in segments:
        sid = str(seg["id"])
        spk = speaker_map.get(sid, "speaker_0")
        lines.append("[[segments]]")
        lines.append(f'id = "{toml_escape(sid)}"')
        lines.append(f"start = {fmt_num(seg['start'])}")
        lines.append(f"end = {fmt_num(seg['end'])}")
        lines.append(f'speaker = "{toml_escape(spk)}"')
        lines.append(f'ja = "{toml_escape(seg["text"])}"')
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def update_session_toml(session_dir: Path, raw_toml_path: Path, generated_at: str) -> None:
    session_toml = session_dir / "session.toml"
    if not session_toml.exists():
        raise FileNotFoundError(
            f"session.toml not found in {session_dir}. Initialize the rajio session first or use --format srt."
        )
    data = tomllib.loads(session_toml.read_text(encoding="utf-8"))
    raw_sha = sha256_file(raw_toml_path)
    audio_stage = data.get("stages", {}).get("audio", {})
    input_audio = str(audio_stage.get("audio", "audio/extracted.m4a"))
    chunk_count = int(audio_stage.get("chunk_count", 1))

    raw_text = session_toml.read_text(encoding="utf-8")
    raw_text = re.sub(r'^updated_at\s*=\s*"[^"]*"', f'updated_at = "{generated_at}"', raw_text, flags=re.M)
    raw_text = re.sub(r'^current_stage\s*=\s*"[^"]*"', 'current_stage = "transcript_work"', raw_text, flags=re.M)

    marker = "[stages.transcript_raw]"
    idx = raw_text.find(marker)
    prefix = raw_text[:idx].rstrip() if idx != -1 else raw_text.rstrip()

    sep = "\\\\" if "\\" in input_audio else "/"
    raw_rel = f"transcript{sep}raw{sep}segments.toml"
    work_rel = f"transcript{sep}work{sep}segments.toml"
    ckpt_rel = f"transcript{sep}raw{sep}checkpoints"

    tail = f"""
[stages.transcript_raw]
status = "done"
started_at = "{generated_at}"
input_audio = "{toml_escape(input_audio)}"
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
    session_toml.write_text(prefix + "\n" + tail, encoding="utf-8")


def backup_existing_transcript(session_dir: Path) -> Path | None:
    t_dir = session_dir / "transcript"
    if not (t_dir / "raw" / "segments.toml").exists() and not (t_dir / "work" / "segments.toml").exists():
        return None
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak_dir = session_dir / "review" / f"backup-before-import-{ts}"
    bak_dir.mkdir(parents=True, exist_ok=True)
    for rel in (
        "session.toml",
        "transcript/raw/segments.toml",
        "transcript/work/segments.toml",
        "translation/work/segments.toml",
    ):
        src = session_dir / rel
        if src.exists():
            dst = bak_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    print(f"[fansubkit-import] Backed up existing transcript/session to {bak_dir.name}")
    return bak_dir


def _attach_diarization(
    segments: list[dict[str, Any]],
    *,
    diarize: bool,
    diarize_json: Path | None,
    vocals: Path | None,
    speakers: str | None,
    num_speakers: int | None,
    model_path: Path | None,
    download_model: bool,
    default_speaker: str,
    save_diarize_path: Path | None = None,
) -> tuple[dict[str, str], dict[str, bool], dict[str, int]]:
    speaker_map: dict[str, str] = {}
    uncertain_map: dict[str, bool] = {}
    counts: dict[str, int] = {}

    diarize_entries: list[dict[str, Any]] | None = None
    if diarize_json is not None:
        data = json.loads(diarize_json.read_text(encoding="utf-8"))
        diarize_entries = data["segments"] if isinstance(data, dict) and "segments" in data else data
    elif diarize:
        if vocals is None:
            raise ValueError("--diarize requires --vocals <audio_path>.")
        from fansubkit.diarize import diarize_file

        print(f"[fansubkit-import] Running WeSpeaker diarization on {vocals.name}...")
        diarize_entries, meta = diarize_file(
            vocals,
            segments,
            model_path=model_path,
            speakers=speakers,
            num_speakers=num_speakers,
            download_model=download_model,
        )
        if save_diarize_path is not None:
            save_diarize_path.parent.mkdir(parents=True, exist_ok=True)
            save_diarize_path.write_text(
                json.dumps({"meta": meta, "segments": diarize_entries}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    if diarize_entries is not None:
        for idx, entry in enumerate(diarize_entries):
            sid = str(entry.get("id") or (segments[idx]["id"] if idx < len(segments) else f"1-s{idx + 1}"))
            spk = str(entry.get("speaker") or default_speaker)
            unc = bool(entry.get("uncertain", False))
            speaker_map[sid] = spk
            uncertain_map[sid] = unc
            counts[spk] = counts.get(spk, 0) + 1
    else:
        for seg in segments:
            sid = str(seg["id"])
            speaker_map[sid] = default_speaker
            uncertain_map[sid] = False
            if default_speaker:
                counts[default_speaker] = counts.get(default_speaker, 0) + 1

    return speaker_map, uncertain_map, counts


def add_import_args(parser: argparse.ArgumentParser) -> None:
    """Register CLI arguments for ``fansubkit asr import``."""
    parser.add_argument(
        "--transcript",
        required=True,
        type=Path,
        help="Input Whisper JSON (Colab *_transcript.json or OpenAI verbose_json)",
    )
    parser.add_argument(
        "--format",
        choices=["srt", "rajio"],
        default="srt",
        help="Output target format: 'srt' (standalone SRT + optional TXT) or 'rajio' (session TOML files)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output .srt path (for --format srt; defaults to <transcript_stem>.srt)",
    )
    parser.add_argument(
        "--txt-out",
        type=Path,
        default=None,
        help="Optional speaker-labeled readable .txt path (for --format srt)",
    )
    parser.add_argument(
        "--include-speaker-in-srt",
        action="store_true",
        help="Prefix '[SPEAKER] ' on each SRT subtitle line when diarization is attached",
    )
    parser.add_argument(
        "--session",
        type=Path,
        default=None,
        help="Target rajio session directory (required for --format rajio)",
    )
    parser.add_argument(
        "--vocals",
        type=Path,
        default=None,
        help="Clean vocals audio path (required when --diarize is enabled; optionally archived into rajio session)",
    )
    parser.add_argument(
        "--diarize",
        action="store_true",
        help="Run WeSpeaker ONNX diarization via fansubkit.diarize and attach speaker IDs",
    )
    parser.add_argument(
        "--diarize-json",
        type=Path,
        default=None,
        help="Attach pre-computed speaker labels from an existing diarize.py JSON output",
    )
    parser.add_argument(
        "--speakers",
        default=None,
        help="Comma-separated speaker labels passed to --diarize (e.g. 'SPEAKER_A,SPEAKER_B')",
    )
    parser.add_argument(
        "--num-speakers",
        type=int,
        default=None,
        help="Number of speakers passed to --diarize",
    )
    parser.add_argument(
        "--model-path",
        type=Path,
        default=None,
        help="WeSpeaker ONNX model path when using --diarize",
    )
    parser.add_argument(
        "--download-model",
        action="store_true",
        help="Auto-download WeSpeaker ONNX model if missing when using --diarize",
    )
    parser.add_argument(
        "--default-speaker",
        default=None,
        help="Fallback speaker label when diarization is not used (default: 'speaker_0' for rajio, '' for srt)",
    )
    parser.add_argument("--pause-threshold", type=float, default=0.45, help="Breath pause split threshold in seconds")
    parser.add_argument("--max-chars", type=int, default=26, help="Soft max characters per subtitle segment")
    parser.add_argument("--max-duration", type=float, default=6.5, help="Max segment duration in seconds")


def run_from_args(args: argparse.Namespace) -> None:
    payload = json.loads(args.transcript.read_text(encoding="utf-8"))
    raw_segments = normalize_whisper_payload(payload)
    segments = split_into_natural_segments(
        raw_segments,
        pause_threshold=args.pause_threshold,
        max_chars=args.max_chars,
        max_duration=args.max_duration,
    )
    print(f"[fansubkit-import] {args.transcript.name}: {len(raw_segments)} raw blocks -> {len(segments)} natural segments")

    default_spk = args.default_speaker if args.default_speaker is not None else ("speaker_0" if args.format == "rajio" else "")

    if args.format == "srt":
        out_srt = args.out or args.transcript.with_suffix(".srt")
        out_srt.parent.mkdir(parents=True, exist_ok=True)
        save_diarize = out_srt.with_suffix(".diarize.json") if args.diarize else None
        speaker_map, uncertain_map, counts = _attach_diarization(
            segments,
            diarize=args.diarize,
            diarize_json=args.diarize_json,
            vocals=args.vocals,
            speakers=args.speakers,
            num_speakers=args.num_speakers,
            model_path=args.model_path,
            download_model=args.download_model,
            default_speaker=default_spk,
            save_diarize_path=save_diarize,
        )
        srt_text = build_srt(segments, speaker_map, include_speaker=args.include_speaker_in_srt)
        out_srt.write_text(srt_text, encoding="utf-8")
        print(f"[fansubkit-import] Wrote SRT: {out_srt}")

        txt_out = args.txt_out
        if txt_out is None and (args.diarize or args.diarize_json):
            txt_out = out_srt.with_suffix(".txt")
        if txt_out is not None:
            txt_out.parent.mkdir(parents=True, exist_ok=True)
            txt_out.write_text(build_readable_txt(segments, speaker_map, uncertain_map), encoding="utf-8")
            print(f"[fansubkit-import] Wrote readable transcript: {txt_out}")
        if counts:
            unc_count = sum(1 for v in uncertain_map.values() if v)
            print(f"[fansubkit-import] Speakers={counts} | uncertain={unc_count}/{len(segments)}")
        return

    # --format rajio
    if args.session is None:
        raise ValueError("--format rajio requires --session <session_dir>.")
    session_dir = args.session.resolve()
    backup_existing_transcript(session_dir)

    asr_archive_dir = session_dir / "asr_artifacts"
    asr_archive_dir.mkdir(parents=True, exist_ok=True)
    if args.transcript.resolve().parent != asr_archive_dir:
        shutil.copy2(args.transcript, asr_archive_dir / args.transcript.name)
    if args.vocals is not None and args.vocals.exists() and args.vocals.resolve().parent != asr_archive_dir:
        shutil.copy2(args.vocals, asr_archive_dir / args.vocals.name)

    review_dir = session_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    split_json = review_dir / "asr_split_segments.json"
    split_json.write_text(json.dumps({"segments": segments}, ensure_ascii=False, indent=2), encoding="utf-8")

    speaker_map, uncertain_map, counts = _attach_diarization(
        segments,
        diarize=args.diarize,
        diarize_json=args.diarize_json,
        vocals=args.vocals,
        speakers=args.speakers,
        num_speakers=args.num_speakers,
        model_path=args.model_path,
        download_model=args.download_model,
        default_speaker=default_spk,
        save_diarize_path=review_dir / "diarize.json",
    )

    generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    raw_dir = session_dir / "transcript" / "raw"
    (raw_dir / "checkpoints").mkdir(parents=True, exist_ok=True)
    work_dir = session_dir / "transcript" / "work"
    (work_dir / "suggested-patches").mkdir(parents=True, exist_ok=True)

    raw_toml_path = raw_dir / "segments.toml"
    work_toml_path = work_dir / "segments.toml"
    raw_toml_path.write_text(build_raw_toml(segments, speaker_map, generated_at), encoding="utf-8")
    work_toml_path.write_text(build_work_toml(segments, speaker_map, generated_at), encoding="utf-8")

    update_session_toml(session_dir, raw_toml_path, generated_at)

    readable_path = review_dir / "asr_transcript.txt"
    readable_path.write_text(build_readable_txt(segments, speaker_map, uncertain_map), encoding="utf-8")

    unc_count = sum(1 for v in uncertain_map.values() if v)
    print(f"[fansubkit-import] {session_dir.name} DONE | speakers={counts} | uncertain={unc_count}/{len(segments)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Convert word-level Whisper JSON to SRT or a rajio session.")
    add_import_args(parser)
    args = parser.parse_args(argv)
    run_from_args(args)


if __name__ == "__main__":
    main()
