# fansubkit

[![CI](https://github.com/rimesekai/fansubkit/actions/workflows/ci.yml/badge.svg)](https://github.com/rimesekai/fansubkit/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/rimesekai/fansubkit/blob/main/notebooks/colab_asr.ipynb)

[简体中文](README.md) | **English**

> **End-to-end Agent-Native VTuber & Japanese radio fansub toolkit — expressive multi-font ASS rendering, 3-tier free ASR, lossless clipping/burning, and multimodal QA.**

`fansubkit` is a battle-tested, Agent-Native subtitling toolchain built from real-world Japanese VTuber clips, multi-speaker radio shows, vertical Shorts, and live MCs. It works **100% standalone on any plain `.srt`**, and also pairs seamlessly with [`yjl9903/rajio`](https://github.com/yjl9903/rajio) (installed separately via `npm i -g rajio`). Its ASS typography engine draws inspiration from [`yjl9903/shiteharu`](https://github.com/yjl9903/shiteharu) (Forge), delivering crisp poster-grade subtitles using **8 free commercial-use SIL OFL 1.1 fonts**.

---

## Visual Showcase (Before / After)

![fansubkit Before / After Showcase](docs/assets/showcase_before_after.jpg)

> **Real-world fansub output (Left: Original Japanese / Right: `fansubkit` Output)**:
> - **Top row (high-saturation dual-host radio)**: signature colored inner stroke + crisp black outer stroke + subtle soft shadow with a logo-safe top-left translator note;
> - **Middle row (hardsubbed Japanese video)**: KAF sakura-pink dual-stroke caption aligned cleanly above baked-in Japanese text plus a concise cultural note;
> - **Bottom row (9:16 vertical Shorts × 2)**: left shows on-screen title translation + `mincho` expressive emotion font switch; right shows large hardsub avoidance + bottom translator note.
>
> (You can also run `examples/generate_showcase.py` locally to synthesize offline typography test cards.)

---

## Key Features

- **Standalone OR `rajio`-Paired**: Bring any `.srt` and render/burn immediately with `fansubkit ass` + `fansubkit clip burn`, or plug straight into a [`yjl9903/rajio`](https://github.com/yjl9903/rajio) workflow via `asr import --format rajio`, `clip init`, and `qa align/resync`.
- **3-Tier Free / Low-Cost ASR Matrix**: Works whether you have **no Colab Pro credits**, a local NVIDIA GPU, or **no GPU at all** (free Colab T4 with Google Drive resume, local Blackwell-safe Whisper server, or external OpenAI-compatible APIs / plain `.srt`).
- **Expressive 7-Role ASS Engine (`ass`)**:
  - Roles: `round` (Resource Han Rounded CN Heavy), `mincho` (Source Han Serif SC Heavy), `diamond` (MaoKenWangFengYaSong), `casual` (Yozai), `brush` (Ma Shan Zheng), `marker` (LongZhuTi), `fracture` (Genkaimincho);
  - JSON speaker & layout presets (`--preset`), per-line overrides & on-screen signs (`--events`), translator notes (`--notes`);
  - Proportional `max_width` anti-overflow scaling (no squished glyphs) + real TrueType/OpenType `cmap`/`loca` missing-glyph fallback.
- **Frame-Accurate Clipping & Safe Cross-Platform Burning (`clip`)**:
  - Multi-segment cutting & concatenation (`clip cut`);
  - Windows-safe relative `fontsdir` burning (no drive-letter colon escaping bugs) + fast 4-input leading `-ss` `xstack` 2×2 QA contact sheets (`clip burn`).
- **Multimodal QA & Recovery Suite (`qa`)**:
  - `qa lights`: 5fps avatar/indicator highlight pixel verification to eliminate multi-speaker overlap errors;
  - `qa align`: Word-level timestamp alignment with multi-anchor offset measurement for extended clip tails (zero silence-detection drift);
  - `qa resync`: Safe `session.toml` media fingerprint & audio metadata resync after extending media without overwriting manual edits.
- **Agent-Native Skill & Fandom Context Packs**: Ships with [`skills/fansubkit/SKILL.md`](skills/fansubkit/SKILL.md), a complete Kamitsubaki / V.W.P example pack, and `fansubkit init` generators.

---

## 3-Tier Free / Low-Cost ASR Matrix

> You do **NOT** need paid Colab Compute Units — or even a dedicated GPU — to use `fansubkit`:

| Tier | Best For | Cost | Hardware | Entry Point | Highlights & Safeguards |
| --- | --- | --- | --- | --- | --- |
| **Tier 1: Free Google Colab T4** | Long VODs, heavy BGM / karaoke, multi-speaker radio | **$0** (free tier) | Browser only | [`notebooks/colab_asr.ipynb`](notebooks/colab_asr.ipynb) | Auto-detects VRAM: Free **T4 (~15 GB)** uses safe batch sizes, inter-stage GC, optional `--skip-separation`, and **Google Drive resume** so disconnects never lose progress. Auto-scales up on L4/A100 for full **BS-RoFormer vocal separation + Whisper Large-v3/Turbo** |
| **Tier 2: Local NVIDIA GPU Server** | Shorts (`< 2 min`), instant turnaround, offline privacy | **$0** | Local NVIDIA GPU | `fansubkit asr serve` | Local OpenAI-compatible `/v1/audio/transcriptions` server with built-in **Windows + RTX 50-series (Blackwell `sm_120`) fixes** (`float16` lock, venv CUDA DLL auto-registration, FFmpeg 16kHz PCM decoding bypassing PyAV 19, distilled-model safety, `POST /unload` VRAM release) |
| **Tier 3: External Free API / Plain `.srt`** | Ultrabooks, CPU-only laptops, macOS without CUDA | **$0** / minimal | Any computer | OpenAI-compatible APIs (e.g., Groq) or existing `.srt` | Skip heavy GPU deps entirely — feed any `.srt` straight into `fansubkit ass` + `fansubkit clip burn` + `qa` |

---

## Build Your Own Fandom Context Pack in 5 Minutes

The biggest leap in AI fansub quality comes not from giant system prompts, but from a clean **3-piece context pack** tailored to your cast:

1. **Visual Preset (`Preset`)**: Official member signature colors, silver-gray off-screen staff styling, safe margins, and logo-safe translator note placement.
2. **Glossary + ASR Recovery Table (`Glossary`)**: Separates a **High-Frequency ASR Misrecognition Recovery Table** (used during Japanese proofreading AND fed into Whisper `initial_prompt`) from the **Translation Glossary**, stopping homophone mistranscriptions before they poison translation.
3. **AI Character Voice Sheet (`Persona`)**: Concise personality baseline, Do/Don't tone rules, literal-vs-in-character examples, and speaker-to-speaker naming matrix.

Explore the bundled **Kamitsubaki Studio / V.W.P** showcase pack in `examples/`, or scaffold your own in seconds:

```bash
fansubkit init preset   --out presets/my_group.json
fansubkit init glossary --out glossaries/my_group.md
fansubkit init persona  --out personas/my_group.md
```

---

## Quick Start

### 1. Install (Zero-GPU Core)

Requires Python `>= 3.10` and `ffmpeg` / `ffprobe` on PATH.

```bash
git clone https://github.com/rimesekai/fansubkit.git
cd fansubkit

# Core install (zero heavy deps: ass, clip, init, asr import, qa align/resync)
pip install -e .

# Optional extras as needed:
pip install -e ".[qa]"       # 5fps avatar light-up speaker verification (numpy + pillow)
pip install -e ".[asr]"      # Local NVIDIA GPU Whisper API server
pip install -e ".[diarize]"  # Local WeSpeaker ONNX diarization
pip install -e ".[all]"      # Everything
```

> **Pairing with `rajio` (optional)**: Install [`yjl9903/rajio`](https://github.com/yjl9903/rajio) separately:
> ```bash
> npm install -g rajio
> ```

### 2. Download Free Open-Source Fonts (SIL OFL 1.1)

```bash
python scripts/download_fonts.py --list
python scripts/download_fonts.py --dir fonts
```

### 3. Try the Bundled Example & Before/After Showcase

```bash
fansubkit ass \
  --srt examples/sample.srt \
  --preset examples/presets/kamitsubaki_vwp.json \
  --events examples/sample_events.json \
  --notes examples/sample_notes.json \
  --fonts-dir fonts \
  --out examples/out/sample.ass

# Generate the zero-copyright Before/After showcase image (requires ffmpeg + pillow)
python examples/generate_showcase.py
```

---

## CLI Reference

| Command | Purpose | Example |
| --- | --- | --- |
| `fansubkit ass` | Render expressive multi-font dual-stroke ASS | `fansubkit ass --srt sub.zh.srt --preset examples/presets/kamitsubaki_vwp.json --notes notes.json --out styled.ass` |
| `fansubkit loupe` | Local browser review loupe with live hot-reload | `fansubkit loupe --video clip.mp4 --srt sub.zh.srt --preset examples/presets/kamitsubaki_vwp.json` |
| `fansubkit sample` | Sample source-caption colors, stroke, height & Y-pos | `fansubkit sample --video clip.mp4 --at 00:34.5 --placement above` |
| `fansubkit preview` | 1-second exact-PTS single/grid subtitle preview | `fansubkit preview --video clip.mp4 --ass styled.ass --at 01:25,02:49 --out preview.jpg` |
| `fansubkit clip cut` | Frame-accurate multi-segment cutting & concat | `fansubkit clip cut --src vod.mp4 --parts "00:05:10-00:06:40" --out clip.mp4` |
| `fansubkit clip burn` | Safe cross-platform ASS burn + 2×2 QA sheet | `fansubkit clip burn --video clip.mp4 --ass styled.ass --fonts-dir fonts --out export.mp4 --qa-out qa.jpg` |
| `fansubkit clip init` | Initialize clip session & mapped word timestamps | `fansubkit clip init --episode-session sessions/ep01 --plan plan.json --sessions-root sessions` |
| `fansubkit init` | Scaffold `preset`, `glossary`, or `persona` starter | `fansubkit init persona --out personas/my_oshi.md` |
| `fansubkit context` | Slice Glossary + Persona by `--cast` (`offline`/`live`) | `fansubkit context --glossary examples/glossaries/kamitsubaki.md --persona examples/personas/kamitsubaki.md --cast RIM,Guiano --mode live` |
| `fansubkit fonts` | List or download the 8 SIL OFL 1.1 emotion fonts | `fansubkit fonts download --dir fonts` |
| `fansubkit doctor` | Check FFmpeg, 8 fonts, optional extras, GPU & `rajio` | `fansubkit doctor --fonts-dir fonts` |
| `fansubkit asr serve` | Launch local Blackwell-safe Whisper API server | `fansubkit asr serve --model turbo --port 8123` |
| `fansubkit asr import` | Import word-level Whisper JSON to `.srt` or `rajio` | `fansubkit asr import --transcript transcript.json --format srt --out sub.ja.srt` |
| `fansubkit asr diarize` | Run WeSpeaker ONNX diarization on vocals | `fansubkit asr diarize --audio vocals.wav --segments transcript.json --speakers "A,B" --out diarize.json` |
| `fansubkit asr colab` | Run or locate the free Colab T4 ASR pipeline | `fansubkit asr colab --print-notebook-path` |
| `fansubkit qa lights` | 5fps avatar highlight speaker verification | `fansubkit qa lights --clip clip.mp4 --segments segments.toml --regions-config rois.json` |
| `fansubkit qa align` | Multi-anchor word-level tail alignment | `fansubkit qa align --episode-raw ep_segments.toml --clip-segments clip_segments.toml --anchor 1:120 --ep-start 300 --ep-end 360` |
| `fansubkit qa resync` | Lossless `session.toml` media fingerprint resync | `fansubkit qa resync --session sessions/clip01 --media clips/clip01.mp4` |

---

## Install the Agent Skill

Copy [`skills/fansubkit/`](skills/fansubkit/) into your AI coding agent's skills directory:

- **Antigravity**: `~/.gemini/config/skills/fansubkit/` (global) or `<project>/.agents/skills/fansubkit/`
- **Claude Code**: `~/.claude/skills/fansubkit/` or `<project>/.claude/skills/fansubkit/`

---

## What's New in v0.2.0

- [x] **Local Browser Review Loupe (`fansubkit loupe`, inspired by `shiteharu/Loupe`)**: zero-build vanilla SPA for frame-synced split-slider / side-by-side Before/After scrubbing, live hot-reload editing of `events.json` / `notes.json`, missing-glyph & CPS warnings, in-UI source caption sampling, and one-click `.ass` export.
- [x] **Source-Caption Visual Sampler (`fansubkit sample`)**: detects/samples baked-in Japanese telop fill color, outline color, pixel height, and safe non-overlapping Y-coordinate to emit ready-to-paste `events.json` snippets.
- [x] **Real-Frame Showcase Mode (`examples/generate_showcase.py --mode real`)**: compose clean light-card Before/After grids from your own real video frames.

---

## Sister Project, Documentation & License

- **Sister Project (Agent-Native Localization Suite)**: [**`rimesekai/mangakit`**](https://github.com/rimesekai/mangakit) — Lossless comic cleaning, bubble detection, OpenType vertical rendering, and pixel-level QC toolkit.
- **Field Guide (Pitfalls & Recipes)**: [English `docs/FIELD_GUIDE.en.md`](docs/FIELD_GUIDE.en.md) | [简体中文 `docs/FIELD_GUIDE.md`](docs/FIELD_GUIDE.md)
- **License**: Released under the [MIT License](LICENSE).
- **Credits & Attribution**:
  - [**`yjl9903/rajio`**](https://github.com/yjl9903/rajio) for its structured Japanese subtitle proofreading/translation workflow & session format (`fansubkit` interoperates with `rajio` sessions while shipping zero `rajio` source code — install `rajio` separately via `npm i -g rajio`).
  - [**`yjl9903/shiteharu`**](https://github.com/yjl9903/shiteharu) (Forge) for inspiring the Resource Han Rounded CN Heavy aesthetic, layered outer strokes, soft shadows, and expressive emotion font switching.
- **Copyright Notice**: This repository contains no raw video/audio archives, third-party subtitle packs, cookies, or API keys. The Before/After preview frames in `docs/assets/showcase_before_after.jpg` are shown solely for subtitle typography demonstration; original frame rights belong to their respective creators (KAMITSUBAKI STUDIO, etc.).
