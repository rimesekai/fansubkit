"""Expressive dynamic-emotion ASS subtitle renderer for fansubkit.

Core rendering capabilities (inspired by shiteharu/Forge typography):
1. Clean default styling using Resource Han Rounded CN Heavy/Bold (white fill, crisp stroke).
2. 7 expressive emotion font roles: ``round``, ``mincho``, ``diamond``, ``casual``,
   ``brush``, ``marker``, ``fracture`` (plus ``main`` and ``round_bold``).
3. Layered typography engine:
   - ``max_width`` elastic scaling (proportional ``\\fscx``/``\\fscy`` by default, or
     horizontal-only ``\\fscx`` via ``max_width_mode="horizontal"``).
   - ``soft_shadow`` underlay glow/drop-shadow layer (wide stroke + ``\\blur`` + ``\\alpha``).
   - ``outer_outline`` dual-layer stroke (colored inner stroke + solid dark outer stroke).
4. Per-line overrides, speaker color routing (inline ``[Speaker]`` tags or diarization JSON),
   on-screen signs (``overlays``), and translator notes (``notes.json``).
5. Pure-Python TrueType/OpenType ``cmap`` + ``loca`` missing-glyph detection with
   per-character inline ``\\fn`` fallback.
6. Built-in presets (``vertical``, ``horizontal``, ``radio-duo``) plus custom JSON presets
   via ``--preset <path-to-json>``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import struct
import sys
from pathlib import Path
from typing import Any

ROLE_TO_STYLE: dict[str, tuple[str, str, str]] = {
    # role: (ASS Style Name, Font Family Name, Font Filename)
    "round": ("ZhRound", "Resource Han Rounded CN Heavy", "ResourceHanRoundedCN-Heavy.ttf"),
    "main": ("ZhMain", "Resource Han Rounded CN Heavy", "ResourceHanRoundedCN-Heavy.ttf"),
    "round_bold": ("Note", "Resource Han Rounded CN Bold", "ResourceHanRoundedCN-Bold.ttf"),
    "mincho": ("ZhMincho", "Source Han Serif SC Heavy", "SourceHanSerifSC-Heavy.otf"),
    "diamond": ("ZhDiamond", "MaoKenWangFengYaSong", "MaoKenWangFengYaSong.ttf"),
    "casual": ("ZhCasual", "Yozai", "Yozai-Regular.ttf"),
    "brush": ("ZhBrush", "Ma Shan Zheng", "MaShanZheng-Regular.ttf"),
    "marker": ("ZhMarker", "LongZhuTi", "LongZhuTi-Regular.ttf"),
    "fracture": ("ZhFracture", "Genkaimincho", "Genkaimincho.ttf"),
}

BUILTIN_PRESETS: dict[str, dict[str, Any]] = {
    "vertical": {
        "name": "vertical",
        "description": "9:16 vertical shorts layout (1080x1920) with bold rounded typography.",
        "layout": "vertical",
        "play_res_x": 1080,
        "play_res_y": 1920,
        "default_fontsize": 84,
        "default_margin_v": 225,
        "default_margin_l": 40,
        "default_margin_r": 40,
        "default_outline": 3.2,
        "max_width": 990,
        "default_soft_shadow": None,
        "default_outer_outline": None,
        "note_style": {},
        "speaker_styles": {},
    },
    "horizontal": {
        "name": "horizontal",
        "description": "16:9 standard horizontal layout (1920x1080) supporting optional bilingual Japanese line.",
        "layout": "horizontal",
        "play_res_x": 1920,
        "play_res_y": 1080,
        "default_fontsize": 92,
        "default_margin_v": 92,
        "default_margin_l": 60,
        "default_margin_r": 60,
        "default_outline": 4.0,
        "max_width": 1760,
        "default_soft_shadow": None,
        "default_outer_outline": None,
        "note_style": {},
        "speaker_styles": {},
    },
    "radio-duo": {
        "name": "radio-duo",
        "description": "16:9 horizontal dual-speaker radio/podcast layout with speaker-colored inner stroke, crisp black outer stroke, subtle soft shadow, and top-left translator notes.",
        "layout": "horizontal",
        "play_res_x": 1920,
        "play_res_y": 1080,
        "default_fontsize": 68,
        "default_margin_v": 150,
        "default_margin_l": 60,
        "default_margin_r": 60,
        "default_outline": 3.4,
        "max_width": 1320,
        "default_soft_shadow": {
            "color": "000000",
            "alpha": "C0",
            "spread": 7,
            "blur": 5,
            "x": 0,
            "y": 2,
        },
        "default_outer_outline": {
            "color": "000000",
            "width": 5.0,
        },
        "note_style": {
            "style": "Note",
            "align": 7,
            "pos": [58, 360],
            "fontsize": 32,
            "color": "FFFFFF",
            "outline_color": "2C3038",
            "outline": 2.8,
            "shadow": 0,
            "max_width": 560,
            "outer_outline": None,
            "soft_shadow": {
                "color": "000000",
                "alpha": "A0",
                "spread": 6,
                "blur": 5,
                "x": 0,
                "y": 2,
            },
        },
        "speaker_styles": {
            "SpeakerA": {
                "role": "round",
                "fontsize": 68,
                "max_width": 1320,
                "align": 5,
                "pos": [960, 875],
                "color": "FFFFFF",
                "outline_color": "4DA6FF",
                "outline": 3.4,
                "outer_outline": {"color": "000000", "width": 5.0},
                "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2},
            },
            "SpeakerB": {
                "role": "round",
                "fontsize": 68,
                "max_width": 1320,
                "align": 5,
                "pos": [960, 875],
                "color": "FFFFFF",
                "outline_color": "FF9F2E",
                "outline": 3.4,
                "outer_outline": {"color": "000000", "width": 5.0},
                "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2},
            },
            "Both": {
                "role": "round",
                "fontsize": 68,
                "max_width": 1320,
                "align": 5,
                "pos": [960, 875],
                "color": "FFFFFF",
                "outline_color": "C77DFF",
                "outline": 3.4,
                "outer_outline": {"color": "000000", "width": 5.0},
                "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2},
            },
            "Staff": {
                "role": "round",
                "fontsize": 65,
                "max_width": 1320,
                "align": 5,
                "pos": [960, 875],
                "color": "FFFFFF",
                "outline_color": "8D96A0",
                "outline": 3.4,
                "outer_outline": {"color": "000000", "width": 5.0},
                "soft_shadow": {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2},
            },
        },
    },
}


def resolve_fonts_dir(fonts_dir: Path | str | None = None) -> Path:
    """Resolve fonts directory: explicit arg -> FANSUBKIT_FONTS_DIR env -> ./fonts."""
    if fonts_dir is not None:
        return Path(fonts_dir)
    env_val = os.environ.get("FANSUBKIT_FONTS_DIR")
    if env_val:
        return Path(env_val)
    return Path.cwd() / "fonts"


def load_preset(layout: str = "horizontal", preset: str | Path | None = None) -> dict[str, Any]:
    """Load a built-in preset or merge a custom preset JSON file over its base layout."""
    if preset is None:
        if layout not in BUILTIN_PRESETS:
            raise ValueError(f"Unknown built-in layout/preset: {layout!r}")
        return _deep_copy_json(BUILTIN_PRESETS[layout])

    preset_str = str(preset)
    if preset_str in BUILTIN_PRESETS and not Path(preset_str).is_file():
        return _deep_copy_json(BUILTIN_PRESETS[preset_str])

    preset_path = Path(preset_str)
    if not preset_path.is_file():
        raise FileNotFoundError(f"Preset JSON not found: {preset_path}")

    custom = json.loads(preset_path.read_text(encoding="utf-8-sig"))
    if not isinstance(custom, dict):
        raise ValueError(f"Preset JSON must be an object: {preset_path}")

    base_name = custom.get("base_preset") or custom.get("layout") or layout
    if base_name not in BUILTIN_PRESETS:
        res_x = int(custom.get("play_res_x", 1920))
        res_y = int(custom.get("play_res_y", 1080))
        base_name = "vertical" if res_y > res_x else "horizontal"

    merged = _deep_copy_json(BUILTIN_PRESETS[base_name])
    for key, val in custom.items():
        if key == "speaker_styles" and isinstance(val, dict):
            base_spks = merged.setdefault("speaker_styles", {})
            for spk, spk_cfg in val.items():
                if isinstance(spk_cfg, dict) and isinstance(base_spks.get(spk), dict):
                    base_spks[spk] = {**base_spks[spk], **spk_cfg}
                else:
                    base_spks[spk] = spk_cfg
        elif key == "note_style" and isinstance(val, dict):
            merged["note_style"] = {**merged.get("note_style", {}), **val}
        else:
            merged[key] = val
    return merged


def _deep_copy_json(obj: Any) -> Any:
    return json.loads(json.dumps(obj))


def load_font_cmap(font_path: Path) -> set[int]:
    """Parse TTF/OTF cmap glyph_id table and filter out glyph_id=0 and empty loca outlines."""
    if not font_path.is_file():
        return set()
    data = font_path.read_bytes()
    if len(data) < 12:
        return set()

    num_tables = struct.unpack(">H", data[4:6])[0]
    tables: dict[bytes, tuple[int, int]] = {}
    for i in range(num_tables):
        off = 12 + i * 16
        if off + 16 > len(data):
            break
        tag, _, tbl_off, tbl_len = struct.unpack(">4sIII", data[off : off + 16])
        tables[tag] = (tbl_off, tbl_len)

    if b"cmap" not in tables:
        return set()

    non_empty_gids: set[int] | None = None
    if b"loca" in tables and b"head" in tables and b"maxp" in tables:
        head_off, _ = tables[b"head"]
        maxp_off, _ = tables[b"maxp"]
        loca_off, _ = tables[b"loca"]
        index_to_loc_fmt = struct.unpack(">h", data[head_off + 50 : head_off + 52])[0]
        num_glyphs = struct.unpack(">H", data[maxp_off + 4 : maxp_off + 6])[0]
        non_empty_gids = set()
        if index_to_loc_fmt == 0:
            offsets = struct.unpack(
                f">{num_glyphs + 1}H",
                data[loca_off : loca_off + (num_glyphs + 1) * 2],
            )
            for gid in range(num_glyphs):
                if offsets[gid + 1] > offsets[gid]:
                    non_empty_gids.add(gid)
        else:
            offsets = struct.unpack(
                f">{num_glyphs + 1}I",
                data[loca_off : loca_off + (num_glyphs + 1) * 4],
            )
            for gid in range(num_glyphs):
                if offsets[gid + 1] > offsets[gid]:
                    non_empty_gids.add(gid)

    cmap_offset, _ = tables[b"cmap"]
    _, num_subtables = struct.unpack(">HH", data[cmap_offset : cmap_offset + 4])
    best_offset = None
    best_format = None
    for i in range(num_subtables):
        sub_rec = cmap_offset + 4 + i * 8
        pid, eid, rel_off = struct.unpack(">HHI", data[sub_rec : sub_rec + 8])
        sub_off = cmap_offset + rel_off
        fmt = struct.unpack(">H", data[sub_off : sub_off + 2])[0]
        if fmt == 12 and (pid, eid) in ((3, 10), (0, 4), (0, 3)):
            best_offset = sub_off
            best_format = 12
            break
        if fmt == 4 and best_format is None and pid in (3, 0):
            best_offset = sub_off
            best_format = 4

    chars: set[int] = set()
    if best_offset is None:
        return chars

    def _valid(cp: int, gid: int) -> bool:
        if gid == 0:
            return False
        if cp <= 32:
            return True
        if non_empty_gids is not None and gid not in non_empty_gids:
            return False
        return True

    if best_format == 12:
        n_groups = struct.unpack(">I", data[best_offset + 12 : best_offset + 16])[0]
        for i in range(n_groups):
            g_off = best_offset + 16 + i * 12
            start_c, end_c, start_gid = struct.unpack(">III", data[g_off : g_off + 12])
            for offset_idx, cp in enumerate(range(start_c, end_c + 1)):
                if _valid(cp, start_gid + offset_idx):
                    chars.add(cp)
    elif best_format == 4:
        seg_count = struct.unpack(">H", data[best_offset + 6 : best_offset + 8])[0] // 2
        end_codes = struct.unpack(
            f">{seg_count}H",
            data[best_offset + 14 : best_offset + 14 + seg_count * 2],
        )
        start_base = best_offset + 16 + seg_count * 2
        start_codes = struct.unpack(
            f">{seg_count}H",
            data[start_base : start_base + seg_count * 2],
        )
        delta_base = start_base + seg_count * 2
        id_deltas = struct.unpack(
            f">{seg_count}h",
            data[delta_base : delta_base + seg_count * 2],
        )
        range_base = delta_base + seg_count * 2
        id_range_offsets = struct.unpack(
            f">{seg_count}H",
            data[range_base : range_base + seg_count * 2],
        )
        for idx in range(seg_count):
            s_c, e_c, delta, roff = (
                start_codes[idx],
                end_codes[idx],
                id_deltas[idx],
                id_range_offsets[idx],
            )
            if s_c == 0xFFFF and e_c == 0xFFFF:
                continue
            for cp in range(s_c, e_c + 1):
                if roff == 0:
                    gid = (cp + delta) & 0xFFFF
                else:
                    gid_addr = range_base + idx * 2 + roff + (cp - s_c) * 2
                    if gid_addr + 2 > len(data):
                        gid = 0
                    else:
                        gid = struct.unpack(">H", data[gid_addr : gid_addr + 2])[0]
                        if gid != 0:
                            gid = (gid + delta) & 0xFFFF
                if _valid(cp, gid):
                    chars.add(cp)
    return chars


def ass_bgr(hex_rgb: str) -> str:
    """Convert standard RRGGBB hex color into ASS &HBBGGRR& format."""
    c = hex_rgb.strip().lstrip("#")
    if len(c) == 6:
        return f"&H{c[4:6]}{c[2:4]}{c[0:2]}&"
    return f"&H{c}&"


def srt_time_to_ass(t: str) -> str:
    """Convert SRT timestamp (HH:MM:SS,mmm) to ASS timestamp (H:MM:SS.cc)."""
    h, m, s_ms = t.replace(".", ",").split(":")
    s, ms = s_ms.split(",")
    cs = round(int(ms) / 10)
    if cs == 100:
        cs = 99
    return f"{int(h)}:{int(m):02d}:{int(s):02d}.{cs:02d}"


def parse_srt(path: Path) -> list[tuple[str, str, str]]:
    """Parse an SRT file into (ass_start, ass_end, text) tuples."""
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return []
    blocks = re.split(r"\r?\n\r?\n", raw)
    items: list[tuple[str, str, str]] = []
    for block in blocks:
        parts = [p.strip() for p in block.splitlines() if p.strip()]
        if len(parts) < 3:
            continue
        m = re.match(
            r"(\d\d:\d\d:\d\d[,.]\d\d\d)\s*-->\s*(\d\d:\d\d:\d\d[,.]\d\d\d)",
            parts[1],
        )
        if not m:
            continue
        items.append(
            (srt_time_to_ass(m.group(1)), srt_time_to_ass(m.group(2)), r"\N".join(parts[2:]))
        )
    return items


def build_header(
    preset_cfg: dict[str, Any],
    title: str,
) -> str:
    """Build the [Script Info], [V4+ Styles], and [Events] ASS header."""
    play_res_x = int(preset_cfg.get("play_res_x", 1920))
    play_res_y = int(preset_cfg.get("play_res_y", 1080))
    is_vertical = play_res_y > play_res_x or preset_cfg.get("layout") == "vertical"

    mv = int(preset_cfg.get("default_margin_v", 225 if is_vertical else 92))
    ml = int(preset_cfg.get("default_margin_l", 40 if is_vertical else 60))
    mr = int(preset_cfg.get("default_margin_r", 40 if is_vertical else 60))
    fs = int(preset_cfg.get("default_fontsize", 84 if is_vertical else 92))
    ol = float(preset_cfg.get("default_outline", 3.2 if is_vertical else 4.0))

    if is_vertical:
        extra_styles = (
            "Style: Note,Resource Han Rounded CN Bold,38,&H00B8F2FF,&H000000FF,&H00181818,&H60000000,0,0,0,0,100,100,0.5,0,1,3.5,1,2,40,40,105,1\n"
            "Style: TopNote,Resource Han Rounded CN Bold,38,&H00B8F2FF,&H000000FF,&H00181818,&H60000000,0,0,0,0,100,100,0.5,0,1,3.5,1,8,40,40,340,1\n"
            "Style: Screen,Resource Han Rounded CN Heavy,54,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0.5,0,1,4.5,0,5,30,30,30,1"
        )
    else:
        extra_styles = (
            f"Style: JaSub,Resource Han Rounded CN Bold,50,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0.5,0,1,3.5,0,2,{ml},{mr},34,1\n"
            f"Style: Note,Resource Han Rounded CN Bold,38,&H00B8F2FF,&H000000FF,&H00181818,&H60000000,0,0,0,0,100,100,0.5,0,1,3.5,1,8,{ml},{mr},36,1\n"
            "Style: Screen,Resource Han Rounded CN Heavy,58,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0.5,0,1,4.5,0,5,30,30,30,1"
        )

    return f"""[Script Info]
Title: {title}
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ZhMain,Resource Han Rounded CN Heavy,{fs},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhRound,Resource Han Rounded CN Heavy,{fs},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhMincho,Source Han Serif SC Heavy,{fs + 2},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhDiamond,MaoKenWangFengYaSong,{fs + 4},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhCasual,Yozai,{fs + 2},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhBrush,Ma Shan Zheng,{fs + 8},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhMarker,LongZhuTi,{fs + 2},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
Style: ZhFracture,Genkaimincho,{fs + 6},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{ol},0,2,{ml},{mr},{mv},1
{extra_styles}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _estimate_visual_width(text: str, fontsize: int) -> float:
    """Estimate max rendered line width: full-width CJK ~= 1.0*fs, half-width ASCII ~= 0.56*fs."""
    clean = re.sub(r"\{[^}]*\}", "", text)
    max_w = 0.0
    for line in clean.split(r"\N"):
        w = sum((1.0 if ord(ch) > 127 else 0.56) * fontsize for ch in line)
        max_w = max(max_w, w)
    return max_w


def _build_override_tags(
    spec: dict[str, Any],
    text: str,
    effective_fs: int,
    max_width: int | None,
) -> str:
    tags: list[str] = []
    if "align" in spec and spec["align"] is not None:
        tags.append(f"\\an{int(spec['align'])}")
    if "pos" in spec and spec["pos"] and len(spec["pos"]) == 2:
        tags.append(f"\\pos({spec['pos'][0]},{spec['pos'][1]})")
    if "fontsize" in spec and spec["fontsize"] is not None:
        tags.append(f"\\fs{spec['fontsize']}")

    sx = float(spec.get("scale_x", 100.0))
    sy = float(spec.get("scale_y", 100.0))
    if max_width and max_width > 0:
        est_w = _estimate_visual_width(text, effective_fs)
        if est_w > max_width:
            ratio = max(72.0, 100.0 * max_width / est_w) / 100.0
            sx = min(sx, sx * ratio)
            if spec.get("max_width_mode", "proportional") != "horizontal":
                sy = min(sy, sy * ratio)
    if sx != 100.0 or sy != 100.0:
        if sy != 100.0:
            tags.append(f"\\fscx{sx:.2f}\\fscy{sy:.2f}")
        else:
            tags.append(f"\\fscx{sx:.2f}")

    if "spacing" in spec and spec["spacing"] is not None:
        tags.append(f"\\fsp{spec['spacing']}")
    if "color" in spec and spec["color"]:
        tags.append(f"\\1c{ass_bgr(spec['color'])}")
    if "outline_color" in spec and spec["outline_color"]:
        tags.append(f"\\3c{ass_bgr(spec['outline_color'])}")
    if "outline" in spec and spec["outline"] is not None:
        tags.append(f"\\bord{spec['outline']}")
    if "shadow" in spec and spec["shadow"] is not None:
        tags.append(f"\\shad{spec['shadow']}")
    if "blur" in spec and spec["blur"] is not None:
        tags.append(f"\\blur{spec['blur']}")
    if "angle" in spec and spec["angle"] is not None:
        tags.append(f"\\frz{spec['angle']}")
    extra = spec.get("tags", "")
    tag_str = "".join(tags) + extra
    return f"{{{tag_str}}}" if tag_str else ""


def check_missing_glyphs(
    role: str,
    text: str,
    cmap_cache: dict[str, set[int]],
    fonts_dir: Path,
    fallback_family: str | None = None,
) -> tuple[str, list[str]]:
    """Detect missing non-ASCII glyphs via cmap+loca and wrap them with inline fallback font."""
    if role not in ROLE_TO_STYLE:
        return text, []
    _, family, fname = ROLE_TO_STYLE[role]
    cache_key = str(fonts_dir / fname)
    if cache_key not in cmap_cache:
        cmap_cache[cache_key] = load_font_cmap(fonts_dir / fname)
    cmap = cmap_cache[cache_key]
    if not cmap:
        return text, []

    clean_text = re.sub(r"\{[^}]*\}", "", text).replace(r"\N", "")
    missing = sorted({ch for ch in clean_text if ord(ch) > 127 and ord(ch) not in cmap})
    if not missing or not fallback_family:
        return text, missing

    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i] == "{":
            end = text.find("}", i)
            if end != -1:
                out.append(text[i : end + 1])
                i = end + 1
                continue
        if text[i : i + 2] == r"\N":
            out.append(r"\N")
            i += 2
            continue
        ch = text[i]
        if ord(ch) > 127 and ord(ch) not in cmap:
            out.append(f"{{\\fn{fallback_family}}}{ch}{{\\fn{family}}}")
        else:
            out.append(ch)
        i += 1
    return "".join(out), missing


def _emit_layered_event(
    lines: list[str],
    start: str,
    end: str,
    style_name: str,
    text: str,
    spec: dict[str, Any],
    effective_fs: int,
    max_width: int | None,
    base_layer: int,
    margin_v: int = 0,
    style_margin_v: int = 0,
    default_soft_shadow: dict[str, Any] | None = None,
    default_outer_outline: dict[str, Any] | None = None,
) -> None:
    """Emit layered ASS events: underlay soft_shadow -> mid outer_outline -> top main text."""
    if "soft_shadow" in spec:
        shadow_spec = spec["soft_shadow"]
    else:
        shadow_spec = default_soft_shadow

    if "outer_outline" in spec:
        outer_spec = spec["outer_outline"]
    else:
        outer_spec = default_outer_outline

    # 1. Underlay soft shadow (spread + blur + alpha)
    if isinstance(shadow_spec, dict):
        scolor = shadow_spec.get("color", "000000")
        s_alpha = shadow_spec.get("alpha", "78")
        dx = int(shadow_spec.get("x", 0))
        dy = int(shadow_spec.get("y", 3))
        sh_spec = {
            **spec,
            "color": scolor,
            "outline_color": scolor,
            "outline": shadow_spec.get("spread", 14),
            "blur": shadow_spec.get("blur", 12),
            "shadow": 0,
            "tags": spec.get("tags", "") + f"\\alpha&H{s_alpha}&",
        }
        sh_mv = margin_v
        if "pos" in spec and spec["pos"] and len(spec["pos"]) == 2:
            sh_spec["pos"] = [spec["pos"][0] + dx, spec["pos"][1] + dy]
        elif dy != 0:
            base_mv = margin_v if margin_v > 0 else style_margin_v
            if base_mv > 0:
                sh_mv = max(1, base_mv - dy)
        sh_tags = _build_override_tags(sh_spec, text, effective_fs, max_width)
        sh_layer = max(0, base_layer - (2 if isinstance(outer_spec, dict) else 1))
        lines.append(
            f"Dialogue: {sh_layer},{start},{end},{style_name},,0,0,{sh_mv},,{sh_tags}{text}"
        )

    # 2. Outer outline (e.g. solid black outer stroke behind colored inner stroke)
    if isinstance(outer_spec, dict):
        out_spec = {
            **spec,
            "outline_color": outer_spec.get("color", "000000"),
            "outline": outer_spec.get("width", 10),
            "shadow": 0,
            "blur": 0,
        }
        out_tags = _build_override_tags(out_spec, text, effective_fs, max_width)
        lines.append(
            f"Dialogue: {max(0, base_layer - 1)},{start},{end},{style_name},,0,0,{margin_v},,{out_tags}{text}"
        )

    # 3. Top main glyph layer
    top_tags = _build_override_tags(spec, text, effective_fs, max_width)
    lines.append(
        f"Dialogue: {base_layer},{start},{end},{style_name},,0,0,{margin_v},,{top_tags}{text}"
    )


def _ass_time_to_sec(t: str) -> float:
    h, m, s_cs = t.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s_cs)


def _match_diarize_speaker(
    idx: int,
    start_ass: str,
    end_ass: str,
    diarize_segs: list[dict[str, Any]],
) -> str | None:
    if not diarize_segs:
        return None
    s_t = _ass_time_to_sec(start_ass)
    e_t = _ass_time_to_sec(end_ass)
    mid = 0.5 * (s_t + e_t)

    for seg in diarize_segs:
        if seg.get("id") == idx and abs(float(seg["start"]) - s_t) < 0.3:
            return seg.get("speaker")

    best_ov = 0.0
    best_spk = None
    for seg in diarize_segs:
        ov = min(e_t, float(seg["end"])) - max(s_t, float(seg["start"]))
        if ov > best_ov:
            best_ov = ov
            best_spk = seg.get("speaker")
    if best_ov > 0:
        return best_spk

    nearest = min(
        diarize_segs,
        key=lambda seg: abs(0.5 * (float(seg["start"]) + float(seg["end"])) - mid),
    )
    if abs(0.5 * (float(nearest["start"]) + float(nearest["end"])) - mid) <= 1.0:
        return nearest.get("speaker")
    return None


def build_ass(
    srt_path: Path,
    out_path: Path,
    *,
    ja_srt_path: Path | None = None,
    notes_path: Path | None = None,
    events_path: Path | None = None,
    diarize_path: Path | None = None,
    layout: str = "horizontal",
    preset: str | Path | None = None,
    title: str = "fansubkit Subtitles",
    fonts_dir: Path | str | None = None,
) -> tuple[Path, list[str]]:
    """Compile styled ASS subtitles from SRT + optional preset/events/notes/diarization."""
    resolved_fonts = resolve_fonts_dir(fonts_dir)
    preset_cfg = load_preset(layout=layout, preset=preset)

    events_cfg: dict[str, Any] = {}
    if events_path and events_path.is_file():
        events_cfg = json.loads(events_path.read_text(encoding="utf-8-sig"))

    # Merge top-level layout overrides from events_cfg onto preset_cfg
    for key in (
        "play_res_x",
        "play_res_y",
        "default_margin_v",
        "default_margin_l",
        "default_margin_r",
        "default_fontsize",
        "default_outline",
        "max_width",
        "default_soft_shadow",
        "default_outer_outline",
    ):
        if key in events_cfg:
            preset_cfg[key] = events_cfg[key]

    note_style_defaults: dict[str, Any] = dict(preset_cfg.get("note_style") or {})
    if isinstance(events_cfg.get("note_style"), dict):
        note_style_defaults.update(events_cfg["note_style"])

    speaker_aliases: dict[str, str] = dict(preset_cfg.get("speaker_aliases") or {})
    if isinstance(events_cfg.get("speaker_aliases"), dict):
        speaker_aliases.update(events_cfg["speaker_aliases"])

    speaker_styles: dict[str, dict[str, Any]] = {}
    for spk, cfg in (preset_cfg.get("speaker_styles") or {}).items():
        if isinstance(cfg, dict):
            speaker_styles[spk] = dict(cfg)
    for spk, cfg in (events_cfg.get("speaker_styles") or {}).items():
        if isinstance(cfg, dict):
            if spk in speaker_styles:
                speaker_styles[spk] = {**speaker_styles[spk], **cfg}
            else:
                speaker_styles[spk] = dict(cfg)

    diarize_segs: list[dict[str, Any]] = []
    if diarize_path and diarize_path.is_file():
        d_raw = json.loads(diarize_path.read_text(encoding="utf-8-sig"))
        diarize_segs = d_raw.get("segments", []) if isinstance(d_raw, dict) else d_raw

    overrides = events_cfg.get("overrides", [])
    overlays = events_cfg.get("overlays", [])

    is_vertical = (
        int(preset_cfg.get("play_res_y", 1080)) > int(preset_cfg.get("play_res_x", 1920))
        or preset_cfg.get("layout") == "vertical"
    )
    default_max_width = preset_cfg.get("max_width", 990 if is_vertical else 1760)
    default_soft_shadow = preset_cfg.get("default_soft_shadow")
    default_outer_outline = preset_cfg.get("default_outer_outline")
    base_fs = int(preset_cfg.get("default_fontsize", 84 if is_vertical else 92))
    style_mv = int(preset_cfg.get("default_margin_v", 225 if is_vertical else 92))

    lines = [build_header(preset_cfg, title).rstrip()]
    cmap_cache: dict[str, set[int]] = {}
    missing_warnings: list[str] = []

    for idx, (start, end, text) in enumerate(parse_srt(srt_path), start=1):
        role = "main"
        style_name = "ZhMain"
        margin_v = 0

        # Detect inline speaker prefix [Speaker] or match diarization segments
        speaker_name: str | None = None
        spk_match = re.match(r"^\[([^\]]+)\]\s*(.+)$", text)
        if spk_match:
            speaker_name = spk_match.group(1).strip()
            text = spk_match.group(2).strip()
        elif diarize_segs:
            speaker_name = _match_diarize_speaker(idx, start, end, diarize_segs)

        if speaker_name and speaker_name in speaker_aliases:
            speaker_name = speaker_aliases[speaker_name]

        matched_spec: dict[str, Any] = {}
        if speaker_name and speaker_name in speaker_styles:
            matched_spec = dict(speaker_styles[speaker_name])

        for ov in overrides:
            if (
                ov.get("index") == idx
                or (ov.get("match") and ov["match"] in text)
                or ov.get("start") == start
                or (ov.get("speaker") and speaker_name and ov["speaker"] == speaker_name)
            ):
                matched_spec = {**matched_spec, **ov}
                break

        if matched_spec:
            role = matched_spec.get("role", role)
            if role in ROLE_TO_STYLE:
                style_name = ROLE_TO_STYLE[role][0]
            margin_v = int(matched_spec.get("margin_v", 0))

        eff_fs = int(matched_spec.get("fontsize", base_fs))
        eff_mw = matched_spec.get("max_width", default_max_width)

        fallback = (
            "Source Han Serif SC Heavy"
            if role == "fracture"
            else "Resource Han Rounded CN Heavy"
        )
        checked_text, missing = check_missing_glyphs(
            role, text, cmap_cache, resolved_fonts, fallback_family=fallback
        )
        if missing:
            missing_warnings.append(f"Line #{idx} ({role}): fallback glyphs {''.join(missing)}")

        _emit_layered_event(
            lines=lines,
            start=start,
            end=end,
            style_name=style_name,
            text=checked_text,
            spec=matched_spec,
            effective_fs=eff_fs,
            max_width=eff_mw,
            base_layer=3,
            margin_v=margin_v,
            style_margin_v=style_mv,
            default_soft_shadow=default_soft_shadow,
            default_outer_outline=default_outer_outline,
        )

    if ja_srt_path and ja_srt_path.is_file() and not is_vertical:
        for start, end, text in parse_srt(ja_srt_path):
            lines.append(f"Dialogue: 0,{start},{end},JaSub,,0,0,0,,{text}")

    for ov in overlays:
        role = ov.get("role", "round")
        style_name = (
            ROLE_TO_STYLE[role][0] if role in ROLE_TO_STYLE else ov.get("style", "Screen")
        )
        text = ov["text"].replace("\n", r"\N")
        fallback = (
            "Source Han Serif SC Heavy"
            if role == "fracture"
            else "Resource Han Rounded CN Heavy"
        )
        checked_text, missing = check_missing_glyphs(
            role, text, cmap_cache, resolved_fonts, fallback_family=fallback
        )
        if missing:
            missing_warnings.append(f"Overlay ({role}): fallback glyphs {''.join(missing)}")
        eff_fs = int(ov.get("fontsize", 44))
        eff_mw = ov.get("max_width", default_max_width)
        _emit_layered_event(
            lines=lines,
            start=ov["start"],
            end=ov["end"],
            style_name=style_name,
            text=checked_text,
            spec=ov,
            effective_fs=eff_fs,
            max_width=eff_mw,
            base_layer=int(ov.get("layer", 5)),
            default_soft_shadow=ov.get("soft_shadow"),
            default_outer_outline=ov.get("outer_outline"),
        )

    if notes_path and notes_path.is_file():
        notes_raw = json.loads(notes_path.read_text(encoding="utf-8-sig"))
        notes = notes_raw.get("notes", []) if isinstance(notes_raw, dict) else notes_raw
        for note in notes:
            merged_note = {**note_style_defaults, **note}
            style = merged_note.get("style", "Note")
            text = merged_note["text"].replace("\n", r"\N")
            checked_text, missing = check_missing_glyphs(
                "round_bold",
                text,
                cmap_cache,
                resolved_fonts,
                fallback_family="Resource Han Rounded CN Heavy",
            )
            if missing:
                missing_warnings.append(f"Note: fallback glyphs {''.join(missing)}")
            eff_fs = int(merged_note.get("fontsize", 38))
            _emit_layered_event(
                lines=lines,
                start=merged_note["start"],
                end=merged_note["end"],
                style_name=style,
                text=checked_text,
                spec=merged_note,
                effective_fs=eff_fs,
                max_width=merged_note.get("max_width", default_max_width),
                base_layer=int(merged_note.get("layer", 4)),
                default_soft_shadow=note_style_defaults.get("soft_shadow"),
                default_outer_outline=note_style_defaults.get("outer_outline"),
            )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return out_path, missing_warnings


def _run_ass_cmd(args: argparse.Namespace) -> int:
    if args.list_presets:
        for name, cfg in BUILTIN_PRESETS.items():
            res = f"{cfg['play_res_x']}x{cfg['play_res_y']}"
            print(f"- {name:<12} ({res}): {cfg.get('description', '')}")
        return 0

    if not args.srt or not args.out:
        print("Error: --srt and --out are required unless --list-presets is passed.", file=sys.stderr)
        return 2

    out_path, warnings = build_ass(
        srt_path=args.srt,
        out_path=args.out,
        ja_srt_path=args.ja_srt,
        notes_path=args.notes,
        events_path=args.events,
        diarize_path=args.diarize,
        layout=args.layout,
        preset=args.preset,
        title=args.title,
        fonts_dir=args.fonts_dir,
    )
    print(f"Wrote styled ASS: {out_path}")
    for w in warnings:
        print(f"[glyph-fallback] {w}")
    return 0


def register_ass_subcommand(subparsers: argparse._SubParsersAction) -> None:
    """Register the ``fansubkit ass`` subcommand."""
    parser = subparsers.add_parser(
        "ass",
        help="Compile expressive multi-font ASS subtitles from SRT + presets/events/notes.",
        description=(
            "Build expressive ASS subtitles with 7 emotion font roles, dual-layer outlines, "
            "soft shadows, elastic max_width scaling, speaker color routing, and cmap glyph fallback."
        ),
    )
    parser.add_argument("--srt", type=Path, help="Primary subtitle SRT path (e.g. Chinese)")
    parser.add_argument("--ja-srt", type=Path, default=None, help="Optional secondary Japanese SRT for bilingual horizontal layout")
    parser.add_argument("--notes", type=Path, default=None, help="Optional translator notes JSON")
    parser.add_argument("--events", type=Path, default=None, help="Optional style overrides & on-screen signs JSON")
    parser.add_argument("--diarize", type=Path, default=None, help="Optional speaker diarization / speakers_map JSON")
    parser.add_argument("--out", type=Path, help="Output ASS path")
    parser.add_argument(
        "--layout",
        choices=list(BUILTIN_PRESETS.keys()),
        default="horizontal",
        help="Built-in layout preset (default: horizontal)",
    )
    parser.add_argument(
        "--preset",
        default=None,
        help="Built-in preset name (vertical|horizontal|radio-duo) or path to a custom preset JSON file",
    )
    parser.add_argument(
        "--fonts-dir",
        type=Path,
        default=None,
        help="Directory containing .ttf/.otf font files (default: $FANSUBKIT_FONTS_DIR or ./fonts)",
    )
    parser.add_argument("--title", default="fansubkit Subtitles", help="ASS Script Info Title")
    parser.add_argument("--list-presets", action="store_true", help="List built-in presets and exit")
    parser.set_defaults(func=_run_ass_cmd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fansubkit-ass")
    sub = parser.add_subparsers(dest="cmd", required=True)
    register_ass_subcommand(sub)
    args = parser.parse_args(["ass", *(argv if argv is not None else sys.argv[1:])])
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
