"""Tests for expressive ASS compilation, presets, layering, max_width scaling, and cmap/loca fallback."""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import pytest

from fansubkit.ass import (
    BUILTIN_PRESETS,
    ROLE_TO_STYLE,
    ass_bgr,
    build_ass,
    check_missing_glyphs,
    load_font_cmap,
    load_preset,
    parse_srt,
    srt_time_to_ass,
)
from fansubkit.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"
PRESETS_DIR = EXAMPLES_DIR / "presets"


def _build_synthetic_ttf(
    glyph_specs: list[tuple[int, bool]],
    *,
    long_loca: bool = False,
) -> bytes:
    """Build a minimal valid TrueType font binary with head, maxp, loca, and cmap (format 4).

    ``glyph_specs`` is a list of ``(codepoint, has_outline)`` tuples assigned to glyph IDs 1..N.
    Glyph ID 0 (.notdef) always has a non-empty outline; glyphs with ``has_outline=False`` get a
    zero-length ``loca`` span so ``load_font_cmap`` must filter them out as empty glyphs.
    """
    sorted_specs = sorted(glyph_specs, key=lambda x: x[0])
    num_glyphs = len(sorted_specs) + 1  # gid 0 = .notdef

    # 1. head table (54 bytes; indexToLocFormat at offset 50)
    head = bytearray(54)
    struct.pack_into(">h", head, 50, 1 if long_loca else 0)

    # 2. maxp table (6 bytes; numGlyphs at offset 4)
    maxp = struct.pack(">IH", 0x00010000, num_glyphs)

    # 3. loca table: gid 0 has non-empty span [0, 10]; each subsequent gid advances offset iff has_outline
    offsets = [0, 10]
    cur = 10
    for _, has_outline in sorted_specs:
        if has_outline:
            cur += 10
        offsets.append(cur)
    if long_loca:
        loca = struct.pack(f">{len(offsets)}I", *offsets)
    else:
        loca = struct.pack(f">{len(offsets)}H", *[o // 2 for o in offsets])

    # 4. cmap table with one Platform=3, Encoding=1, Format=4 subtable
    # One segment per codepoint plus mandatory 0xFFFF sentinel
    seg_count = len(sorted_specs) + 1
    end_codes = [cp for cp, _ in sorted_specs] + [0xFFFF]
    start_codes = [cp for cp, _ in sorted_specs] + [0xFFFF]
    id_deltas = [((gid - cp) & 0xFFFF) for gid, (cp, _) in enumerate(sorted_specs, start=1)] + [1]
    id_deltas_signed = [d - 0x10000 if d >= 0x8000 else d for d in id_deltas]
    id_range_offsets = [0] * seg_count

    sub_body = (
        struct.pack(f">{seg_count}H", *end_codes)
        + struct.pack(">H", 0)  # reservedPad
        + struct.pack(f">{seg_count}H", *start_codes)
        + struct.pack(f">{seg_count}h", *id_deltas_signed)
        + struct.pack(f">{seg_count}H", *id_range_offsets)
    )
    sub_len = 14 + len(sub_body)
    sub_header = struct.pack(">HHHHHHH", 4, sub_len, 0, seg_count * 2, 0, 0, 0)
    subtable = sub_header + sub_body
    # cmap header (4 bytes) + 1 encoding record (8 bytes) -> subtable starts at relative offset 12
    cmap = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + subtable

    tables = [
        (b"cmap", bytes(cmap)),
        (b"head", bytes(head)),
        (b"loca", bytes(loca)),
        (b"maxp", bytes(maxp)),
    ]
    num_tables = len(tables)
    sfnt_header = struct.pack(">IHHHH", 0x00010000, num_tables, 0, 0, 0)
    dir_size = 12 + num_tables * 16
    offset = dir_size
    directory = bytearray()
    payload = bytearray()
    for tag, tbl in tables:
        padded = tbl + b"\x00" * ((4 - (len(tbl) % 4)) % 4)
        directory += struct.pack(">4sIII", tag, 0, offset, len(tbl))
        payload += padded
        offset += len(padded)
    return sfnt_header + bytes(directory) + bytes(payload)


def test_ass_bgr_and_srt_parsing(tmp_path: Path) -> None:
    assert ass_bgr("#4DA6FF") == "&HFFA64D&"
    assert ass_bgr("FF85B3") == "&HB385FF&"
    assert srt_time_to_ass("00:01:02,345") == "0:01:02.34"
    assert srt_time_to_ass("01:02:03.999") == "1:02:03.99"

    srt = tmp_path / "demo.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:02,500\n第一行\n第二行\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\n单行\n",
        encoding="utf-8",
    )
    items = parse_srt(srt)
    assert items == [
        ("0:00:01.00", "0:00:02.50", r"第一行\N第二行"),
        ("0:00:03.00", "0:00:04.00", "单行"),
    ]


@pytest.mark.parametrize("preset_name,expected_res", [
    ("vertical", ("PlayResX: 1080", "PlayResY: 1920")),
    ("horizontal", ("PlayResX: 1920", "PlayResY: 1080")),
    ("radio-duo", ("PlayResX: 1920", "PlayResY: 1080")),
])
def test_builtin_presets_compile(
    tmp_path: Path,
    preset_name: str,
    expected_res: tuple[str, str],
) -> None:
    assert preset_name in BUILTIN_PRESETS
    srt = tmp_path / "in.srt"
    srt.write_text(
        "1\n00:00:00,500 --> 00:00:02,000\n[SpeakerA] 你好世界！\n\n"
        "2\n00:00:02,500 --> 00:00:04,000\n[SpeakerB] 测试双人台本。\n",
        encoding="utf-8",
    )
    ja_srt = tmp_path / "ja.srt"
    ja_srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nこんにちは世界！\n", encoding="utf-8")

    out_ass = tmp_path / f"{preset_name}.ass"
    _, warns = build_ass(
        srt,
        out_ass,
        ja_srt_path=ja_srt,
        preset=preset_name,
        fonts_dir=tmp_path / "empty_fonts",
    )
    assert warns == []
    content = out_ass.read_text(encoding="utf-8-sig")
    assert expected_res[0] in content
    assert expected_res[1] in content
    if preset_name == "vertical":
        assert "Style: TopNote," in content
        assert "JaSub" not in content
    else:
        assert "Style: JaSub," in content
        assert "Dialogue: 0,0:00:00.50,0:00:02.00,JaSub,,0,0,0,,こんにちは世界！" in content
    if preset_name == "radio-duo":
        # SpeakerA uses #4DA6FF -> &HFFA64D&, SpeakerB uses #FF9F2E -> &H2E9FFF&
        assert r"\3c&HFFA64D&" in content
        assert r"\3c&H2E9FFF&" in content


@pytest.mark.parametrize(
    "preset_file",
    [
        "kamitsubaki_vwp.json",
        "radio_duo.json",
        "vertical_shorts.json",
    ],
)
def test_example_custom_presets_load_and_compile(tmp_path: Path, preset_file: str) -> None:
    preset_path = PRESETS_DIR / preset_file
    assert preset_path.is_file()
    cfg = load_preset(preset=preset_path)
    assert isinstance(cfg, dict)
    assert "play_res_x" in cfg and "play_res_y" in cfg

    out_ass = tmp_path / f"{preset_path.stem}.ass"
    _, warns = build_ass(
        EXAMPLES_DIR / "sample.srt",
        out_ass,
        events_path=EXAMPLES_DIR / "sample_events.json",
        notes_path=EXAMPLES_DIR / "sample_notes.json",
        preset=preset_path,
        fonts_dir=tmp_path / "no_fonts",
    )
    assert warns == []
    text = out_ass.read_text(encoding="utf-8-sig")
    assert "[Script Info]" in text
    assert "[V4+ Styles]" in text
    assert "[Events]" in text
    # Overlay from sample_events.json ("急了！" in brush role -> ZhBrush)
    assert ",ZhBrush,," in text and "急了！" in text
    # Override index 3 -> marker role (ZhMarker)
    assert ",ZhMarker,," in text
    # Translator note from sample_notes.json
    assert "注：日语「管楽器」" in text

    if preset_file == "kamitsubaki_vwp.json":
        # 理芽 #4DA6FF -> &HFFA64D&, 花谱 #FF85B3 -> &HB385FF&, Guiano #FF9F2E -> &H2E9FFF&
        assert r"\3c&HFFA64D&" in text
        assert r"\3c&HB385FF&" in text
        assert r"\3c&H2E9FFF&" in text


def test_events_overrides_overlays_notes_and_speaker_aliases(tmp_path: Path) -> None:
    srt = tmp_path / "in.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n[RIM] 别名路由测试\n\n"
        "2\n00:00:02,500 --> 00:00:04,500\n关键词命中测试\n",
        encoding="utf-8",
    )
    events = tmp_path / "events.json"
    events.write_text(
        json.dumps(
            {
                "speaker_aliases": {"RIM": "理芽"},
                "speaker_styles": {
                    "理芽": {
                        "role": "round",
                        "color": "FFFFFF",
                        "outline_color": "4DA6FF",
                        "outline": 3.4,
                    }
                },
                "overrides": [
                    {"match": "关键词命中", "role": "mincho", "color": "FFE08A", "margin_v": 180}
                ],
                "overlays": [
                    {
                        "start": "0:00:01.00",
                        "end": "0:00:03.00",
                        "role": "diamond",
                        "text": "画内译字\n第二行",
                        "align": 5,
                        "pos": [640, 360],
                        "angle": -12,
                        "layer": 6,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    notes = tmp_path / "notes.json"
    notes.write_text(
        json.dumps({"notes": [{"start": "0:00:00.00", "end": "0:00:03.00", "text": "注：字典格式注释"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    out_ass = tmp_path / "out.ass"
    build_ass(srt, out_ass, events_path=events, notes_path=notes, layout="horizontal", fonts_dir=tmp_path / "no_fonts")
    txt = out_ass.read_text(encoding="utf-8-sig")
    assert "Dialogue: 3,0:00:00.00,0:00:02.00,ZhRound,,0,0,0,," in txt
    assert r"\3c&HFFA64D&" in txt
    assert "Dialogue: 3,0:00:02.50,0:00:04.50,ZhMincho,,0,0,180,," in txt
    assert r"\1c&H8AE0FF&" in txt
    assert r"Dialogue: 6,0:00:01.00,0:00:03.00,ZhDiamond,,0,0,0,,{\an5\pos(640,360)\frz-12}画内译字\N第二行" in txt
    assert "Dialogue: 4,0:00:00.00,0:00:03.00,Note,,0,0,0,,注：字典格式注释" in txt


def test_max_width_proportional_and_horizontal_scaling(tmp_path: Path) -> None:
    srt = tmp_path / "long.srt"
    long_line = "这是一句非常非常长一定会触发弹性缩放机制的测试台词内容超过上限"
    srt.write_text(
        f"1\n00:00:00,000 --> 00:00:03,000\n{long_line}\n\n"
        f"2\n00:00:03,500 --> 00:00:06,000\n{long_line}\n",
        encoding="utf-8",
    )
    events = tmp_path / "events.json"
    events.write_text(
        json.dumps(
            {
                "max_width": 1000,
                "default_fontsize": 80,
                "overrides": [
                    {"index": 1, "max_width_mode": "proportional"},
                    {"index": 2, "max_width_mode": "horizontal"},
                ],
            }
        ),
        encoding="utf-8",
    )
    out_ass = tmp_path / "scaled.ass"
    build_ass(srt, out_ass, events_path=events, layout="horizontal", fonts_dir=tmp_path / "no_fonts")
    dialogues = [l for l in out_ass.read_text(encoding="utf-8-sig").splitlines() if l.startswith("Dialogue:")]
    assert len(dialogues) == 2
    # Line 1: proportional scaling -> both \fscx and \fscy clamped at 72.00
    assert r"\fscx72.00\fscy72.00" in dialogues[0]
    # Line 2: horizontal-only scaling -> \fscx72.00 without \fscy
    assert r"\fscx72.00" in dialogues[1]
    assert r"\fscy" not in dialogues[1]


def test_soft_shadow_and_outer_outline_layer_generation(tmp_path: Path) -> None:
    srt = tmp_path / "layers.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n三层描边测试\n\n"
        "2\n00:00:02,500 --> 00:00:04,500\n仅柔影双层测试\n",
        encoding="utf-8",
    )
    events = tmp_path / "events.json"
    events.write_text(
        json.dumps(
            {
                "overrides": [
                    {
                        "index": 1,
                        "pos": [960, 875],
                        "align": 5,
                        "color": "FFFFFF",
                        "outline_color": "4DA6FF",
                        "outline": 3.4,
                        "outer_outline": {"color": "000000", "width": 5.0},
                        "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 1, "y": 2},
                    },
                    {
                        "index": 2,
                        "pos": [960, 875],
                        "align": 5,
                        "outer_outline": None,
                        "soft_shadow": {"color": "000000", "alpha": "A0", "spread": 6, "blur": 4, "x": 0, "y": 3},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    out_ass = tmp_path / "layers.ass"
    build_ass(srt, out_ass, events_path=events, layout="horizontal", fonts_dir=tmp_path / "no_fonts")
    dialogues = [l for l in out_ass.read_text(encoding="utf-8-sig").splitlines() if l.startswith("Dialogue:")]

    # Line 1 -> 3 layers: Layer 1 (soft shadow shifted to 961,877), Layer 2 (outer outline), Layer 3 (main)
    l1 = [d for d in dialogues if "三层描边测试" in d]
    assert len(l1) == 3
    assert l1[0].startswith("Dialogue: 1,")
    assert r"\pos(961,877)" in l1[0] and r"\blur5" in l1[0] and r"\alpha&HC0&" in l1[0]
    assert l1[1].startswith("Dialogue: 2,")
    assert r"\3c&H000000&" in l1[1] and r"\bord5.0" in l1[1] and r"\blur0" in l1[1]
    assert l1[2].startswith("Dialogue: 3,")
    assert r"\3c&HFFA64D&" in l1[2] and r"\bord3.4" in l1[2]

    # Line 2 -> 2 layers: Layer 2 (soft shadow shifted to 960,878) + Layer 3 (main)
    l2 = [d for d in dialogues if "仅柔影双层测试" in d]
    assert len(l2) == 2
    assert l2[0].startswith("Dialogue: 2,") and r"\pos(960,878)" in l2[0] and r"\alpha&HA0&" in l2[0]
    assert l2[1].startswith("Dialogue: 3,")


@pytest.mark.parametrize("long_loca", [False, True])
def test_cmap_and_loca_missing_glyph_fallback(tmp_path: Path, long_loca: bool) -> None:
    """Verify TrueType cmap parsing AND empty loca outline filtering trigger inline \\fn fallback."""
    fonts_dir = tmp_path / "fonts"
    fonts_dir.mkdir()

    # Build a synthetic MaShanZheng-Regular.ttf (role="brush") with:
    # - '中' (non-empty glyph outline)
    # - '缺' (mapped in cmap, but empty loca outline -> must be treated as missing!)
    # - '稀' (absent from cmap -> must be treated as missing!)
    brush_ttf = fonts_dir / ROLE_TO_STYLE["brush"][2]
    brush_ttf.write_bytes(
        _build_synthetic_ttf([(ord("中"), True), (ord("缺"), False)], long_loca=long_loca)
    )
    # Build a synthetic Genkaimincho.ttf (role="fracture") with only '中'
    fracture_ttf = fonts_dir / ROLE_TO_STYLE["fracture"][2]
    fracture_ttf.write_bytes(_build_synthetic_ttf([(ord("中"), True)], long_loca=long_loca))

    cmap = load_font_cmap(brush_ttf)
    assert ord("中") in cmap
    assert ord("缺") not in cmap
    assert ord("稀") not in cmap

    cache: dict[str, set[int]] = {}
    fixed, missing = check_missing_glyphs(
        "brush",
        "中缺稀ABC",
        cache,
        fonts_dir,
        fallback_family="Resource Han Rounded CN Heavy",
    )
    assert missing == sorted(["缺", "稀"])
    assert fixed == (
        "中{\\fnResource Han Rounded CN Heavy}缺{\\fnMa Shan Zheng}"
        "{\\fnResource Han Rounded CN Heavy}稀{\\fnMa Shan Zheng}ABC"
    )

    # End-to-end build_ass verifies both brush -> Resource Han Rounded CN Heavy
    # and fracture -> Source Han Serif SC Heavy fallback routing
    srt = tmp_path / "glyphs.srt"
    srt.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\n中缺稀\n\n"
        "2\n00:00:02,500 --> 00:00:04,000\n中稀\n",
        encoding="utf-8",
    )
    events = tmp_path / "events.json"
    events.write_text(
        json.dumps({"overrides": [{"index": 1, "role": "brush"}, {"index": 2, "role": "fracture"}]}),
        encoding="utf-8",
    )
    out_ass = tmp_path / "fallback.ass"
    _, warnings = build_ass(srt, out_ass, events_path=events, fonts_dir=fonts_dir)
    assert len(warnings) == 2
    assert "Line #1 (brush)" in warnings[0]
    assert "Line #2 (fracture)" in warnings[1]

    ass_text = out_ass.read_text(encoding="utf-8-sig")
    assert r"{\fnResource Han Rounded CN Heavy}缺{\fnMa Shan Zheng}" in ass_text
    assert r"{\fnSource Han Serif SC Heavy}稀{\fnGenkaimincho}" in ass_text


def test_real_fonts_cmap_when_env_configured() -> None:
    """If FANSUBKIT_FONTS_DIR points to real downloaded fonts, verify non-empty cmap parsing."""
    env_dir = os.environ.get("FANSUBKIT_FONTS_DIR")
    if not env_dir:
        pytest.skip("FANSUBKIT_FONTS_DIR not set")
    fdir = Path(env_dir)
    rhr = fdir / ROLE_TO_STYLE["round"][2]
    if not rhr.is_file():
        pytest.skip(f"{rhr.name} not found in FANSUBKIT_FONTS_DIR")
    cmap = load_font_cmap(rhr)
    assert len(cmap) > 5000
    assert ord("中") in cmap


def test_ass_cli_end_to_end(tmp_path: Path) -> None:
    out_ass = tmp_path / "cli_out.ass"
    rc = cli_main(
        [
            "ass",
            "--srt",
            str(EXAMPLES_DIR / "sample.srt"),
            "--events",
            str(EXAMPLES_DIR / "sample_events.json"),
            "--notes",
            str(EXAMPLES_DIR / "sample_notes.json"),
            "--preset",
            str(PRESETS_DIR / "kamitsubaki_vwp.json"),
            "--fonts-dir",
            str(tmp_path / "no_fonts"),
            "--out",
            str(out_ass),
        ]
    )
    assert rc == 0
    assert out_ass.is_file()
    assert "Dialogue:" in out_ass.read_text(encoding="utf-8-sig")
