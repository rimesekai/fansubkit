"""Tests for fansubkit v0.2.0 features: `loupe`, `sample`, and showcase `--mode real`."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

import pytest

from fansubkit.cli import main
from fansubkit.loupe import LoupeSession, create_loupe_server
from fansubkit.sampler import sample_image_caption_style, sample_video_caption_style

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_sampler_detects_fill_outline_and_safe_pos(tmp_path):
    np = pytest.importorskip("numpy")
    PIL = pytest.importorskip("PIL.Image")
    ImageDraw = pytest.importorskip("PIL.ImageDraw")

    img = PIL.new("RGB", (1280, 720), (30, 38, 56))
    draw = ImageDraw.Draw(img)
    # Draw synthetic white-filled text bar with vivid pink outline near bottom
    draw.rectangle((360, 560, 920, 620), fill=(255, 100, 160))
    draw.rectangle((372, 572, 908, 608), fill=(255, 255, 255))
    frame_path = tmp_path / "caption_frame.png"
    img.save(frame_path)

    res = sample_image_caption_style(frame_path, region="bottom", placement="above")
    assert res["frame_size"] == [1280, 720]
    assert res["auto_detected_roi"] is True
    assert res["sampled"]["fill_hex"].upper() == "#FFFFFF"
    snippet = res["events_override_snippet"]
    assert snippet["align"] == 2
    assert snippet["pos"][0] == 640
    assert snippet["pos"][1] < res["caption_bounds_y"][0]
    assert 28 <= snippet["fontsize"] <= 140

    # Manual ROI & below placement
    res_below = sample_image_caption_style(
        frame_path, roi=(350, 550, 580, 80), placement="below", scale_ratio=0.9
    )
    assert res_below["auto_detected_roi"] is False
    assert res_below["events_override_snippet"]["align"] == 8
    assert res_below["events_override_snippet"]["pos"][1] > res_below["caption_bounds_y"][1]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_loupe_http_endpoints_and_live_edit_end_to_end(tmp_path):
    pytest.importorskip("PIL.Image")
    video = tmp_path / "test.mp4"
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
            "color=c=#182438:s=640x360:d=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
    )
    srt = tmp_path / "sub.srt"
    srt.write_text(
        "1\n00:00:00,200 --> 00:00:01,500\n[理芽] 测试第一句字幕！\n\n"
        "2\n00:00:01,600 --> 00:00:02,800\n[Guiano] 测试第二句字幕！\n",
        encoding="utf-8",
    )
    events_path = tmp_path / "events.json"
    notes_path = tmp_path / "notes.json"
    fonts_dir = tmp_path / "fonts"
    fonts_dir.mkdir()

    session = LoupeSession(
        video=video,
        srt=srt,
        preset="radio-duo",
        events_path=events_path,
        notes_path=notes_path,
        fonts_dir=fonts_dir,
    )
    server = create_loupe_server(session, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # 1. SPA HTML
        with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "fansubkit loupe" in html

        # 2. Initial state
        with urllib.request.urlopen(f"{base}/api/state", timeout=5) as resp:
            state = json.loads(resp.read().decode("utf-8"))
            assert len(state["cues"]) == 2
            old_hash = state["ass_hash"]

        # 3. Before & After frame endpoints return valid JPEG bytes
        for mode in ("before", "after"):
            with urllib.request.urlopen(f"{base}/api/frame?t=0.8&mode={mode}&w=480", timeout=15) as resp:
                assert resp.status == 200
                data = resp.read()
                assert data[:2] == b"\xff\xd8"

        # 4. Save events.json override -> triggers recompile & updates ass_hash
        new_events = {"overrides": [{"index": 1, "color": "FFE082", "fontsize": 72}], "overlays": []}
        req = urllib.request.Request(
            f"{base}/api/events",
            data=json.dumps(new_events).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            updated = json.loads(resp.read().decode("utf-8"))
            assert updated["ass_hash"] != old_hash
        assert events_path.is_file()

        # 5. Save notes.json -> persists cleanly
        new_notes = [{"start": "0:00:00.20", "end": "0:00:02.00", "text": "注：测试注释"}]
        req_n = urllib.request.Request(
            f"{base}/api/notes",
            data=json.dumps(new_notes, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_n, timeout=5) as resp:
            updated_n = json.loads(resp.read().decode("utf-8"))
            assert len(updated_n["notes"]) == 1
        assert notes_path.is_file()

        # 6. Sample endpoint works on live frame
        with urllib.request.urlopen(f"{base}/api/sample?t=0.8", timeout=15) as resp:
            sampled = json.loads(resp.read().decode("utf-8"))
            assert "events_override_snippet" in sampled

        # 7. Export .ass endpoint returns compiled ASS containing our note
        with urllib.request.urlopen(f"{base}/api/export.ass", timeout=5) as resp:
            ass_txt = resp.read().decode("utf-8-sig")
            assert "[Script Info]" in ass_txt
            assert "注：测试注释" in ass_txt

        # Also test direct sample_video_caption_style helper
        sv = sample_video_caption_style(video, 0.8)
        assert sv["timestamp"] == 0.8
    finally:
        server.shutdown()
        server.server_close()
        session.close()


def test_cli_help_includes_loupe_and_sample():
    for argv in (["loupe", "--help"], ["sample", "--help"]):
        res = subprocess.run(
            [sys.executable, "-m", "fansubkit.cli", *argv],
            capture_output=True,
            text=True,
        )
        assert res.returncode == 0, res.stderr


def test_showcase_real_mode(tmp_path):
    PIL = pytest.importorskip("PIL.Image")
    b_land = tmp_path / "b_land.png"
    a_land = tmp_path / "a_land.png"
    b_port1 = tmp_path / "b_p1.png"
    a_port1 = tmp_path / "a_p1.png"
    b_port2 = tmp_path / "b_p2.png"
    a_port2 = tmp_path / "a_p2.png"
    for p in (b_land, a_land):
        PIL.new("RGB", (640, 360), (40, 60, 90)).save(p)
    for p in (b_port1, a_port1, b_port2, a_port2):
        PIL.new("RGB", (360, 640), (70, 50, 90)).save(p)

    out = tmp_path / "real_showcase.jpg"
    res = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "examples" / "generate_showcase.py"),
            "--mode",
            "real",
            "--before",
            str(b_land),
            str(b_port1),
            str(b_port2),
            "--after",
            str(a_land),
            str(a_port1),
            str(a_port2),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert out.is_file() and out.stat().st_size > 10_000
