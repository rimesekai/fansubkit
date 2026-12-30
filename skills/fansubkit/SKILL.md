---
name: fansubkit
description: >-
  End-to-end Agent-Native VTuber and Japanese radio fansub workflow powered by `fansubkit`:
  set up a 3-piece fandom context pack (Preset + Glossary with ASR Recovery Table + Persona),
  run 3-tier free/low-cost ASR (Free Colab T4 Notebook, local NVIDIA GPU server, or external
  OpenAI-compatible API / existing SRT), optionally hand off to `rajio` for structured
  proofreading & translation, render expressive multi-font dual-stroke ASS subtitles with
  cmap missing-glyph fallback, burn via cross-platform FFmpeg with 2x2 contact sheet QA, and
  run multimodal verification (5fps avatar light-up checks, word-level tail alignment, and
  safe session resync). Use when subtitling, clipping, transcribing, typesetting, or QA-auditing
  VTuber, radio, or Japanese video content.
---

# fansubkit — Agent-Native VTuber & Japanese Radio Fansub Skill

Use this skill whenever an AI coding agent is asked to clip, transcribe, diarize, translate, typeset, burn, or QA-audit Japanese VTuber streams, radio shows, Shorts, or live MCs using `fansubkit`.

## Core Philosophy

1. **Context Pack First (`Preset + Glossary + Persona`)**: Never translate cold. Before proofreading or translating, prepare (or load) three small files for the cast:
   - **Preset (`presets/<group>.json`)**: Speaker signature colors, layout coordinates, dual-stroke + soft-shadow parameters, and safe translator-note placement.
   - **Glossary (`glossaries/<fandom>.md`)**: Contains TWO distinct tables — **(a) High-Frequency ASR Misrecognition Recovery Table** (applied during Japanese transcript proofreading AND fed into Whisper `initial_prompt`) and **(b) Translation Glossary** (applied during translation).
   - **Persona (`personas/<fandom>.md`)**: AI Character Voice Sheet defining each cast member's tone baseline, speech quirks, Do/Don't rules, literal-vs-in-character examples, and speaker-to-speaker naming matrix. Only inject cast members who actually appear in the current clip.
2. **Standalone or `rajio`-Paired**: `fansubkit` works completely standalone on plain `.srt` files (`fansubkit asr import --format srt` -> `fansubkit ass` -> `fansubkit clip burn`), and also integrates seamlessly with [`yjl9903/rajio`](https://github.com/yjl9903/rajio) (installed separately via `npm i -g rajio`) via `--format rajio` and `fansubkit clip init`.
3. **Zero-Guesswork Alignment & Multimodal QA**: Never estimate timestamps by ear or silence energy over long segments, and never trust audio-only diarization blindly when active-speaker avatar highlights are visible on screen.
4. **Translator Notes Discipline ("Less Is More")**: Only add a note (`notes.json`) when a real comprehension gap would kill a joke or confuse casual viewers (Japan-specific physical objects, untranslatable puns, deep fandom callbacks, or zero-context single-clip gaps). Cap each note at 1–2 short lines (`<= 35` CJK chars), `>= 3.0s` duration, positioned clear of top-center show logos.

---

## Standard 6-Step Workflow

### Step 1: Scaffold or Load the 3-Piece Context Pack

If the user does not already have a fandom context pack, scaffold starter files in seconds (or inspect the bundled Kamitsubaki / V.W.P showcase in `examples/`):

```bash
fansubkit init preset   --out presets/my_group.json
fansubkit init glossary --out glossaries/my_group.md
fansubkit init persona  --out personas/my_group.md
```

Extract the current clip's cast members and recurring terms from the Glossary's **ASR Misrecognition Recovery Table** into a concise comma-separated Whisper `initial_prompt`.

### Step 2: Frame-Accurate Clipping (Optional for Clips/Shorts)

Cut and concatenate multi-part highlights cleanly from a full stream archive:

```bash
# Multi-segment cut from plan.json or --parts
fansubkit clip cut --src stream.mp4 --parts "00:12:30-00:14:05,00:28:10-00:29:45" --out clip.mp4
```

If the video already has Japanese on-screen captions/telops (common in official Shorts), extract a `1fps` contact sheet first so you can cross-check proper nouns and avoid subtitle overlap.

### Step 3: 3-Tier Free / Low-Cost ASR & Optional Diarization

Pick the best available compute tier:

- **Tier 1 — Free Google Colab T4 GPU ($0, strong BGM / multi-speaker / long VODs)**:
  - Open `notebooks/colab_asr.ipynb` in Colab (works on free T4 ~15 GB VRAM with automatic batch-size tuning and optional Google Drive checkpoint resume).
  - Runs BS-RoFormer vocal separation + `faster-whisper` word-level transcription.
- **Tier 2 — Local NVIDIA GPU ($0, ultra-fast for Shorts / offline)**:
  ```bash
  fansubkit asr serve --model turbo --host 127.0.0.1 --port 8123
  ```
  - Automatically applies Windows + RTX 50-series (Blackwell `sm_120`) fixes (`float16`, venv CUDA DLL registration, FFmpeg 16kHz PCM decoding bypassing PyAV 19, and distilled-model safety).
  - Send `POST http://127.0.0.1:8123/unload` when done to free VRAM.
- **Tier 3 — No GPU / External OpenAI-Compatible API / Existing `.srt`**:
  - Point `OPENAI_BASE_URL` at any free/low-cost OpenAI-compatible Whisper API (e.g., Groq), or jump directly to Step 5 with an existing `.srt`.

Import Whisper JSON into either plain `.srt` or a `rajio` session (optionally running WeSpeaker ONNX diarization on separated vocals first):

```bash
# Optional multi-speaker diarization on separated vocals
fansubkit asr diarize --audio vocals.wav --segments transcript.json \
  --speakers "HOST_A,HOST_B" --out diarize.json

# Export standalone SRT
fansubkit asr import --transcript transcript.json --format srt --diarize-json diarize.json --out clip.ja.srt

# OR export into a rajio session workspace (requires `npm i -g rajio` separately)
fansubkit asr import --transcript transcript.json --format rajio --diarize-json diarize.json --session sessions/my_clip
```

### Step 4: Proofreading & In-Character Translation

- **With `rajio`** (recommended for structured long-form & batch proofreading):
  - Put only the active cast's Glossary entries + Persona blocks into the session's `description.md`.
  - Check every item in the **High-Frequency ASR Misrecognition Recovery Table** during Japanese proofreading before translating.
  - Export final `.zh.srt` (and optional `.ja.srt`).
- **Standalone (without `rajio`)**:
  - Proofread `.ja.srt` against the ASR Recovery Table, translate into `.zh.srt` following the Persona Do/Don't rules and naming matrix, and optionally prefix speaker tags (`[SpeakerA] ...`) or keep `diarize.json` for automatic speaker color routing.

### Step 5: Expressive ASS Rendering (`fansubkit ass`)

Generate styled ASS subtitles using Resource Han Rounded CN Heavy + 7 expressive emotion font roles (`round`, `mincho`, `diamond`, `casual`, `brush`, `marker`, `fracture`), dual-layer strokes (`outline` + `outer_outline`), subtle `soft_shadow`, proportional `max_width` anti-overflow scaling, per-line `events.json` overrides/on-screen signs, `notes.json` translator notes, and TrueType `cmap` missing-glyph fallback:

```bash
# Ensure SIL OFL 1.1 fonts are downloaded once
python scripts/download_fonts.py --dir fonts

# Render styled ASS with a built-in or custom JSON preset
fansubkit ass \
  --srt clip.zh.srt \
  --preset examples/presets/kamitsubaki_vwp.json \
  --events events.json \
  --notes notes.json \
  --fonts-dir fonts \
  --out output/styled.ass
```

Inspect `[glyph-fallback]` warnings in stdout to verify zero missing characters ("tofu" boxes).

### Step 6: Cross-Platform Burn & Multimodal QA

Burn subtitles safely on Windows/macOS/Linux (relative `fontsdir` avoids Windows drive-letter colon escaping bugs) and automatically produce a 2×2 `xstack` QA contact sheet:

```bash
fansubkit clip burn \
  --video clip.mp4 \
  --ass output/styled.ass \
  --fonts-dir fonts \
  --out exports/clip_subbed.mp4 \
  --qa-out exports/clip_qa_2x2.jpg
```

Inspect `exports/clip_qa_2x2.jpg` visually to verify font loading, contrast, zero overlap with original telops/logos, and clean wrapping.

#### Multimodal Verification & Recovery (`fansubkit qa`)

- **Avatar light-up speaker verification (5fps)**:
  ```bash
  fansubkit qa lights --clip clip.mp4 --segments segments.toml --regions-config rois.json
  ```
  Resolve every flagged speaker mismatch until `mismatches == 0`.
- **Suspicious silence gaps (`> 3s`) or context jumps**: Extract a 30–60s `.mp3` slice with `ffmpeg` and listen directly to recover quiet ad-libs filtered out by VAD.
- **Extending an existing clip safely (NEVER destructively reset edited work)**:
  1. Back up work files first.
  2. Replace media and run `fansubkit qa resync` to sync `session.toml` media fingerprint & audio metadata losslessly.
  3. Run `fansubkit qa align` to map the extended tail from full-episode word-level timestamps using multi-anchor offset measurement.

## Hard-Earned Pitfalls & Visual Matching Rules

Read [`docs/FIELD_GUIDE.en.md`](../../docs/FIELD_GUIDE.en.md) / [`docs/FIELD_GUIDE.md`](../../docs/FIELD_GUIDE.md) before tuning parameters or debugging FFmpeg/Windows issues:
- **Source-Caption Visual Matching (Mandatory when source has baked-in Japanese captions/signs)**: Whenever the raw video already contains stylized hardsubbed Japanese text or on-screen graphics, inspect frames first (`fansubkit sample --video raw.mp4 --at <ts>` to extract colors/size/safe Y-pos, and `fansubkit loupe` or `fansubkit preview` to verify live) and match the translated Chinese subtitle/sign as closely as possible to the source's **font family** (`round` / `mincho` / `diamond` / `casual` / `brush` / `marker` / `fracture`), **proportional scale/size**, **fill color**, **stroke width & color**, **shadow/glow style**, and **tilt/alignment** via `events.json` so it looks native rather than pasted on.
- Run `fansubkit loupe --video <mp4> --srt <zh.srt> --events events.json --notes notes.json` when fine-tuning dense multi-font episodes or hardsub placement interactively in the browser.
- Run `fansubkit doctor` to verify FFmpeg, 8 open-source fonts (`fansubkit fonts download`), optional extras, and GPU readiness up front.
- Use `fansubkit context --glossary ... --persona ... --cast ... --mode offline|live` to slice your fandom pack by episode cast instead of stuffing unrelated members into the prompt.
- Use `fansubkit preview --video ... --ass ... --at 01:25,02:49 --out preview.jpg` (encapsulates `-ss <t-2> -copyts -i ... -ss <t>`) to verify placement and visual matching in 1 second before full burn.
- Use **Plan B crisp thin outer black** (`outline: 3.4`, `outer_outline.width: 5.0`, `soft_shadow alpha: "C0", spread: 7, blur: 5`) for horizontal multi-speaker shows; heavy `7.5+` strokes muddy dense CJK text.
- Separate staff/off-screen voices with white fill + silver-gray stroke (`#8D96A0`).
- On Windows PowerShell 5.1, always use `-LiteralPath` for filenames containing `[video_id]` brackets.
- Export YouTube `cookies.txt` from a fresh incognito window and close it immediately to prevent rapid session-rotation expiry.
