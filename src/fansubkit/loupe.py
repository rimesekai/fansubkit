"""Local zero-dependency browser review loupe (``fansubkit loupe``).

Inspired by ``shiteharu/Loupe``: launches a lightweight localhost HTTP server
with a vanilla HTML/CSS/JS SPA (no Node/build step) for frame-accurate Before/After
subtitle scrubbing, split-slider comparison, missing-glyph & CPS warnings, live
``events.json`` / ``notes.json`` editing, source-caption style sampling, and one-click
``.ass`` export.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from fansubkit.ass import ROLE_TO_STYLE, build_ass, load_preset, parse_srt, resolve_fonts_dir
from fansubkit.clip import _safe_rel_or_escaped
from fansubkit.fonts import default_fonts_dir
from fansubkit.sampler import sample_video_caption_style


def _ass_ts_to_sec(ts: str) -> float:
    parts = ts.strip().split(":")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def _probe_video(video: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {"width": 1920, "height": 1080, "duration": 0.0}
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height:format=duration",
        "-of",
        "json",
        str(video.resolve()),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=True)
        data = json.loads(res.stdout)
        streams = data.get("streams") or [{}]
        fmt = data.get("format") or {}
        return {
            "width": int(streams[0].get("width") or 1920),
            "height": int(streams[0].get("height") or 1080),
            "duration": round(float(fmt.get("duration") or 0.0), 3),
        }
    except Exception:
        return {"width": 1920, "height": 1080, "duration": 0.0}


def _load_json_file(path: Path | None, default: Any) -> Any:
    if path is None or not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _save_json_file(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class LoupeSession:
    """Thread-safe backing state for a ``fansubkit loupe`` review session."""

    def __init__(
        self,
        *,
        video: Path,
        srt: Path,
        ja_srt: Path | None = None,
        preset: str | Path | None = None,
        layout: str = "horizontal",
        events_path: Path | None = None,
        notes_path: Path | None = None,
        diarize_path: Path | None = None,
        fonts_dir: Path | None = None,
    ) -> None:
        self.video = video.resolve()
        self.srt = srt.resolve()
        self.ja_srt = ja_srt.resolve() if ja_srt else None
        self.preset = preset
        self.layout = layout
        self.diarize_path = diarize_path.resolve() if diarize_path else None
        self.fonts_dir = resolve_fonts_dir(fonts_dir)

        self.work_dir = Path(tempfile.mkdtemp(prefix="fansubkit_loupe_"))
        self.events_path = (events_path.resolve() if events_path else self.work_dir / "events.json")
        self.notes_path = (notes_path.resolve() if notes_path else self.work_dir / "notes.json")
        self.ass_path = self.work_dir / "live.ass"
        self.frame_cache: dict[tuple[str, str, int, str], bytes] = {}
        self._lock = threading.Lock()

        self.video_meta = _probe_video(self.video)
        self.ass_hash = ""
        self.missing_warnings: list[str] = []
        self.recompile()

    def close(self) -> None:
        shutil.rmtree(self.work_dir, ignore_errors=True)

    def _read_events(self) -> dict[str, Any]:
        data = _load_json_file(self.events_path, {"overrides": [], "overlays": []})
        if isinstance(data, dict):
            data.setdefault("overrides", [])
            data.setdefault("overlays", [])
            return data
        return {"overrides": [], "overlays": []}

    def _read_notes(self) -> list[dict[str, Any]]:
        data = _load_json_file(self.notes_path, [])
        if isinstance(data, dict):
            return list(data.get("notes", []))
        return list(data) if isinstance(data, list) else []

    def recompile(self) -> tuple[str, list[str]]:
        with self._lock:
            _, warnings = build_ass(
                srt_path=self.srt,
                out_path=self.ass_path,
                ja_srt_path=self.ja_srt,
                notes_path=self.notes_path if self.notes_path.is_file() else None,
                events_path=self.events_path if self.events_path.is_file() else None,
                diarize_path=self.diarize_path,
                layout=self.layout,
                preset=self.preset,
                fonts_dir=self.fonts_dir,
            )
            ass_bytes = self.ass_path.read_bytes()
            new_hash = hashlib.sha1(ass_bytes).hexdigest()[:12]
            if new_hash != self.ass_hash:
                self.ass_hash = new_hash
                # Keep raw `before` cached; invalidate `after`
                self.frame_cache = {k: v for k, v in self.frame_cache.items() if k[0] == "before"}
            self.missing_warnings = warnings
            return self.ass_hash, list(warnings)

    def get_state(self) -> dict[str, Any]:
        preset_cfg = load_preset(layout=self.layout, preset=self.preset)
        events_cfg = self._read_events()
        notes = self._read_notes()
        speaker_styles: dict[str, Any] = dict(preset_cfg.get("speaker_styles") or {})
        speaker_styles.update(events_cfg.get("speaker_styles") or {})
        speaker_aliases: dict[str, str] = dict(preset_cfg.get("speaker_aliases") or {})
        speaker_aliases.update(events_cfg.get("speaker_aliases") or {})

        # Map glyph warnings by 1-based cue index
        glyph_warn_by_idx: dict[int, list[str]] = {}
        for msg in self.missing_warnings:
            m = re.match(r"^Line #(\d+)\s+(.+)$", msg)
            if m:
                glyph_warn_by_idx.setdefault(int(m.group(1)), []).append(m.group(2))

        cues: list[dict[str, Any]] = []
        for idx, (s_ass, e_ass, raw_text) in enumerate(parse_srt(self.srt), start=1):
            s_sec = _ass_ts_to_sec(s_ass)
            e_sec = _ass_ts_to_sec(e_ass)
            dur = max(0.05, e_sec - s_sec)
            speaker = None
            text = raw_text
            m = re.match(r"^\[([^\]]+)\]\s*(.+)$", raw_text)
            if m:
                speaker = m.group(1).strip()
                text = m.group(2).strip()
            resolved_spk = speaker_aliases.get(speaker, speaker) if speaker else None
            spk_cfg = speaker_styles.get(resolved_spk or "", {}) if resolved_spk else {}
            color = spk_cfg.get("outline_color") or spk_cfg.get("color") or "FFFFFF"

            clean_len = len(re.sub(r"\\N|\s+", "", text))
            cps = round(clean_len / dur, 1)
            warns: list[str] = []
            if clean_len > 26:
                warns.append(f"Long line ({clean_len} chars)")
            if cps > 18.0:
                warns.append(f"High CPS ({cps})")
            for gw in glyph_warn_by_idx.get(idx, []):
                warns.append(f"Fallback glyph: {gw}")

            cues.append({
                "index": idx,
                "start": round(s_sec, 3),
                "end": round(e_sec, 3),
                "mid": round(0.5 * (s_sec + e_sec), 3),
                "start_ass": s_ass,
                "end_ass": e_ass,
                "speaker": speaker or "",
                "speaker_color": f"#{str(color).lstrip('#')}",
                "text": text,
                "cps": cps,
                "warnings": warns,
            })

        return {
            "video_name": self.video.name,
            "video_meta": self.video_meta,
            "srt_name": self.srt.name,
            "preset_name": str(self.preset or self.layout),
            "roles": list(ROLE_TO_STYLE.keys()),
            "ass_hash": self.ass_hash,
            "events_path": str(self.events_path),
            "notes_path": str(self.notes_path),
            "events": events_cfg,
            "notes": notes,
            "warnings": self.missing_warnings,
            "cues": cues,
        }

    def save_events(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("events payload must be a JSON object.")
        _save_json_file(self.events_path, payload)
        self.recompile()
        return self.get_state()

    def save_notes(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, (list, dict)):
            raise ValueError("notes payload must be a JSON array or object.")
        _save_json_file(self.notes_path, payload)
        self.recompile()
        return self.get_state()

    def render_frame(self, t: float, mode: str = "after", width: int = 1280) -> bytes:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("`ffmpeg` not found on PATH.")
        t_clamped = max(0.0, float(t))
        if self.video_meta.get("duration", 0.0) > 0:
            t_clamped = min(t_clamped, max(0.0, self.video_meta["duration"] - 0.05))
        t_key = f"{t_clamped:.2f}"
        w_clamped = max(320, min(1920, int(width)))
        mode_norm = "before" if mode == "before" else "after"
        cache_key = (mode_norm, t_key, w_clamped, "" if mode_norm == "before" else self.ass_hash)

        with self._lock:
            cached = self.frame_cache.get(cache_key)
            if cached is not None:
                return cached

            pre = max(0.0, t_clamped - 2.0)
            vf_parts: list[str] = []
            run_cwd = self.ass_path.parent
            if mode_norm == "after":
                ass_arg = _safe_rel_or_escaped(self.ass_path, run_cwd)
                fonts_arg = _safe_rel_or_escaped(self.fonts_dir, run_cwd)
                vf_parts.append(f"ass={ass_arg}:fontsdir={fonts_arg}")
            vf_parts.append(f"scale={w_clamped}:-2")

            cmd = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{pre:.3f}",
                "-copyts",
                "-i",
                str(self.video),
                "-ss",
                f"{t_clamped:.3f}",
                "-vf",
                ",".join(vf_parts),
                "-frames:v",
                "1",
                "-f",
                "image2",
                "-vcodec",
                "mjpeg",
                "-q:v",
                "3",
                "pipe:1",
            ]
            res = subprocess.run(cmd, cwd=run_cwd, capture_output=True, check=True, timeout=60)
            img_bytes = res.stdout
            if len(self.frame_cache) > 96:
                self.frame_cache.clear()
            self.frame_cache[cache_key] = img_bytes
            return img_bytes

    def sample_at(self, t: float, roi: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
        return sample_video_caption_style(self.video, t, roi=roi)

    def read_ass_bytes(self) -> bytes:
        with self._lock:
            return self.ass_path.read_bytes()


LOUPE_HTML = """<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>fansubkit loupe — Subtitle Review & Live Editor</title>
<style>
  :root[data-theme="dark"] {
    --bg: #0d1117; --surface: #161b22; --surface-2: #1f2631;
    --border: #30363d; --text: #e6edf3; --muted: #8b949e;
    --accent: #4da6ff; --accent-soft: rgba(77,166,255,0.16);
    --warn: #f0b429; --ok: #3fb950; --danger: #f85149;
  }
  :root[data-theme="light"] {
    --bg: #f4f6f9; --surface: #ffffff; --surface-2: #eef2f6;
    --border: #d5dce6; --text: #1c2430; --muted: #5c6778;
    --accent: #1a6dd4; --accent-soft: rgba(26,109,212,0.12);
    --warn: #c47f00; --ok: #1a7f37; --danger: #cf222e;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
    background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; overflow: hidden;
  }
  header {
    height: 52px; padding: 0 16px; display: flex; align-items: center; justify-content: space-between;
    background: var(--surface); border-bottom: 1px solid var(--border); flex-shrink: 0; gap: 12px;
  }
  .brand { font-weight: 700; font-size: 15px; display: flex; align-items: center; gap: 10px; }
  .brand span.badge { font-size: 11px; padding: 2px 7px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .meta { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .toolbar { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
  button, select, input {
    background: var(--surface-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 5px 10px; font-size: 12px; cursor: pointer;
  }
  button:hover { border-color: var(--accent); }
  button.primary { background: var(--accent); color: #fff; border-color: var(--accent); font-weight: 600; }
  button.active { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
  main { flex: 1; display: grid; grid-template-columns: 310px 1fr 370px; min-height: 0; }
  aside, section.editor {
    background: var(--surface); display: flex; flex-direction: column; min-height: 0;
  }
  aside { border-right: 1px solid var(--border); }
  section.editor { border-left: 1px solid var(--border); }
  .pane-head {
    padding: 10px 12px; border-bottom: 1px solid var(--border); display: flex;
    align-items: center; justify-content: space-between; font-size: 12px; font-weight: 600; color: var(--muted);
  }
  .cue-list { flex: 1; overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 4px; }
  .cue {
    padding: 8px 10px; border-radius: 8px; border: 1px solid transparent; cursor: pointer;
    background: transparent; transition: background 0.12s;
  }
  .cue:hover { background: var(--surface-2); }
  .cue.selected { background: var(--accent-soft); border-color: var(--accent); }
  .cue-top { display: flex; align-items: center; justify-content: space-between; font-size: 11px; color: var(--muted); margin-bottom: 3px; }
  .spk { display: inline-flex; align-items: center; gap: 5px; font-weight: 600; color: var(--text); }
  .dot { width: 8px; height: 8px; border-radius: 50%; display: inline-block; }
  .cue-text { font-size: 13px; line-height: 1.35; word-break: break-word; }
  .warn-tags { margin-top: 4px; display: flex; flex-wrap: wrap; gap: 4px; }
  .wtag { font-size: 10px; padding: 1px 6px; border-radius: 4px; background: rgba(240,180,41,0.16); color: var(--warn); }
  .viewer {
    display: flex; flex-direction: column; padding: 14px; gap: 12px; min-height: 0; overflow: hidden;
  }
  .stage-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
  .stage {
    flex: 1; position: relative; background: #000; border-radius: 12px; border: 1px solid var(--border);
    overflow: hidden; display: flex; align-items: center; justify-content: center; min-height: 0;
  }
  .split-wrap { position: relative; width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; }
  .split-wrap img { max-width: 100%; max-height: 100%; display: block; user-select: none; pointer-events: none; }
  .split-wrap img.after-layer { position: absolute; inset: 0; margin: auto; }
  .side-by-side { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; height: 100%; padding: 8px; }
  .side-card { position: relative; display: flex; align-items: center; justify-content: center; background: #070a0f; border-radius: 8px; overflow: hidden; }
  .side-card img { max-width: 100%; max-height: 100%; object-fit: contain; }
  .lbl {
    position: absolute; top: 8px; left: 8px; font-size: 11px; font-weight: 700;
    padding: 3px 8px; border-radius: 6px; background: rgba(0,0,0,0.68); color: #fff;
  }
  .scrub { display: flex; align-items: center; gap: 10px; }
  .scrub input[type="range"] { flex: 1; accent-color: var(--accent); cursor: pointer; }
  .tabs { display: flex; border-bottom: 1px solid var(--border); }
  .tab { flex: 1; padding: 9px; font-size: 12px; font-weight: 600; border: none; border-radius: 0; background: transparent; color: var(--muted); }
  .tab.active { color: var(--accent); border-bottom: 2px solid var(--accent); background: var(--accent-soft); }
  textarea {
    flex: 1; width: 100%; border: none; outline: none; resize: none; padding: 12px;
    background: var(--bg); color: var(--text); font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
    font-size: 12px; line-height: 1.5;
  }
  .editor-foot { padding: 10px 12px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px; }
  .status { font-size: 11px; color: var(--muted); min-height: 16px; }
  .status.ok { color: var(--ok); }
  .status.err { color: var(--danger); }
  .row { display: flex; gap: 8px; flex-wrap: wrap; }
  .sampler-box { font-size: 11px; padding: 8px; border-radius: 8px; background: var(--surface-2); border: 1px solid var(--border); display: none; }
  .swatch { width: 14px; height: 14px; border-radius: 3px; border: 1px solid rgba(255,255,255,0.4); display: inline-block; vertical-align: middle; margin-right: 4px; }
</style>
</head>
<body>
<header>
  <div class="brand">fansubkit loupe <span class="badge" id="presetBadge">loading…</span></div>
  <div class="meta" id="metaText">—</div>
  <div class="toolbar">
    <button id="themeBtn" title="Toggle light/dark theme">Theme</button>
    <a href="/api/export.ass" download="styled.ass"><button type="button" class="primary">Export .ass</button></a>
  </div>
</header>
<main>
  <aside>
    <div class="pane-head">
      <span id="cueCount">Cues (0)</span>
      <input id="searchBox" placeholder="Filter…" style="width:120px;padding:3px 7px;" />
    </div>
    <div class="cue-list" id="cueList"></div>
  </aside>

  <section class="viewer">
    <div class="stage-bar">
      <div class="row">
        <button id="modeSplit" class="active">Split Slider</button>
        <button id="modeSide">Side by Side</button>
        <button id="modeAfter">After Only</button>
      </div>
      <div class="row" style="align-items:center;">
        <button id="sampleBtn" title="Sample source caption colors & position at current frame">Sample Source Style</button>
        <span style="font-size:12px;color:var(--muted);" id="tsLabel">0.00s</span>
      </div>
    </div>
    <div class="stage" id="stage"></div>
    <div class="scrub">
      <input type="range" id="timeSlider" min="0" max="60" step="0.1" value="0" />
      <label style="font-size:11px;color:var(--muted);display:flex;align-items:center;gap:6px;" id="splitCtrl">
        Split <input type="range" id="splitSlider" min="0" max="100" value="50" style="width:110px;" />
      </label>
    </div>
    <div class="sampler-box" id="samplerBox"></div>
  </section>

  <section class="editor">
    <div class="tabs">
      <button class="tab active" data-tab="events">events.json</button>
      <button class="tab" data-tab="notes">notes.json</button>
    </div>
    <textarea id="jsonEditor" spellcheck="false"></textarea>
    <div class="editor-foot">
      <div class="status" id="statusMsg">Ready.</div>
      <div class="row">
        <button id="saveBtn" class="primary" style="flex:1;">Save &amp; Re-render Frame</button>
        <button id="reloadBtn">Reload</button>
      </div>
    </div>
  </section>
</main>
<script>
let STATE = null;
let ACTIVE_TAB = "events";
let VIEW_MODE = "split";
let CURRENT_T = 0;
let SELECTED_IDX = null;

const $ = (id) => document.getElementById(id);
const setStatus = (msg, cls="") => { const el = $("statusMsg"); el.textContent = msg; el.className = "status " + cls; };
const fmtTime = (sec) => {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2,"0")}:${(s - m*60).toFixed(2).padStart(5,"0")}`;
};

function renderCues() {
  const q = $("searchBox").value.trim().toLowerCase();
  const list = $("cueList");
  list.innerHTML = "";
  const cues = (STATE?.cues || []).filter(c => !q || c.text.toLowerCase().includes(q) || (c.speaker || "").toLowerCase().includes(q));
  $("cueCount").textContent = `Cues (${cues.length})`;
  for (const c of cues) {
    const div = document.createElement("div");
    div.className = "cue" + (SELECTED_IDX === c.index ? " selected" : "");
    const spkHtml = c.speaker
      ? `<span class="spk"><i class="dot" style="background:${c.speaker_color}"></i>${c.speaker}</span>`
      : `<span class="spk">#${c.index}</span>`;
    const warns = (c.warnings || []).map(w => `<span class="wtag">${w}</span>`).join("");
    div.innerHTML = `<div class="cue-top">${spkHtml}<span>${fmtTime(c.start)} · ${c.cps} cps</span></div><div class="cue-text"></div>${warns ? `<div class="warn-tags">${warns}</div>` : ""}`;
    div.querySelector(".cue-text").textContent = c.text;
    div.onclick = () => {
      SELECTED_IDX = c.index;
      CURRENT_T = c.mid;
      $("timeSlider").value = CURRENT_T;
      renderCues();
      renderStage();
    };
    list.appendChild(div);
  }
}

function frameUrl(mode) {
  const h = STATE ? STATE.ass_hash : "";
  return `/api/frame?t=${CURRENT_T.toFixed(2)}&mode=${mode}&w=1280&h=${h}`;
}

function renderStage() {
  $("tsLabel").textContent = `${fmtTime(CURRENT_T)} (${CURRENT_T.toFixed(2)}s)`;
  const stage = $("stage");
  const splitCtrl = $("splitCtrl");
  if (VIEW_MODE === "side") {
    splitCtrl.style.display = "none";
    stage.innerHTML = `<div class="side-by-side">
      <div class="side-card"><span class="lbl">BEFORE · Original</span><img src="${frameUrl("before")}" /></div>
      <div class="side-card"><span class="lbl">AFTER · fansubkit</span><img src="${frameUrl("after")}" /></div>
    </div>`;
  } else if (VIEW_MODE === "after") {
    splitCtrl.style.display = "none";
    stage.innerHTML = `<div class="split-wrap"><span class="lbl">AFTER · fansubkit</span><img src="${frameUrl("after")}" /></div>`;
  } else {
    splitCtrl.style.display = "flex";
    const pct = Number($("splitSlider").value);
    stage.innerHTML = `<div class="split-wrap">
      <span class="lbl">BEFORE ← ${pct}% → AFTER</span>
      <img src="${frameUrl("before")}" />
      <img class="after-layer" id="afterOverlay" src="${frameUrl("after")}" style="clip-path: inset(0 0 0 ${pct}%);" />
    </div>`;
  }
}

function syncEditor() {
  if (!STATE) return;
  const obj = ACTIVE_TAB === "events" ? STATE.events : STATE.notes;
  $("jsonEditor").value = JSON.stringify(obj, null, 2);
}

async function loadState(jumpFirst=false) {
  const res = await fetch("/api/state");
  STATE = await res.json();
  $("presetBadge").textContent = STATE.preset_name;
  $("metaText").textContent = `${STATE.video_name}  ·  ${STATE.video_meta.width}x${STATE.video_meta.height}  ·  ${STATE.warnings.length} glyph warning(s)`;
  $("timeSlider").max = Math.max(1, STATE.video_meta.duration || 60);
  if (jumpFirst && STATE.cues.length) {
    SELECTED_IDX = STATE.cues[0].index;
    CURRENT_T = STATE.cues[0].mid;
    $("timeSlider").value = CURRENT_T;
  }
  renderCues();
  syncEditor();
  renderStage();
}

document.querySelectorAll(".tab").forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll(".tab").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    ACTIVE_TAB = btn.dataset.tab;
    syncEditor();
  };
});

$("saveBtn").onclick = async () => {
  try {
    const parsed = JSON.parse($("jsonEditor").value);
    setStatus("Saving & recompiling…");
    const res = await fetch(`/api/${ACTIVE_TAB}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parsed),
    });
    const data = await res.json();
    if (!res.ok) { setStatus(data.error || "Save failed", "err"); return; }
    STATE = data;
    renderCues();
    renderStage();
    setStatus(`Saved ${ACTIVE_TAB}.json (hash ${STATE.ass_hash}).`, "ok");
  } catch (err) {
    setStatus("Invalid JSON: " + err.message, "err");
  }
};

$("reloadBtn").onclick = () => loadState(false);
$("searchBox").oninput = renderCues;
$("timeSlider").oninput = (e) => { CURRENT_T = Number(e.target.value); renderStage(); };
$("splitSlider").oninput = (e) => {
  const ov = $("afterOverlay");
  if (ov) ov.style.clipPath = `inset(0 0 0 ${e.target.value}%)`;
};
$("modeSplit").onclick = () => { VIEW_MODE = "split"; toggleMode("modeSplit"); };
$("modeSide").onclick = () => { VIEW_MODE = "side"; toggleMode("modeSide"); };
$("modeAfter").onclick = () => { VIEW_MODE = "after"; toggleMode("modeAfter"); };
function toggleMode(id) {
  ["modeSplit","modeSide","modeAfter"].forEach(x => $(x).classList.toggle("active", x === id));
  renderStage();
}
$("themeBtn").onclick = () => {
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
};
$("sampleBtn").onclick = async () => {
  const box = $("samplerBox");
  box.style.display = "block";
  box.textContent = "Sampling source caption style at " + fmtTime(CURRENT_T) + "…";
  const res = await fetch(`/api/sample?t=${CURRENT_T.toFixed(2)}`);
  const data = await res.json();
  if (!res.ok) { box.textContent = "Sample error: " + (data.error || res.status); return; }
  const s = data.sampled;
  const ov = JSON.stringify(data.events_override_snippet);
  box.innerHTML = `<span class="swatch" style="background:${s.fill_hex}"></span>Fill ${s.fill_hex} · `
    + `<span class="swatch" style="background:${s.outline_hex}"></span>Stroke ${s.outline_hex} · `
    + `Height ${s.glyph_height_px}px → suggested fontsize <b>${data.events_override_snippet.fontsize}</b>, `
    + `pos <code>[${data.events_override_snippet.pos.join(", ")}]</code> `
    + `<br/>Snippet: <code>${ov}</code>`;
};

loadState(true);
</script>
</body>
</html>
"""


def create_loupe_server(session: LoupeSession, host: str = "127.0.0.1", port: int = 8788) -> ThreadingHTTPServer:
    class LoupeHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_bytes(self, body: bytes, content_type: str, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            self._send_bytes(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                status=status,
            )

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if parsed.path == "/":
                    self._send_bytes(LOUPE_HTML.encode("utf-8"), "text/html; charset=utf-8")
                    return
                if parsed.path == "/api/state":
                    self._send_json(session.get_state())
                    return
                if parsed.path == "/api/frame":
                    t = float(qs.get("t", ["0"])[0])
                    mode = qs.get("mode", ["after"])[0]
                    w = int(qs.get("w", ["1280"])[0])
                    img = session.render_frame(t, mode=mode, width=w)
                    self._send_bytes(img, "image/jpeg")
                    return
                if parsed.path == "/api/sample":
                    t = float(qs.get("t", ["0"])[0])
                    roi = None
                    if qs.get("roi"):
                        vals = [int(x) for x in qs["roi"][0].split(",")]
                        if len(vals) == 4:
                            roi = (vals[0], vals[1], vals[2], vals[3])
                    self._send_json(session.sample_at(t, roi=roi))
                    return
                if parsed.path == "/api/export.ass":
                    data = session.read_ass_bytes()
                    self._send_bytes(
                        data,
                        "text/plain; charset=utf-8",
                        extra_headers={"Content-Disposition": 'attachment; filename="styled.ass"'},
                    )
                    return
                self._send_json({"error": f"Unknown route: {parsed.path}"}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=500)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode("utf-8")
                payload = json.loads(raw) if raw.strip() else {}
                if parsed.path == "/api/events":
                    self._send_json(session.save_events(payload))
                    return
                if parsed.path == "/api/notes":
                    self._send_json(session.save_notes(payload))
                    return
                self._send_json({"error": f"Unknown route: {parsed.path}"}, status=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=400)

    return ThreadingHTTPServer((host, port), LoupeHandler)


def _handle_loupe(args: argparse.Namespace) -> int:
    session = LoupeSession(
        video=Path(args.video),
        srt=Path(args.srt),
        ja_srt=Path(args.ja_srt) if args.ja_srt else None,
        preset=args.preset,
        layout=args.layout,
        events_path=Path(args.events) if args.events else None,
        notes_path=Path(args.notes) if args.notes else None,
        diarize_path=Path(args.diarize) if args.diarize else None,
        fonts_dir=Path(args.fonts_dir),
    )
    server = create_loupe_server(session, host=args.host, port=args.port)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"[loupe] Serving {session.video.name} at {url}")
    print(f"[loupe] Editing events={session.events_path}  notes={session.notes_path}")
    print("[loupe] Press Ctrl+C to stop.")
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[loupe] Shutting down.")
    finally:
        server.server_close()
        session.close()
    return 0


def register_loupe_subcommand(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "loupe",
        help="Open a local zero-dependency browser review loupe with live events/notes hot-reload.",
    )
    p.add_argument("--video", required=True, help="Source video file")
    p.add_argument("--srt", required=True, help="Primary subtitle SRT file (e.g. Chinese)")
    p.add_argument("--ja-srt", default=None, help="Optional secondary Japanese SRT")
    p.add_argument("--layout", default="horizontal", choices=("vertical", "horizontal", "radio-duo"))
    p.add_argument("--preset", default=None, help="Built-in preset name or custom JSON path")
    p.add_argument("--events", default=None, help="Optional events.json path (edited live in browser)")
    p.add_argument("--notes", default=None, help="Optional notes.json path (edited live in browser)")
    p.add_argument("--diarize", default=None, help="Optional diarization / speakers_map JSON")
    p.add_argument(
        "--fonts-dir",
        default=str(default_fonts_dir()),
        help="Fonts directory for libass (default: $FANSUBKIT_FONTS_DIR or ./fonts)",
    )
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8788, help="Bind port (default: 8788; 0 for ephemeral)")
    p.add_argument("--no-open", action="store_true", help="Do not automatically open the browser")
    p.set_defaults(func=_handle_loupe)
