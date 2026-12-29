"""Tests for ``fansubkit init preset|glossary|persona`` template generators."""

from __future__ import annotations

import json
from pathlib import Path

from fansubkit.ass import build_ass, load_preset
from fansubkit.cli import main as cli_main


def test_init_preset_valid_json_and_compilable(tmp_path: Path) -> None:
    out = tmp_path / "my_preset.json"
    rc = cli_main(["init", "preset", "--name", "starlight-radio", "--out", str(out)])
    assert rc == 0
    assert out.is_file()

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["name"] == "starlight-radio"
    assert data["play_res_x"] == 1920
    assert data["play_res_y"] == 1080
    assert "speaker_styles" in data and "HostA" in data["speaker_styles"]
    assert "speaker_aliases" in data
    assert "note_style" in data

    # Must load cleanly into fansubkit.ass and compile an SRT
    merged = load_preset(preset=out)
    assert merged["name"] == "starlight-radio"

    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:02,000\n[HostA] 测试自定义预设\n", encoding="utf-8")
    out_ass = tmp_path / "s.ass"
    build_ass(srt, out_ass, preset=out, fonts_dir=tmp_path / "no_fonts")
    assert r"\3c&HFFA64D&" in out_ass.read_text(encoding="utf-8-sig")


def test_init_glossary_has_asr_recovery_and_translation_sections(tmp_path: Path) -> None:
    out = tmp_path / "glossary.md"
    rc = cli_main(["init", "glossary", "--name", "Starlight Radio", "--out", str(out)])
    assert rc == 0
    text = out.read_text(encoding="utf-8")

    assert "# Starlight Radio" in text
    assert "## 1. High-Frequency ASR Misrecognition Recovery Table" in text
    assert "transcript_work" in text
    assert "Common ASR Misrecognition" in text
    assert "## 2. Translation Glossary & Fixed Terms" in text
    assert "translation_work" in text
    assert "### 2.1" in text
    assert "### 2.2" in text
    assert "### 2.3" in text


def test_init_persona_has_voice_sheet_sections(tmp_path: Path) -> None:
    out = tmp_path / "persona.md"
    rc = cli_main(["init", "persona", "--name", "Starlight Radio", "--out", str(out)])
    assert rc == 0
    text = out.read_text(encoding="utf-8")

    assert "# Starlight Radio" in text
    assert "AI Character Voice Sheet" in text
    assert "## Overall Show Tone Baseline" in text
    assert "**Do**:" in text
    assert "**Don't**:" in text
    assert "Literal (Avoid)" in text
    assert "In-Character (Good)" in text
    assert "## 3. Speaker-to-Speaker Naming Matrix" in text


def test_init_refuses_overwrite_without_force(tmp_path: Path) -> None:
    out = tmp_path / "preset.json"
    out.write_text('{"sentinel": true}\n', encoding="utf-8")

    rc_block = cli_main(["init", "preset", "--out", str(out)])
    assert rc_block == 1
    assert json.loads(out.read_text(encoding="utf-8")) == {"sentinel": True}

    rc_force = cli_main(["init", "preset", "--out", str(out), "--force"])
    assert rc_force == 0
    assert "speaker_styles" in json.loads(out.read_text(encoding="utf-8"))
