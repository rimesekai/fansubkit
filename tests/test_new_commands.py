"""Tests for `fansubkit fonts`, `doctor`, `context`, and `preview` commands."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fansubkit.cli import main
from fansubkit.context import build_whisper_initial_prompt, compile_context
from fansubkit.doctor import collect_diagnostics
from fansubkit.fonts import FONT_PACKS, all_expected_font_files

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_fonts_list_cli(capsys):
    rc = main(["fonts", "list"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "rhr" in out
    assert "source-han-serif" in out
    assert len(all_expected_font_files()) == 8
    assert len(FONT_PACKS) == 7


def test_doctor_json_and_text(tmp_path, capsys):
    report = collect_diagnostics(tmp_path)
    assert "fansubkit_version" in report
    names = {c["name"] for c in report["checks"]}
    assert {"python", "ffmpeg", "ffprobe", "fonts", "rajio (optional)"} <= names

    rc = main(["doctor", "--fonts-dir", str(tmp_path), "--json"])
    out = capsys.readouterr().out
    parsed = json.loads(out)
    assert parsed["fansubkit_version"] == report["fansubkit_version"]
    assert rc in (0, 1)


def test_context_offline_and_live_modes(tmp_path):
    glossary = REPO_ROOT / "examples" / "glossaries" / "kamitsubaki.md"
    persona = REPO_ROOT / "examples" / "personas" / "kamitsubaki.md"

    offline = compile_context(
        glossary_path=glossary,
        persona_path=persona,
        cast=["理芽", "Guiano"],
        mode="offline",
        include_whisper_prompt=True,
    )
    assert "High-Frequency ASR Misrecognition Recovery" in offline
    assert "理芽" in offline
    assert "Guiano" in offline
    assert "Whisper `initial_prompt`" in offline

    live = compile_context(
        glossary_path=glossary,
        persona_path=persona,
        cast=["情緒", "情绪"],
        mode="live",
    )
    assert "[ASR Homophone Recovery]" in live
    assert "[Speaker Voice Rules" in live
    assert "ミニ情緒さん" in live

    out_file = tmp_path / "ctx.md"
    rc = main([
        "context",
        "--glossary",
        str(glossary),
        "--persona",
        str(persona),
        "--cast",
        "花谱",
        "--mode",
        "offline",
        "--whisper-prompt",
        "--out",
        str(out_file),
    ])
    assert rc == 0
    assert out_file.is_file()
    assert "花谱" in out_file.read_text(encoding="utf-8")

    wp = build_whisper_initial_prompt(glossary.read_text(encoding="utf-8"), ["理芽", "guiano"])
    assert "Guiano" in wp or "理芽" in wp


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_preview_single_and_multi_frame_ffmpeg(tmp_path):
    video = tmp_path / "tiny.mp4"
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
            "color=c=#182030:s=640x360:d=4",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
    )
    srt = tmp_path / "sample.srt"
    srt.write_text(
        "1\n00:00:00,500 --> 00:00:01,800\n第一句测试字幕\n\n"
        "2\n00:00:02,000 --> 00:00:03,800\n第二句测试字幕\n",
        encoding="utf-8",
    )
    fonts_dir = tmp_path / "fonts"
    fonts_dir.mkdir()

    single_out = tmp_path / "single.jpg"
    rc1 = main([
        "preview",
        "--video",
        str(video),
        "--srt",
        str(srt),
        "--at",
        "00:01.0",
        "--fonts-dir",
        str(fonts_dir),
        "--out",
        str(single_out),
    ])
    assert rc1 == 0
    assert single_out.is_file() and single_out.stat().st_size > 1000

    grid_out = tmp_path / "grid.jpg"
    rc2 = main([
        "preview",
        "--video",
        str(video),
        "--srt",
        str(srt),
        "--at",
        "00:01.0,00:03.0",
        "--fonts-dir",
        str(fonts_dir),
        "--width",
        "320",
        "--out",
        str(grid_out),
    ])
    assert rc2 == 0
    assert grid_out.is_file() and grid_out.stat().st_size > 1000


def test_doctor_zero_heavy_imports():
    code = (
        "import sys; from fansubkit.cli import main; "
        "main(['fonts', 'list']); "
        "banned = {'faster_whisper','onnxruntime','torch','fastapi','uvicorn'}; "
        "leaked = banned & set(sys.modules); "
        "assert not leaked, f'leaked: {leaked}'"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
