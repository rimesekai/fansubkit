#!/usr/bin/env python3
"""Generate the zero-copyright 16:9 Before/After showcase image for fansubkit.

Renders:
1. A procedurally synthesized midnight radio studio background (no copyrighted footage).
2. LEFT panel: plain default SRT subtitle burned via FFmpeg.
3. RIGHT panel: real ``fansubkit ass`` output (Resource Han Rounded CN Heavy, dual-layer
   colored inner + crisp black outer stroke, subtle soft shadow, expressive emotion cue,
   and top-left logo-safe translator note) burned via FFmpeg.
4. Bottom 3 detail cards rendered via real ``fansubkit ass`` + FFmpeg:
   - Multi-speaker signature color routing (Kamitsubaki V.W.P + Guiano + silver-gray Staff)
   - Expressive emotion font switching (mincho / marker / brush / fracture with cmap fallback)
   - 1:1 close-up of dual-layer stroke + logo-safe translator note

Usage:
    python examples/generate_showcase.py --fonts-dir fonts
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from fansubkit.ass import build_ass, resolve_fonts_dir  # noqa: E402


def _load_ui_font(fonts_dir: Path, filename: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        fonts_dir / filename,
        fonts_dir / "ResourceHanRoundedCN-Bold.ttf",
        fonts_dir / "ResourceHanRoundedCN-Heavy.ttf",
        Path("C:/Windows/Fonts/msyhbd.ttc"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for p in candidates:
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _make_studio_background(width: int = 1920, height: int = 1080, fonts_dir: Path | None = None) -> Image.Image:
    """Create a rich, dark midnight radio studio 16:9 frame (100% synthetic)."""
    bg = Image.new("RGB", (width, height), (11, 15, 28))
    draw = ImageDraw.Draw(bg)

    # Vertical deep midnight-indigo gradient
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(12 + 18 * math.sin(t * math.pi * 0.85))
        g = int(17 + 16 * (1.0 - abs(t - 0.45)))
        b = int(34 + 34 * math.sin(t * math.pi * 0.75))
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Soft stage bokeh glows
    glow_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    orbs = [
        (330, 380, 290, (77, 166, 255, 58)),    # Cyan stage wash left
        (1580, 390, 310, (255, 159, 46, 54)),   # Amber stage wash right
        (960, 260, 360, (168, 107, 255, 36)),   # Violet top center halo
        (1420, 720, 240, (255, 133, 179, 34)),  # Sakura subtle accent
        (520, 760, 220, (77, 166, 255, 30)),
    ]
    for cx, cy, rad, col in orbs:
        gdraw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=95))

    # Subtle bokeh dust circles
    bokeh = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    bdraw = ImageDraw.Draw(bokeh)
    dots = [
        (210, 210, 28, (130, 200, 255, 42)),
        (1680, 215, 34, (255, 195, 110, 40)),
        (1240, 295, 22, (255, 155, 200, 38)),
        (690, 320, 18, (150, 210, 255, 36)),
        (1510, 620, 26, (255, 185, 105, 32)),
        (380, 650, 20, (140, 195, 255, 32)),
    ]
    for cx, cy, rad, col in dots:
        bdraw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)
    bokeh = bokeh.filter(ImageFilter.GaussianBlur(radius=10))

    canvas = Image.alpha_composite(bg.convert("RGBA"), glow_layer)
    canvas = Image.alpha_composite(canvas, bokeh)

    # Subtle studio grid & equalizer bars
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    # Center studio waveform visualizer
    bar_count = 36
    bar_w = 10
    gap = 12
    total_w = bar_count * (bar_w + gap) - gap
    start_x = (width - total_w) // 2
    base_y = 595
    for i in range(bar_count):
        dist = abs(i - bar_count / 2.0) / (bar_count / 2.0)
        amp = int((1.0 - dist * 0.72) * (64 + 42 * abs(math.sin(i * 0.65))))
        x0 = start_x + i * (bar_w + gap)
        col = (77, 166, 255, 88) if i < bar_count // 2 else (255, 159, 46, 82)
        odraw.rounded_rectangle((x0, base_y - amp, x0 + bar_w, base_y + amp // 3), radius=4, fill=col)

    # Outer sleek radio broadcast frame
    odraw.rounded_rectangle((36, 32, width - 36, height - 32), radius=24, outline=(255, 255, 255, 28), width=2)

    # Top-center show title pill (deliberately placed where default top-center notes collide!)
    pill_w, pill_h = 560, 68
    px0 = (width - pill_w) // 2
    py0 = 56
    odraw.rounded_rectangle(
        (px0, py0, px0 + pill_w, py0 + pill_h),
        radius=34,
        fill=(18, 25, 48, 210),
        outline=(110, 175, 255, 120),
        width=2,
    )

    # Top-left channel bar (above the top-left translator note safe zone y=360)
    odraw.rounded_rectangle(
        (58, 62, 378, 122),
        radius=14,
        fill=(245, 196, 62, 225),
    )

    # Top-right ON AIR badge
    odraw.rounded_rectangle(
        (width - 238, 62, width - 58, 122),
        radius=14,
        fill=(28, 32, 48, 215),
        outline=(255, 92, 108, 180),
        width=2,
    )
    odraw.ellipse((width - 216, 81, width - 194, 103), fill=(255, 76, 94, 255))

    # Two minimal radio speaker medallions (Left active glowing cyan, Right standby warm amber)
    # Left Host A (Active speaker light-up ring)
    lx, ly, lr = 640, 535, 114
    for ring_r, alpha in ((lr + 26, 42), (lr + 14, 95), (lr + 6, 220)):
        odraw.ellipse(
            (lx - ring_r, ly - ring_r, lx + ring_r, ly + ring_r),
            outline=(77, 166, 255, alpha),
            width=5 if ring_r == lr + 6 else 4,
        )
    odraw.ellipse((lx - lr, ly - lr, lx + lr, ly + lr), fill=(24, 38, 68, 235), outline=(180, 225, 255, 200), width=3)
    # Subtle avatar silhouette inside Host A
    odraw.ellipse((lx - 32, ly - 50, lx + 32, ly + 14), fill=(115, 188, 255, 210))
    odraw.pieslice((lx - 66, ly + 20, lx + 66, ly + 124), 180, 360, fill=(115, 188, 255, 190))

    # Right Host B (Dimmed standby ring)
    rx, ry, rr = 1280, 535, 108
    odraw.ellipse(
        (rx - rr - 6, ry - rr - 6, rx + rr + 6, ry + rr + 6),
        outline=(255, 159, 46, 85),
        width=3,
    )
    odraw.ellipse((rx - rr, ry - rr, rx + rr, ry + rr), fill=(26, 28, 44, 220), outline=(180, 145, 105, 110), width=2)
    odraw.ellipse((rx - 30, ry - 46, rx + 30, ry + 14), fill=(190, 145, 105, 130))
    odraw.pieslice((rx - 62, ry + 20, rx + 62, ry + 118), 180, 360, fill=(190, 145, 105, 115))

    # Bottom subtle scrim for clean subtitle contrast
    for y in range(height - 340, height):
        frac = (y - (height - 340)) / 340.0
        alpha = int(170 * (frac ** 1.4))
        odraw.line([(0, y), (width, y)], fill=(6, 9, 18, alpha))

    canvas = Image.alpha_composite(canvas, overlay)
    tdraw = ImageDraw.Draw(canvas)

    f_dir = fonts_dir or Path(".")
    font_title = _load_ui_font(f_dir, "ResourceHanRoundedCN-Heavy.ttf", 30)
    font_bar = _load_ui_font(f_dir, "ResourceHanRoundedCN-Heavy.ttf", 26)
    font_tag = _load_ui_font(f_dir, "ResourceHanRoundedCN-Bold.ttf", 24)

    tdraw.text((width // 2, py0 + pill_h // 2), "MIDNIGHT RADIO  ·  EP.042", fill=(235, 244, 255), font=font_title, anchor="mm")
    tdraw.text((218, 92), "深夜话题 · 现场造梗", fill=(22, 24, 34), font=font_bar, anchor="mm")
    tdraw.text((width - 134, 92), "ON AIR", fill=(255, 232, 236), font=font_bar, anchor="mm")

    # Speaker name plates beneath medallions
    tdraw.rounded_rectangle((lx - 96, ly + 132, lx + 96, ly + 174), radius=18, fill=(25, 45, 82, 225), outline=(77, 166, 255, 220), width=2)
    tdraw.text((lx, ly + 153), "Host A · 理芽", fill=(235, 246, 255), font=font_tag, anchor="mm")

    tdraw.rounded_rectangle((rx - 102, ry + 128, rx + 102, ry + 170), radius=18, fill=(32, 30, 44, 200), outline=(255, 159, 46, 130), width=2)
    tdraw.text((rx, ry + 149), "Host B · Guiano", fill=(210, 200, 190), font=font_tag, anchor="mm")

    return canvas.convert("RGB")


def _burn_ass_on_image(bg_png: Path, ass_path: Path, fonts_dir: Path, out_png: Path, timestamp: float = 2.0) -> None:
    """Burn an ASS file onto a single still frame using FFmpeg with safe relative paths."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found on PATH — required to render showcase frames.")

    work_dir = ass_path.parent
    local_fonts = work_dir / "_fonts_link"
    if not local_fonts.exists():
        # Copy only .ttf/.otf to a local temp subdir so relative fontsdir works across drives on Windows
        local_fonts.mkdir(parents=True, exist_ok=True)
        for fp in fonts_dir.iterdir():
            if fp.is_file() and fp.suffix.lower() in {".ttf", ".otf"}:
                shutil.copy2(fp, local_fonts / fp.name)

    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-loop",
        "1",
        "-t",
        f"{timestamp + 1.0:.2f}",
        "-i",
        str(bg_png.resolve()),
        "-ss",
        f"{timestamp:.2f}",
        "-vf",
        f"ass={ass_path.name}:fontsdir={local_fonts.name}",
        "-frames:v",
        "1",
        str(out_png.resolve()),
    ]
    subprocess.run(cmd, cwd=str(work_dir), check=True)


def _write_plain_before_ass(path: Path) -> None:
    """Write a deliberately plain, unstyled default SRT-like ASS for the Left (Before) panel."""
    content = """[Script Info]
Title: Plain Default SRT
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,52,&H00FFFFFF,&H000000FF,&H00202020,&H80000000,0,0,0,0,100,100,0,0,1,1.6,1.2,2,40,40,68,1
Style: PlainNote,Microsoft YaHei,36,&H00FFFFFF,&H000000FF,&H00202020,&H80000000,0,0,0,0,100,100,0,0,1,1.4,1.0,8,40,40,56,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,PlainNote,,0,0,0,,注：日语「管楽器」与拟声词「カン（叮当）」谐音，是节目中现场玩出的三层双关梗。
Dialogue: 0,0:00:00.00,0:00:05.00,Default,,0,0,0,,[理芽] 喂！那个明明就是我的新发明好不好！
"""
    path.write_text(content, encoding="utf-8-sig")


def _make_card_bg(w: int, h: int, tint_rgb: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGB", (w, h), (15, 20, 34))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(14 + tint_rgb[0] * 0.08 * (1.0 - t))
        g = int(19 + tint_rgb[1] * 0.08 * (1.0 - t))
        b = int(32 + tint_rgb[2] * 0.10 * (1.0 - t))
        draw.line([(0, y), (w, y)], fill=(r, g, b))
    return img


def _render_feature_cards(tmp: Path, fonts_dir: Path, preset_path: Path, after_frame: Image.Image) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Render 3 bottom feature cards using REAL fansubkit ass + FFmpeg."""
    card_w, card_h = 596, 404

    # --- Card 1: Multi-Speaker Color Routing (Kamitsubaki V.W.P + Guiano + Staff) ---
    c1_bg = tmp / "card1_bg.png"
    _make_card_bg(card_w, card_h, (77, 166, 255)).save(c1_bg)
    c1_srt = tmp / "card1.srt"
    c1_srt.write_text(
        "1\n00:00:00,000 --> 00:00:05,000\n[花谱] 下次公演一起吹叮当乐器吧！\n\n"
        "2\n00:00:00,000 --> 00:00:05,000\n[理芽] 欢迎收听今晚的深夜电台！\n\n"
        "3\n00:00:00,000 --> 00:00:05,000\n[Guiano] 谁把管乐器念成叮当乐器了？\n\n"
        "4\n00:00:00,000 --> 00:00:05,000\n[Staff] （画外）导演已记入黑历史档案。\n",
        encoding="utf-8",
    )
    c1_events = tmp / "card1_events.json"
    c1_events.write_text(
        json.dumps(
            {
                "play_res_x": card_w,
                "play_res_y": card_h,
                "overrides": [
                    {"index": 1, "fontsize": 31, "max_width": 440, "align": 4, "pos": [132, 118]},
                    {"index": 2, "fontsize": 31, "max_width": 440, "align": 4, "pos": [132, 194]},
                    {"index": 3, "fontsize": 31, "max_width": 440, "align": 4, "pos": [132, 270]},
                    {"index": 4, "fontsize": 29, "max_width": 440, "align": 4, "pos": [132, 344]},
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    c1_ass = tmp / "card1.ass"
    build_ass(c1_srt, c1_ass, events_path=c1_events, preset=preset_path, fonts_dir=fonts_dir)
    c1_out = tmp / "card1_out.png"
    _burn_ass_on_image(c1_bg, c1_ass, fonts_dir, c1_out, timestamp=2.0)

    # --- Card 2: Expressive Emotion Fonts (mincho / marker / brush / fracture + cmap fallback) ---
    c2_bg = tmp / "card2_bg.png"
    _make_card_bg(card_w, card_h, (255, 133, 179)).save(c2_bg)
    c2_srt = tmp / "card2.srt"
    c2_srt.write_text(
        "1\n00:00:00,000 --> 00:00:05,000\n致敬舞台上的每一束微光\n\n"
        "2\n00:00:00,000 --> 00:00:05,000\n绝对不可能是我嘴瓢！！\n\n"
        "3\n00:00:00,000 --> 00:00:05,000\n一击必杀 · 现场造梗\n\n"
        "4\n00:00:00,000 --> 00:00:05,000\n黑历史永久封印中……\n",
        encoding="utf-8",
    )
    c2_events = tmp / "card2_events.json"
    c2_events.write_text(
        json.dumps(
            {
                "play_res_x": card_w,
                "play_res_y": card_h,
                "default_soft_shadow": {"color": "000000", "alpha": "B8", "spread": 6, "blur": 4, "x": 0, "y": 2},
                "default_outer_outline": {"color": "000000", "width": 4.5},
                "overrides": [
                    {
                        "index": 1,
                        "role": "mincho",
                        "fontsize": 33,
                        "max_width": 440,
                        "align": 4,
                        "pos": [140, 118],
                        "color": "FFF8EE",
                        "outline_color": "7A8CA8",
                        "outline": 2.6,
                    },
                    {
                        "index": 2,
                        "role": "marker",
                        "fontsize": 34,
                        "max_width": 440,
                        "align": 4,
                        "pos": [140, 194],
                        "color": "FFF099",
                        "outline_color": "FF4D4D",
                        "outline": 3.0,
                    },
                    {
                        "index": 3,
                        "role": "brush",
                        "fontsize": 42,
                        "max_width": 440,
                        "align": 4,
                        "pos": [140, 272],
                        "color": "FFFFFF",
                        "outline_color": "FF85B3",
                        "outline": 3.0,
                    },
                    {
                        "index": 4,
                        "role": "fracture",
                        "fontsize": 35,
                        "max_width": 440,
                        "align": 4,
                        "pos": [140, 346],
                        "color": "F2ECFF",
                        "outline_color": "A86BFF",
                        "outline": 2.8,
                    },
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    c2_ass = tmp / "card2.ass"
    build_ass(c2_srt, c2_ass, events_path=c2_events, layout="horizontal", fonts_dir=fonts_dir)
    c2_out = tmp / "card2_out.png"
    _burn_ass_on_image(c2_bg, c2_ass, fonts_dir, c2_out, timestamp=2.0)

    # --- Card 3: 1:1 Native Aspect-Locked Zoom of Dual-Stroke Subtitle + Top-Left Logo-Safe Note ---
    c3 = _make_card_bg(card_w, card_h, (168, 107, 255))
    # Crop 1:1 native translator note region from after_frame (pure clean top-left safe zone y=165..275)
    note_crop = after_frame.crop((44, 168, 600, 276))  # exact 556x108 (1:1 pixels, zero distortion)
    c3.paste(note_crop, (20, 98))
    # Crop full main subtitle and scale proportionally (zero aspect distortion, zero clipped chars)
    raw_sub = after_frame.crop((535, 812, 1385, 938))  # 850x126
    sub_w = 548
    sub_h = round(raw_sub.height * (sub_w / raw_sub.width))
    sub_crop = raw_sub.resize((sub_w, sub_h), Image.Resampling.LANCZOS)
    sub_box = Image.new("RGB", (556, 118), (11, 15, 28))
    sub_box.paste(sub_crop, (4, (118 - sub_h) // 2))
    c3.paste(sub_box, (20, 250))

    cdraw = ImageDraw.Draw(c3)
    cdraw.rounded_rectangle((20, 98, 576, 206), radius=8, outline=(130, 185, 255, 130), width=2)
    cdraw.rounded_rectangle((20, 250, 576, 368), radius=8, outline=(77, 166, 255, 180), width=2)
    f_small = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Bold.ttf", 19)
    cdraw.text((24, 72), "Top-Left Logo-Safe Translator Note (1:1 pixels)", fill=(182, 205, 238), font=f_small)
    cdraw.text((24, 224), "3-Layer Stack: Shadow + Outer Black + Color Inner", fill=(182, 205, 238), font=f_small)

    # Add crisp speaker & font-role pill labels on Card 1 and Card 2
    c1_img = Image.open(c1_out).convert("RGB")
    c1_draw = ImageDraw.Draw(c1_img)
    f_pill = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Bold.ttf", 18)
    for y_mid, label, col in (
        (118, "花谱", (255, 133, 179)),
        (194, "理芽", (77, 166, 255)),
        (270, "Guiano", (255, 159, 46)),
        (344, "Staff", (155, 166, 178)),
    ):
        c1_draw.rounded_rectangle((18, y_mid - 16, 114, y_mid + 16), radius=8, fill=(24, 32, 52), outline=col, width=2)
        c1_draw.text((66, y_mid), label, fill=col, font=f_pill, anchor="mm")

    c2_img = Image.open(c2_out).convert("RGB")
    c2_draw = ImageDraw.Draw(c2_img)
    for y_mid, label, col in (
        (118, "mincho", (180, 198, 225)),
        (194, "marker", (255, 130, 110)),
        (272, "brush", (255, 145, 190)),
        (346, "fracture", (190, 145, 255)),
    ):
        c2_draw.rounded_rectangle((18, y_mid - 16, 122, y_mid + 16), radius=8, fill=(24, 32, 52), outline=col, width=2)
        c2_draw.text((70, y_mid), label, fill=col, font=f_pill, anchor="mm")

    return c1_img, c2_img, c3


def generate_showcase(fonts_dir: Path, out_path: Path) -> Path:
    preset_path = REPO_ROOT / "examples" / "presets" / "kamitsubaki_vwp.json"
    if not preset_path.is_file():
        raise FileNotFoundError(f"Missing preset: {preset_path}")

    with tempfile.TemporaryDirectory(prefix="fansubkit_showcase_") as tmp_str:
        tmp = Path(tmp_str)

        # 1. Generate synthetic 1920x1080 radio studio background
        studio_bg = _make_studio_background(1920, 1080, fonts_dir=fonts_dir)
        bg_png = tmp / "studio_bg.png"
        studio_bg.save(bg_png)

        # 2. Burn BEFORE (plain default SRT)
        before_ass = tmp / "before.ass"
        _write_plain_before_ass(before_ass)
        before_png = tmp / "before_frame.png"
        _burn_ass_on_image(bg_png, before_ass, fonts_dir, before_png, timestamp=2.0)

        # 3. Burn AFTER using REAL fansubkit ass + kamitsubaki_vwp.json
        after_srt = tmp / "after.srt"
        after_srt.write_text(
            "1\n00:00:00,000 --> 00:00:05,000\n[理芽] 喂！那个明明就是我的新发明好不好！\n",
            encoding="utf-8",
        )
        after_events = tmp / "after_events.json"
        after_events.write_text(
            json.dumps(
                {
                    "overlays": [
                        {
                            "start": "0:00:00.00",
                            "end": "0:00:05.00",
                            "role": "brush",
                            "text": "急了！",
                            "align": 5,
                            "pos": [1535, 315],
                            "fontsize": 104,
                            "angle": -7,
                            "color": "FF5C77",
                            "outline_color": "FFFFFF",
                            "outline": 4.5,
                            "outer_outline": {"color": "1A0912", "width": 8.0},
                            "soft_shadow": {
                                "color": "000000",
                                "alpha": "90",
                                "spread": 10,
                                "blur": 8,
                                "x": 0,
                                "y": 4,
                            },
                        }
                    ]
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        after_notes = tmp / "after_notes.json"
        after_notes.write_text(
            json.dumps(
                [
                    {
                        "start": "0:00:00.00",
                        "end": "0:00:05.00",
                        "pos": [58, 182],
                        "text": "注：日语「管楽器」与拟声词「カン（叮当）」谐音，\n是节目中现场玩出的三层双关梗。",
                    }
                ],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        after_ass = tmp / "after.ass"
        _, warnings = build_ass(
            srt_path=after_srt,
            out_path=after_ass,
            events_path=after_events,
            notes_path=after_notes,
            preset=preset_path,
            fonts_dir=fonts_dir,
            title="fansubkit Showcase",
        )
        for w in warnings:
            print(f"[showcase glyph-fallback] {w}")

        after_png = tmp / "after_frame.png"
        _burn_ass_on_image(bg_png, after_ass, fonts_dir, after_png, timestamp=2.0)

        before_img = Image.open(before_png).convert("RGB")
        after_img = Image.open(after_png).convert("RGB")

        # 4. Render 3 bottom native-res detail cards via real fansubkit ass + FFmpeg
        card1, card2, card3 = _render_feature_cards(tmp, fonts_dir, preset_path, after_img)

        # 5. Compose final 1920x1080 hero comparison card
        canvas = Image.new("RGB", (1920, 1080), (9, 12, 22))
        draw = ImageDraw.Draw(canvas)

        # Header bar
        f_brand = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Heavy.ttf", 34)
        f_sub = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Bold.ttf", 22)
        f_badge = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Heavy.ttf", 22)
        f_card_t = _load_ui_font(fonts_dir, "ResourceHanRoundedCN-Heavy.ttf", 23)

        draw.text((40, 42), "fansubkit", fill=(102, 188, 255), font=f_brand, anchor="lm")
        draw.text(
            (238, 43),
            "Expressive ASS Typography Showcase  ·  Resource Han Rounded CN Heavy + 7 Emotion Fonts",
            fill=(206, 218, 240),
            font=f_sub,
            anchor="lm",
        )

        # Main Before / After 16:9 panels (each 912x513)
        pw, ph = 912, 513
        left_panel = before_img.resize((pw, ph), Image.Resampling.LANCZOS)
        right_panel = after_img.resize((pw, ph), Image.Resampling.LANCZOS)

        y_main = 122
        x_left = 40
        x_right = 968

        # Section labels above panels
        draw.rounded_rectangle((x_left, 80, x_left + 356, 114), radius=10, fill=(58, 32, 42))
        draw.text((x_left + 16, 97), "BEFORE  ·  Plain Default SRT", fill=(255, 178, 188), font=f_badge, anchor="lm")

        draw.rounded_rectangle((x_right, 80, x_right + 506, 114), radius=10, fill=(20, 56, 86))
        draw.text((x_right + 16, 97), "AFTER  ·  fansubkit ass (Layered Preset)", fill=(135, 224, 255), font=f_badge, anchor="lm")

        canvas.paste(left_panel, (x_left, y_main))
        canvas.paste(right_panel, (x_right, y_main))
        draw.rectangle((x_left, y_main, x_left + pw, y_main + ph), outline=(92, 62, 74), width=2)
        draw.rectangle((x_right, y_main, x_right + pw, y_main + ph), outline=(77, 166, 255), width=3)

        # Bottom 3 feature cards (y=654..1058)
        y_cards = 654
        card_specs = [
            (40, card1, "01 · Multi-Speaker Signature Colors", (77, 166, 255)),
            (662, card2, "02 · 7 Emotion Font Roles + cmap Fallback", (255, 133, 179)),
            (1284, card3, "03 · Logo-Safe Note & Dual-Stroke 1:1", (168, 107, 255)),
        ]
        for cx, card_img, heading, accent in card_specs:
            canvas.paste(card_img, (cx, y_cards))
            draw.rectangle((cx, y_cards, cx + 596, y_cards + 404), outline=(56, 68, 96), width=2)
            draw.rectangle((cx, y_cards, cx + 596, y_cards + 48), fill=(18, 24, 42))
            draw.rectangle((cx, y_cards, cx + 6, y_cards + 48), fill=accent)
            draw.text((cx + 20, y_cards + 24), heading, fill=(235, 242, 255), font=f_card_t, anchor="lm")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="JPEG", quality=93, subsampling=0)
        return out_path


def generate_real_showcase(
    *,
    before_paths: list[Path],
    after_paths: list[Path],
    out_path: Path,
    fonts_dir: Path | None = None,
) -> Path:
    """Compose a clean light-card Before/After showcase from real video frames."""
    if not before_paths or len(before_paths) != len(after_paths):
        raise ValueError("Provide an equal, non-empty number of --before and --after frame images.")

    pad_outer = 36
    card_gap = 32
    card_pad = 20
    header_h = 54
    header_gap = 16
    row_gap = 18
    sub_gap = 18
    col_w = 1000

    # Group landscape (w >= h) as full-width rows and portrait (h > w) in pairs
    pairs = list(zip(before_paths, after_paths))
    rows: list[list[tuple[Path, Path]]] = []
    portrait_buf: list[tuple[Path, Path]] = []
    for bp, ap in pairs:
        with Image.open(bp) as im:
            is_portrait = im.height > im.width
        if is_portrait:
            portrait_buf.append((bp, ap))
            if len(portrait_buf) == 2:
                rows.append(portrait_buf)
                portrait_buf = []
        else:
            if portrait_buf:
                rows.append(portrait_buf)
                portrait_buf = []
            rows.append([(bp, ap)])
    if portrait_buf:
        rows.append(portrait_buf)

    # Calculate row heights
    row_heights: list[int] = []
    for row in rows:
        if len(row) == 2:
            sw = (col_w - sub_gap) // 2
            row_heights.append(round(sw * 16 / 9))
        else:
            with Image.open(row[0][0]) as im:
                ratio = im.height / max(1, im.width)
            row_heights.append(round(col_w * ratio))

    card_w = col_w + card_pad * 2
    card_h = card_pad + header_h + header_gap + sum(row_heights) + row_gap * max(0, len(rows) - 1) + card_pad
    canvas_w = pad_outer * 2 + card_w * 2 + card_gap
    canvas_h = pad_outer * 2 + card_h

    canvas = Image.new("RGB", (canvas_w, canvas_h), (244, 246, 249))
    draw = ImageDraw.Draw(canvas)
    hdr_font = _load_ui_font(fonts_dir or Path("."), "ResourceHanRoundedCN-Bold.ttf", 26)

    def _paste_rounded(path: Path, x: int, y: int, w: int, h: int, radius: int = 10) -> None:
        im = Image.open(path).convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
        canvas.paste(im, (x, y), mask)
        draw.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=(214, 220, 230), width=2)

    specs = [
        (pad_outer, 0, "Before  (Original Japanese)", (234, 238, 244), (36, 44, 58)),
        (pad_outer + card_w + card_gap, 1, "After  (fansubkit Output)", (228, 241, 254), (21, 96, 189)),
    ]
    for col_x, side_idx, title, hdr_bg, hdr_fg in specs:
        x0, y0 = col_x, pad_outer
        draw.rounded_rectangle([x0, y0, x0 + card_w, y0 + card_h], radius=18, fill=(255, 255, 255), outline=(221, 227, 236), width=2)
        hx0, hy0 = x0 + card_pad, y0 + card_pad
        hx1, hy1 = x0 + card_w - card_pad, hy0 + header_h
        draw.rounded_rectangle([hx0, hy0, hx1, hy1], radius=12, fill=hdr_bg)
        draw.text(((hx0 + hx1) // 2, (hy0 + hy1) // 2), title, font=hdr_font, fill=hdr_fg, anchor="mm")

        cur_y = hy1 + header_gap
        for row, rh in zip(rows, row_heights):
            if len(row) == 2:
                sw = (col_w - sub_gap) // 2
                _paste_rounded(row[0][side_idx], hx0, cur_y, sw, rh)
                _paste_rounded(row[1][side_idx], hx0 + sw + sub_gap, cur_y, sw, rh)
            else:
                _paste_rounded(row[0][side_idx], hx0, cur_y, col_w, rh)
            cur_y += rh + row_gap

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="JPEG", quality=91, optimize=True)
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate fansubkit Before/After showcase image.")
    parser.add_argument(
        "--mode",
        choices=("synthetic", "real"),
        default="synthetic",
        help="synthetic: procedural midnight radio card; real: light-card grid from real frames",
    )
    parser.add_argument(
        "--before",
        nargs="+",
        type=Path,
        default=None,
        help="Original frame image paths (used with --mode real)",
    )
    parser.add_argument(
        "--after",
        nargs="+",
        type=Path,
        default=None,
        help="Fansubbed frame image paths matching --before order (used with --mode real)",
    )
    parser.add_argument(
        "--fonts-dir",
        type=Path,
        default=None,
        help="Path to SIL OFL 1.1 fonts directory (default: $FANSUBKIT_FONTS_DIR or ./fonts)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "docs" / "assets" / "showcase_before_after.jpg",
        help="Output JPEG path (default: docs/assets/showcase_before_after.jpg)",
    )
    args = parser.parse_args()

    if args.mode == "real":
        if not args.before or not args.after:
            print("Error: --before and --after are required in --mode real.", file=sys.stderr)
            return 2
        out = generate_real_showcase(
            before_paths=args.before,
            after_paths=args.after,
            out_path=args.out,
            fonts_dir=resolve_fonts_dir(args.fonts_dir) if args.fonts_dir else None,
        )
        print(f"Generated real showcase image: {out}")
        return 0

    fonts_dir = resolve_fonts_dir(args.fonts_dir)
    if not fonts_dir.is_dir():
        alt = REPO_ROOT.parent / "fonts"
        if alt.is_dir():
            fonts_dir = alt
        else:
            print(
                f"Error: fonts directory not found: {fonts_dir}\n"
                "Run `python scripts/download_fonts.py --dir fonts` or pass --fonts-dir <dir>.",
                file=sys.stderr,
            )
            return 1

    out = generate_showcase(fonts_dir=fonts_dir, out_path=args.out)
    print(f"Generated showcase image: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
