"""Tests for ASR word-level import (SRT & rajio TOML), Colab notebook syntax, and QA tools."""

from __future__ import annotations

import ast
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

from fansubkit.asr_import import (
    normalize_whisper_payload,
    split_into_natural_segments,
)
from fansubkit.cli import main as cli_main
from fansubkit.qa import (
    align_episode_words,
    load_regions_config,
    resync_session,
    verify_lights,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sample_whisper_payload() -> dict[str, Any]:
    return {
        "job": "demo_ep",
        "segments": [
            {
                "start": 0.0,
                "end": 4.2,
                "text": "こんばんは！今日はHello worldのテストです。",
                "words": [
                    {"text": "こんばんは！", "start": 0.1, "end": 0.8},
                    {"text": "今日は", "start": 1.0, "end": 1.4},
                    {"text": "Hello", "start": 1.45, "end": 1.8},
                    {"text": "world", "start": 1.82, "end": 2.15},
                    {"text": "のテストです。", "start": 2.18, "end": 2.9},
                    # Breath pause >= 0.45s before next clause
                    {"text": "よろしくね", "start": 3.5, "end": 4.1},
                ],
            }
        ],
    }


def _seed_rajio_session(session_dir: Path, media_path: Path) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "audio" / "chunks").mkdir(parents=True, exist_ok=True)
    (session_dir / "transcript" / "raw").mkdir(parents=True, exist_ok=True)
    (session_dir / "transcript" / "work").mkdir(parents=True, exist_ok=True)
    (session_dir / "translation" / "work").mkdir(parents=True, exist_ok=True)

    (session_dir / "transcript" / "raw" / "segments.toml").write_text(
        'version = 1\n\n[[segments]]\nid = "1-s1"\nstart = 0.0\nend = 1.0\nspeaker = "HostA"\nja = "元の文"\n',
        encoding="utf-8",
    )
    (session_dir / "transcript" / "work" / "segments.toml").write_text(
        'version = 1\n\n[[segments]]\nid = "1-s1"\nstart = 0.0\nend = 1.0\nspeaker = "HostA"\nja = "手修正済み"\n',
        encoding="utf-8",
    )
    (session_dir / "translation" / "work" / "segments.toml").write_text(
        'version = 1\n\n[[segments]]\nid = "1-s1"\nstart = 0.0\nend = 1.0\nspeaker = "HostA"\nja = "手修正済み"\nzh = "手工精校译文"\n',
        encoding="utf-8",
    )
    media_esc = str(media_path).replace("\\", "\\\\")
    (session_dir / "session.toml").write_text(
        f'rajio_version = "0.2.1"\n'
        f'session_id = "test-session-01"\n'
        f'created_at = "2026-01-01T00:00:00Z"\n'
        f'updated_at = "2026-01-01T00:00:00Z"\n'
        f'current_stage = "audio"\n\n'
        f'[input]\ndescription = "description.md"\nmedia = "{media_esc}"\nmedia_sha256 = "oldsha"\n\n'
        f'[stages.audio]\nstatus = "done"\naudio = "audio/extracted.m4a"\nchunk_count = 1\n',
        encoding="utf-8",
    )


def test_normalize_and_split_natural_segments() -> None:
    # OpenAI verbose_json with top-level words
    openai_payload = {
        "text": "Hello world",
        "segments": [{"start": 0.0, "end": 1.0, "text": "Hello world"}],
        "words": [
            {"word": "Hello", "start": 0.1, "end": 0.4},
            {"word": "world", "start": 0.5, "end": 0.9},
        ],
    }
    norm = normalize_whisper_payload(openai_payload)
    assert len(norm) == 1 and len(norm[0]["words"]) == 2

    segs = split_into_natural_segments(_sample_whisper_payload()["segments"])
    # Expect 3 natural segments: "こんばんは！" (end punct), "今日はHello worldのテストです。" (end punct), "よろしくね" (pause)
    assert [s["text"] for s in segs] == [
        "こんばんは！",
        "今日はHello worldのテストです。",
        "よろしくね",
    ]
    assert [s["id"] for s in segs] == ["1-s1", "1-s2", "1-s3"]
    # Monotonic non-overlapping timestamps
    for prev, nxt in zip(segs, segs[1:]):
        assert prev["end"] <= nxt["start"]


def test_asr_import_format_srt_via_cli(tmp_path: Path) -> None:
    tr_path = tmp_path / "ep_transcript.json"
    tr_path.write_text(json.dumps(_sample_whisper_payload(), ensure_ascii=False), encoding="utf-8")

    dia_path = tmp_path / "diarize.json"
    dia_path.write_text(
        json.dumps(
            {
                "segments": [
                    {"id": "1-s1", "speaker": "HostA", "uncertain": False},
                    {"id": "1-s2", "speaker": "HostB", "uncertain": True},
                    {"id": "1-s3", "speaker": "HostA", "uncertain": False},
                ]
            }
        ),
        encoding="utf-8",
    )
    out_srt = tmp_path / "out.srt"
    out_txt = tmp_path / "out.txt"

    rc = cli_main(
        [
            "asr",
            "import",
            "--transcript",
            str(tr_path),
            "--format",
            "srt",
            "--diarize-json",
            str(dia_path),
            "--include-speaker-in-srt",
            "--out",
            str(out_srt),
            "--txt-out",
            str(out_txt),
        ]
    )
    assert rc == 0
    srt_txt = out_srt.read_text(encoding="utf-8")
    assert "[HostA] こんばんは！" in srt_txt
    assert "[HostB] 今日はHello worldのテストです。" in srt_txt
    assert "00:00:00,100 --> 00:00:00,800" in srt_txt

    readable = out_txt.read_text(encoding="utf-8")
    assert "HostB?:" in readable


def test_asr_import_format_rajio_toml_validity(tmp_path: Path) -> None:
    media = tmp_path / "ep.mp4"
    media.write_bytes(b"fake-media")
    sess = tmp_path / "session_ep"
    _seed_rajio_session(sess, media)

    tr_path = tmp_path / "ep_transcript.json"
    tr_path.write_text(json.dumps(_sample_whisper_payload(), ensure_ascii=False), encoding="utf-8")

    rc = cli_main(
        [
            "asr",
            "import",
            "--transcript",
            str(tr_path),
            "--format",
            "rajio",
            "--session",
            str(sess),
        ]
    )
    assert rc == 0

    raw_toml = sess / "transcript" / "raw" / "segments.toml"
    work_toml = sess / "transcript" / "work" / "segments.toml"
    raw_data = tomllib.loads(raw_toml.read_text(encoding="utf-8"))
    work_data = tomllib.loads(work_toml.read_text(encoding="utf-8"))

    assert raw_data["version"] == 1
    assert len(raw_data["segments"]) == 3
    assert len(work_data["segments"]) == 3
    # Verify [[segments.words]] exists and is valid
    assert len(raw_data["segments"][1]["words"]) == 4
    assert raw_data["segments"][1]["words"][1]["text"] == "Hello"
    assert raw_data["segments"][1]["words"][1]["type"] == "word"
    assert "words" not in work_data["segments"][0]

    # Verify session.toml was updated with matching SHA256 and backup was created
    sess_meta = tomllib.loads((sess / "session.toml").read_text(encoding="utf-8"))
    assert sess_meta["current_stage"] == "transcript_work"
    expected_sha = hashlib.sha256(raw_toml.read_bytes()).hexdigest()
    assert sess_meta["stages"]["transcript_raw"]["segments_sha256"] == expected_sha
    backups = list((sess / "review").glob("backup-before-import-*"))
    assert len(backups) == 1


def test_colab_notebook_json_and_python_ast_valid() -> None:
    nb_path = REPO_ROOT / "notebooks" / "colab_asr.ipynb"
    assert nb_path.is_file()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb.get("nbformat", 0) >= 4
    cells = nb.get("cells", [])
    assert len(cells) >= 4

    code_cells = [c for c in cells if c.get("cell_type") == "code"]
    assert len(code_cells) >= 4
    for idx, cell in enumerate(code_cells):
        src = "".join(cell.get("source", []))
        # Strip IPython shell (!) and line magic (%) statements before Python AST parsing
        cleaned_lines = [
            line if not line.lstrip().startswith(("!", "%")) else "pass"
            for line in src.splitlines()
        ]
        try:
            ast.parse("\n".join(cleaned_lines))
        except SyntaxError as exc:
            pytest.fail(f"SyntaxError in colab_asr.ipynb code cell #{idx}: {exc}")


def test_qa_regions_config_parsing(tmp_path: Path) -> None:
    cfg_list = tmp_path / "regions_list.json"
    cfg_list.write_text(
        json.dumps(
            {
                "width": 320,
                "height": 180,
                "ignore_speakers": ["Staff"],
                "regions": [
                    {"speaker": "HostA", "label": "A", "box": [10, 50, 20, 60]},
                    {"speaker": "HostB", "box": "200,260,20,60"},
                ],
            }
        ),
        encoding="utf-8",
    )
    parsed = load_regions_config(cfg_list, ["Guest=100,140,80,120"], extra_ignore_speakers=["Narration"])
    assert parsed["width"] == 320 and parsed["height"] == 180
    assert [r["speaker"] for r in parsed["regions"]] == ["HostA", "HostB", "Guest"]
    assert parsed["regions"][1]["box"] == (200, 260, 20, 60)
    assert parsed["ignore_speakers"] == ["Narration", "Staff"]

    # Dict-style regions JSON
    cfg_dict = tmp_path / "regions_dict.json"
    cfg_dict.write_text(json.dumps({"regions": {"A": [0, 10, 0, 10]}}), encoding="utf-8")
    parsed2 = load_regions_config(cfg_dict, None)
    assert parsed2["regions"][0]["box"] == (0, 10, 0, 10)

    # Validation errors
    with pytest.raises(ValueError, match="No ROI regions"):
        load_regions_config(None, [])
    with pytest.raises(ValueError, match="exceeds probe frame"):
        load_regions_config(None, ["A=0,400,0,50"], width=320, height=180)
    with pytest.raises(ValueError, match="Invalid ROI box"):
        load_regions_config(None, ["A=50,40,0,50"])


def test_qa_verify_lights_synthetic_frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify brightness-threshold speaker cross-check with synthetic 4x2 RGB24 frames."""
    w, h, fps = 4, 2, 5
    # 20 frames (0.0s .. 4.0s):
    # - frames 0..9 (0..2s): left half (x=0..2) bright (240), right half (x=2..4) dark (20) -> HostA lit
    # - frames 10..19 (2..4s): left half dark (20), right half bright (240) -> HostB lit
    buf = bytearray()
    for fi in range(20):
        left_val, right_val = (240, 20) if fi < 10 else (20, 240)
        for _y in range(h):
            for x in range(w):
                v = left_val if x < 2 else right_val
                buf.extend((v, v, v))

    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: bytes(buf))

    segs_path = tmp_path / "segs.json"
    segs_path.write_text(
        json.dumps(
            {
                "segments": [
                    {"id": "1-s1", "start": 0.2, "end": 1.4, "speaker": "HostA", "zh": "HostA发言"},
                    {"id": "1-s2", "start": 2.2, "end": 3.4, "speaker": "HostB", "zh": "HostB发言"},
                    {"id": "1-s3", "start": 2.5, "end": 3.0, "speaker": "Staff", "zh": "画外音"},
                ]
            }
        ),
        encoding="utf-8",
    )
    regions_cfg = load_regions_config(
        None,
        ["HostA=0,2,0,2", "HostB=2,4,0,2"],
        width=w,
        height=h,
        extra_ignore_speakers=["Staff"],
    )
    report = verify_lights(tmp_path / "dummy.mp4", segs_path, regions_cfg, start=0.0, end=4.0, fps=fps, show_timeline=True)
    assert report["mismatches"] == 0
    assert len(report["timeline"]) >= 2

    # Swap speaker on segment 1 to force a mismatch and verify CLI returns exit code 2
    bad_segs = tmp_path / "bad_segs.json"
    bad_segs.write_text(
        json.dumps({"segments": [{"id": "1-s1", "start": 0.2, "end": 1.4, "speaker": "HostB", "zh": "标错了"}]}),
        encoding="utf-8",
    )
    rc = cli_main(
        [
            "qa",
            "lights",
            "--clip",
            str(tmp_path / "dummy.mp4"),
            "--segments",
            str(bad_segs),
            "--width",
            str(w),
            "--height",
            str(h),
            "--region",
            "HostA=0,2,0,2",
            "--region",
            "HostB=2,4,0,2",
            "--start",
            "0",
            "--end",
            "4",
        ]
    )
    assert rc == 2


def test_qa_multi_anchor_align_and_cli(tmp_path: Path) -> None:
    ep_raw = tmp_path / "ep_raw.toml"
    ep_raw.write_text(
        """version = 1

[[segments]]
id = "1-s10"
start = 100.0
end = 102.0
speaker = "HostA"
ja = "アンカー1"

[[segments]]
id = "1-s11"
start = 105.0
end = 107.0
speaker = "HostB"
ja = "アンカー2"

[[segments]]
id = "1-s12"
start = 110.2
end = 113.0
speaker = "HostA"
ja = "延長部分です"

[[segments.words]]
text = "延長"
start = 110.2
end = 111.0
speaker = "HostA"
type = "word"

[[segments.words]]
text = "部分です"
start = 111.1
end = 113.0
speaker = "HostA"
type = "word"
""",
        encoding="utf-8",
    )
    clip_segs = tmp_path / "clip.toml"
    clip_segs.write_text(
        """version = 1

[[segments]]
id = "1-s1"
start = 10.0
end = 12.0
speaker = "HostA"
ja = "アンカー1"

[[segments]]
id = "1-s2"
start = 14.98
end = 17.0
speaker = "HostB"
ja = "アンカー2"
""",
        encoding="utf-8",
    )

    out_json = tmp_path / "aligned.json"
    rc = cli_main(
        [
            "qa",
            "align",
            "--episode-raw",
            str(ep_raw),
            "--clip-segments",
            str(clip_segs),
            "--anchor",
            "1-s1:1-s10",
            "--anchor",
            "1-s2:1-s11",
            "--ep-start",
            "109.0",
            "--ep-end",
            "115.0",
            "--json-out",
            str(out_json),
        ]
    )
    assert rc == 0
    res = json.loads(out_json.read_text(encoding="utf-8"))
    # Anchor diffs: 90.00 and 90.02 -> average = 90.01
    assert abs(res["offset"] - 90.01) < 1e-4
    assert len(res["anchors"]) == 2
    assert len(res["segments"]) == 1
    seg = res["segments"][0]
    assert seg["episode_id"] == "1-s12"
    assert abs(seg["start"] - (110.2 - 90.01)) < 0.002
    assert len(seg["words"]) == 2
    assert seg["words"][0]["text"] == "延長"

    # Also test manual offset mode
    manual = align_episode_words(ep_raw, 109.0, 115.0, manual_offset=90.0)
    assert manual["offset"] == 90.0
    assert manual["segments"][0]["start"] == 20.2


def test_qa_resync_backup_first_on_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Backups MUST be written before ffmpeg/ffprobe runs, protecting manual work even on failure."""
    media = tmp_path / "extended.mp4"
    media.write_bytes(b"new-extended-clip-bytes")
    sess = tmp_path / "clip_sess"
    _seed_rajio_session(sess, media)

    orig_trans = (sess / "translation" / "work" / "segments.toml").read_text(encoding="utf-8")

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("simulated ffmpeg crash")

    monkeypatch.setattr(subprocess, "run", _boom)

    with pytest.raises(RuntimeError, match="simulated ffmpeg crash"):
        resync_session(sess, media, stage="translation_work")

    # Verify backup directory exists and preserves all 3 critical files
    bak_dirs = list((sess / "review" / "backups").iterdir())
    assert len(bak_dirs) == 1
    bak = bak_dirs[0]
    assert (bak / "session.toml").is_file()
    assert (bak / "transcript_work_segments.toml").is_file()
    assert (bak / "translation_work_segments.toml").read_text(encoding="utf-8") == orig_trans


def test_qa_resync_full_synthetic_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """End-to-end resync verifies valid TOML, updated media_sha256, and preserved manual work."""
    media = tmp_path / "extended.mp4"
    sess = tmp_path / "clip_sess"

    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=160x90:d=1.0:r=10",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=mono",
                "-t",
                "1.0",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-c:a",
                "aac",
                str(media),
            ],
            check=True,
            timeout=60,
        )
    else:
        media.write_bytes(b"synthetic-mp4-bytes")

        def _fake_run(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
            Path(cmd[-1]).write_bytes(b"fake-m4a-audio")
            return subprocess.CompletedProcess(cmd, 0)

        monkeypatch.setattr(subprocess, "run", _fake_run)
        monkeypatch.setattr(
            subprocess,
            "check_output",
            lambda *_a, **_kw: json.dumps({"format": {"duration": "1.25"}, "streams": []}),
        )

    _seed_rajio_session(sess, media)
    rc = cli_main(["qa", "resync", "--session", str(sess), "--media", str(media), "--stage", "translation_work"])
    assert rc == 0

    synced = tomllib.loads((sess / "session.toml").read_text(encoding="utf-8"))
    expected_sha = hashlib.sha256(media.read_bytes()).hexdigest()
    assert synced["current_stage"] == "translation_work"
    assert synced["input"]["media_sha256"] == expected_sha
    assert synced["stages"]["audio"]["media_sha256"] == expected_sha
    assert synced["stages"]["transcript_work"]["status"] == "committed"
    assert synced["stages"]["translation_work"]["status"] == "waiting"
    assert (sess / "audio" / "extracted.m4a").is_file()
    assert (sess / "audio" / "chunks" / "chunk-000.m4a").is_file()
    assert (sess / "audio" / "metadata.json").is_file()
    # Manual translation edits must remain intact
    assert "手工精校译文" in (sess / "translation" / "work" / "segments.toml").read_text(encoding="utf-8")
