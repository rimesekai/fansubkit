"""Tests for clip time parsing, plan validation, diarization/transcript mapping, init, and optional FFmpeg smoke."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

from fansubkit.cli import main as cli_main
from fansubkit.clip import (
    escape_ffmpeg_filter_path,
    load_plan,
    map_diarize,
    normalize_parts,
    parse_parts_spec,
    parse_timestamp,
    probe_duration,
    slice_episode_transcript,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def test_timestamp_and_parts_parsing() -> None:
    assert parse_timestamp(12) == 12.0
    assert parse_timestamp(12.5) == 12.5
    assert parse_timestamp("45.25") == 45.25
    assert parse_timestamp("01:30.5") == 90.5
    assert parse_timestamp("1:02:03.25") == 3723.25

    with pytest.raises(ValueError, match="Invalid timestamp"):
        parse_timestamp("1:2:3:4")

    assert parse_parts_spec("10.0-25.5, 01:00-01:15.5") == [[10.0, 25.5], [60.0, 75.5]]
    assert normalize_parts([["00:10", "00:20"], [30, 40.5]]) == [[10.0, 20.0], [30.0, 40.5]]

    with pytest.raises(ValueError, match="greater than start"):
        parse_parts_spec("20-10")
    with pytest.raises(ValueError, match="expected start-end"):
        parse_parts_spec("12345")


def test_plan_json_loading_variants(tmp_path: Path) -> None:
    list_plan = tmp_path / "list_plan.json"
    list_plan.write_text(json.dumps([{"id": "c1", "parts": [[0, 10]]}]), encoding="utf-8")
    meta, clips = load_plan(list_plan)
    assert meta == {}
    assert len(clips) == 1 and clips[0]["id"] == "c1"

    dict_plan = tmp_path / "dict_plan.json"
    dict_plan.write_text(
        json.dumps({"out_dir": "clips", "clips": [{"id": "c2", "parts": [["00:05", "00:15"]]}]}),
        encoding="utf-8",
    )
    meta2, clips2 = load_plan(dict_plan)
    assert meta2["out_dir"] == "clips"
    assert clips2[0]["id"] == "c2"

    bad_plan = tmp_path / "bad_plan.json"
    bad_plan.write_text(json.dumps({"not_clips": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="must be a list of clips"):
        load_plan(bad_plan)


def test_escape_ffmpeg_filter_path() -> None:
    escaped = escape_ffmpeg_filter_path(r"C:\dir\[demo]\sub'1.ass")
    assert escaped.startswith("'") and escaped.endswith("'")
    assert r"\:" in escaped
    assert r"\[" in escaped and r"\]" in escaped
    assert r"\'" in escaped


def test_map_diarize_and_slice_episode_transcript(tmp_path: Path) -> None:
    ep_dia = tmp_path / "ep_diarize.json"
    ep_dia.write_text(
        json.dumps(
            {
                "segments": [
                    {"id": "1-s1", "start": 10.0, "end": 15.0, "speaker": "HostA"},
                    {"id": "1-s2", "start": 19.95, "end": 20.02, "speaker": "HostB"},  # <0.12s overlap -> dropped
                    {"id": "1-s3", "start": 50.0, "end": 55.0, "speaker": "HostB"},
                ]
            }
        ),
        encoding="utf-8",
    )
    out_dia = tmp_path / "mapped_diarize.json"
    count = map_diarize(ep_dia, [[10.0, 20.0], [48.0, 56.0]], out_dia)
    assert count == 2
    mapped = json.loads(out_dia.read_text(encoding="utf-8"))["segments"]
    # Part 1 (10..20 -> clip 0..10): HostA 0..5
    assert mapped[0]["start"] == 0.0 and mapped[0]["end"] == 5.0 and mapped[0]["orig_start"] == 10.0
    # Part 2 (48..56 -> clip 10..18): HostB 50..55 -> clip 12..17
    assert mapped[1]["start"] == 12.0 and mapped[1]["end"] == 17.0 and mapped[1]["speaker"] == "HostB"

    ep_raw = tmp_path / "ep_raw.toml"
    ep_raw.write_text(
        """version = 1

[[segments]]
id = "1-s1"
start = 11.0
end = 14.0
speaker = "HostA"
ja = "パート1の発言"

[[segments.words]]
text = "パート1"
start = 11.0
end = 12.2
speaker = "HostA"
type = "word"

[[segments.words]]
text = "の発言"
start = 12.3
end = 14.0
speaker = "HostA"
type = "word"

[[segments]]
id = "1-s2"
start = 50.0
end = 53.0
speaker = "HostB"
ja = "パート2の発言"

[[segments.words]]
text = "パート2の発言"
start = 50.0
end = 53.0
speaker = "HostB"
type = "word"
""",
        encoding="utf-8",
    )
    sliced = slice_episode_transcript(ep_raw, [[10.0, 20.0], [48.0, 56.0]])
    assert len(sliced) == 2
    assert sliced[0]["id"] == "1-s1"
    assert sliced[0]["start"] == 1.0 and sliced[0]["end"] == 4.0
    assert sliced[0]["words"][0]["start"] == 1.0 and sliced[0]["words"][1]["end"] == 4.0
    assert sliced[1]["id"] == "1-s2"
    assert sliced[1]["start"] == 12.0 and sliced[1]["end"] == 15.0


def test_clip_init_cli_end_to_end(tmp_path: Path) -> None:
    ep_dir = tmp_path / "sessions" / "ep01"
    (ep_dir / "review").mkdir(parents=True)
    (ep_dir / "transcript" / "raw").mkdir(parents=True)

    (ep_dir / "description.md").write_text(
        '---\nmedia: "ep01.mp4"\ntitle: "EP01"\nurl: "https://example.com/ep01"\n---\n\n'
        "## Glossary And Fixed Terms\n\n- `テスト語` -> 测试词\n",
        encoding="utf-8",
    )
    (ep_dir / "review" / "diarize.json").write_text(
        json.dumps({"segments": [{"id": "1-s1", "start": 10.0, "end": 14.0, "speaker": "SpeakerA"}]}),
        encoding="utf-8",
    )
    (ep_dir / "transcript" / "raw" / "segments.toml").write_text(
        """version = 1

[[segments]]
id = "1-s1"
start = 10.5
end = 13.5
speaker = "SpeakerA"
ja = "切り抜きテスト"

[[segments.words]]
text = "切り抜き"
start = 10.5
end = 12.0
speaker = "SpeakerA"
type = "word"

[[segments.words]]
text = "テスト"
start = 12.1
end = 13.5
speaker = "SpeakerA"
type = "word"
""",
        encoding="utf-8",
    )

    plan_path = tmp_path / "plan.json"
    plan_path.write_text(
        json.dumps(
            {
                "episode_session": str(ep_dir),
                "sessions_root": str(tmp_path / "sessions"),
                "media_dir": str(tmp_path / "clips"),
                "clips": [
                    {
                        "id": "clip01",
                        "title": "Demo Highlight",
                        "parts": [["00:10", "00:15"]],
                        "context": ["Funny banter highlight"],
                        "terms": ["固有词 -> 固定译名"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    rc = cli_main(["clip", "init", "--plan", str(plan_path), "--preset", "radio-duo"])
    assert rc == 0

    clip_sess = tmp_path / "sessions" / "clip01"
    desc = (clip_sess / "description.md").read_text(encoding="utf-8")
    assert 'title: "Demo Highlight"' in desc
    assert 'url: "https://example.com/ep01"' in desc
    assert "Funny banter highlight" in desc
    assert "固有词 -> 固定译名" in desc
    assert "テスト語" in desc

    events_data = json.loads((clip_sess / "events.json").read_text(encoding="utf-8"))
    assert events_data["name"] == "radio-duo"

    mapped_dia = json.loads((clip_sess / "review" / "diarize.json").read_text(encoding="utf-8"))
    assert len(mapped_dia["segments"]) == 1
    assert mapped_dia["segments"][0]["start"] == 0.0 and mapped_dia["segments"][0]["end"] == 4.0

    raw_toml = tomllib.loads((clip_sess / "transcript" / "raw" / "segments.toml").read_text(encoding="utf-8"))
    work_toml = tomllib.loads((clip_sess / "transcript" / "work" / "segments.toml").read_text(encoding="utf-8"))
    assert len(raw_toml["segments"]) == 1
    assert raw_toml["segments"][0]["start"] == 0.5
    assert len(raw_toml["segments"][0]["words"]) == 2
    assert "words" not in work_toml["segments"][0]


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not found on PATH")
def test_clip_cut_and_burn_ffmpeg_smoke(tmp_path: Path) -> None:
    """Optional real FFmpeg smoke test: cut a 2s synthetic video and burn styled ASS + 2x2 QA sheet."""
    src_mp4 = tmp_path / "src.mp4"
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
            "testsrc2=size=320x180:rate=15:duration=2.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=2.5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src_mp4),
        ],
        check=True,
        timeout=60,
    )

    cut_mp4 = tmp_path / "cut.mp4"
    rc_cut = cli_main(
        [
            "clip",
            "cut",
            "--src",
            str(src_mp4),
            "--parts",
            "0.2-1.2,1.5-2.1",
            "--out",
            str(cut_mp4),
            "--preset",
            "ultrafast",
            "--fade",
            "0.2",
        ]
    )
    assert rc_cut == 0
    assert cut_mp4.is_file()
    dur = probe_duration(cut_mp4)
    assert abs(dur - 1.6) < 0.3

    srt = tmp_path / "sub.srt"
    srt.write_text("1\n00:00:00,100 --> 00:00:01,400\n[SpeakerA] FFmpeg 压制冒烟测试\n", encoding="utf-8")
    burned_mp4 = tmp_path / "burned.mp4"
    qa_jpg = tmp_path / "qa_2x2.jpg"

    rc_burn = cli_main(
        [
            "clip",
            "burn",
            "--video",
            str(cut_mp4),
            "--srt",
            str(srt),
            "--preset",
            "radio-duo",
            "--fonts-dir",
            str(tmp_path / "no_fonts"),
            "--out",
            str(burned_mp4),
            "--qa-out",
            str(qa_jpg),
            "--ffmpeg-preset",
            "ultrafast",
        ]
    )
    assert rc_burn == 0
    assert burned_mp4.is_file() and burned_mp4.stat().st_size > 1000
    assert qa_jpg.is_file() and qa_jpg.stat().st_size > 1000
