# `fansubkit` Field Guide: Pitfalls & Battle-Tested Recipes

[简体中文](FIELD_GUIDE.md) | **English**

> Distilled from real-world Japanese VTuber clipping, multi-speaker radio shows, vertical Shorts, and live MC subtitling pipelines. Every parameter, safeguard, and recovery recipe below comes from production failures we hit and solved — so both human fansubbers and AI coding agents can skip the painful debugging.

---

## Table of Contents

1. [Translator Notes Discipline (`notes.json`): Less Is More](#1-translator-notes-discipline-notesjson-less-is-more)
2. [Expressive Multi-Speaker ASS Tuning Baseline](#2-expressive-multi-speaker-ass-tuning-baseline)
3. [YouTube Downloading & Cookie Rotation Pitfalls](#3-youtube-downloading--cookie-rotation-pitfalls)
4. [Windows + RTX 50-Series (Blackwell) Local ASR Pitfalls](#4-windows--rtx-50-series-blackwell-local-asr-pitfalls)
5. [FFmpeg `fontsdir`, `-copyts`, and 2×2 Contact Sheet Traps](#5-ffmpeg-fontsdir--copyts-and-22-contact-sheet-traps)
6. [Why Word-Level Timestamps Beat Silence Alignment & Safe Media Resync](#6-why-word-level-timestamps-beat-silence-alignment--safe-media-resync)
7. [Multimodal QA: Avatar Light-Up Checks & Direct Audio Auditing](#7-multimodal-qa-avatar-light-up-checks--direct-audio-auditing)

---

## 1. Translator Notes Discipline (`notes.json`): Less Is More

The golden rule of translator notes is **"only bridge real comprehension gaps — never lecture over the punchline."**

### 1.1 When to Add a Note

1. **Japan-specific physical objects / viral products / regional references**: Anything a viewer cannot picture visually without context (e.g., a novelty "sleeping udon blanket" made of thick white fabric strips that looks like squid tentacles).
2. **Wordplay, puns, kanji splits, and homophone gags**: Jokes that vanish completely in literal translation and cannot be preserved purely through free localization.
3. **Deep fandom callbacks / recurring inside jokes**: Sudden callbacks to legendary past streams that would leave casual viewers baffled.
4. **"Zero-context" single-clip gaps**: Brand names, offline events, or mini-game rules explained earlier in a 2-hour stream but cut out of a 3-minute clip. Keep the original term and attach one concise note; keep translated terms consistent across the entire clip.

### 1.2 When to Skip a Note

- Everyday concepts already clear from smooth translation or context (e.g., "Space voice stream" does not need a footnote explaining what X Spaces is).
- Universal VTuber / streaming vocabulary (karaoke stream, zatsudan, superchat, ego-search, tongue-slip, etc.).
- Tangential encyclopedia essays that steal attention from the speaker.

### 1.3 Layout, Length & Duration Guardrails

- Prefix with `注：` (or `TL Note:`), cap at **1–2 short lines (<= 35 CJK chars / ~14 English words)** so viewers read it at a glance;
- Keep on screen for at least **3.0 seconds**, and never stack multiple notes simultaneously;
- Use a secondary visual hierarchy (smaller font size + softer stroke in `Resource Han Rounded CN Bold`);
- **Avoid top-center show logos**: Horizontal radio shows often place branding at top-center. Anchor notes to a clean top-left safe zone (`align: 7, pos: [58, 360], fontsize: 32`, white fill `#FFFFFF` + dark slate stroke `#2C3038` `outline: 2.8` + subtle soft shadow) clear of frame stickers.

---

## 2. Expressive Multi-Speaker ASS Tuning Baseline

### 2.1 Why Heavy Outer Strokes & Thick Shadows Backfire

Cranking `outer_outline.width` to `7.5–10` with an opaque drop shadow looks muddy on mobile 1080p screens and causes dense CJK strokes to clump together. Our battle-tested horizontal radio **Plan B (Crisp Thin Outer Black)** baseline:

- **Main hosts**: `fontsize: 68`, `max_width: 1320`, bottom-center `pos: [960, 875]`;
- **Off-screen staff / producers**: `fontsize: 65`, white fill `#FFFFFF` + **silver-gray inner stroke `#8D96A0`** to visually separate staff from saturated host colors;
- **Dual-stroke + soft-shadow sweet spot**:
  - Colored inner outline: `outline: 3.4` (member signature color);
  - Crisp black outer stroke: `outer_outline: {"color": "000000", "width": 5.0}`;
  - Subtle glow/shadow: `soft_shadow: {"color": "000000", "alpha": "C0", "spread": 7, "blur": 5, "x": 0, "y": 2}`.

### 2.2 Uniform `max_width` Scaling (Never Squash Only `fscx`)

Shrinking only horizontal `\fscx` on long lines turns rounded CJK glyphs into skinny distorted noodles. `fansubkit ass` scales `\fscx` and `\fscy` proportionally (clamped at `72%` floor) whenever estimated line width exceeds `max_width`. For very long lines, splitting cleanly into two cues at a natural breath pause still wins.

### 2.3 Missing-Glyph ("Tofu") Prevention

Expressive display fonts (`Genkaimincho`, `Ma Shan Zheng`, `LongZhuTi`) frequently miss simplified CJK variants or uncommon symbols. `fansubkit ass` parses actual TrueType/OpenType `cmap` + `loca` tables (filtering out `glyph_id=0` and empty contour placeholders), injects inline `{\fn...}` per-character fallbacks to `Resource Han Rounded CN Heavy` / `Source Han Serif SC Heavy`, and logs `[glyph-fallback]` warnings so zero tofu boxes sneak into your encode.

---

## 3. YouTube Downloading & Cookie Rotation Pitfalls

1. **Browser App-Bound Cookie Encryption**: Modern Chrome/Edge on Windows encrypt cookies with App-Bound DPAPI, causing `yt-dlp --cookies-from-browser` to fail. Export a Netscape-format `cookies.txt` via a browser extension instead (keep it gitignored — never commit cookies).
2. **Cookies expiring within minutes (`cookies are no longer valid`)**: Exporting YouTube cookies from your daily logged-in browser profile triggers Google's session rotation as soon as you browse YouTube again.
   - **Fix**: Open a **fresh incognito/private window**, log into YouTube once, export `cookies.txt`, and **immediately close the incognito window** (without clicking Sign Out). Those cookies stay valid far longer.
3. **`n challenge solving failed`**: Keep `yt-dlp[default]` up to date and pass `--js-runtimes node --remote-components ejs:github`.
4. **Windows PowerShell 5.1 `[video_id]` wildcard trap**: YouTube filenames contain `[id]` brackets, which PowerShell cmdlets (`Get-Item`, `Get-Content`, `Move-Item`) interpret as character-class wildcards. Always pass `-LiteralPath`.
5. **YAML frontmatter `#shorts` truncation**: Always wrap `media:`, `title:`, and `url:` values in double quotes so `#shorts` or hashtags aren't parsed as YAML comments.

---

## 4. Windows + RTX 50-Series (Blackwell) Local ASR Pitfalls

`fansubkit asr serve` bakes all four fixes in automatically, documented here for anyone debugging local CUDA stacks:

1. **`CUBLAS_STATUS_NOT_SUPPORTED` on Blackwell (`sm_120`)**: RTX 5060–5090 GPUs can fail under CTranslate2 `int8` / `int8_float16`. Lock `compute_type="float16"`.
2. **Missing venv NVIDIA DLLs on Windows**: Pip/uv wheels (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`) do not add themselves to `PATH`. Register `venv/Lib/site-packages/nvidia/*/bin` via `os.add_dll_directory()` before importing `faster_whisper`.
3. **`faster-whisper` + `PyAV 19` incompatibility**: Recent PyAV releases break `av.open(..., metadata_errors=...)`. `fansubkit asr serve` decodes audio via system `ffmpeg` into 16 kHz mono `float32` PCM arrays, bypassing PyAV altogether.
4. **Silent crash with `word_timestamps=True` on 2-layer distilled models**: Models like `kotoba-whisper-v2.0` can crash CTranslate2 when word-level cross-attention alignment is enabled. `fansubkit asr serve` automatically disables `word_timestamps` for `kotoba`/`distil` models; use `large-v3` or `large-v3-turbo` whenever you need word-level timestamps.
5. **Reclaim VRAM after short runs**: Send `POST http://127.0.0.1:8123/unload` when finished to unload weights cleanly.

---

## 5. FFmpeg `fontsdir`, `-copyts`, and 2×2 Contact Sheet Traps

1. **Windows drive-letter colon escaping**: Passing `-vf "ass=C:\path\sub.ass:fontsdir=C:\fonts"` breaks FFmpeg filtergraph parsing. **Best cross-platform pattern** (built into `fansubkit clip burn`): run FFmpeg with `cwd` set to the `.ass` directory and pass relative paths (`ass=styled.ass:fontsdir=../../fonts`).
2. **Keep `fonts/` clean**: Store only `.ttf`/`.otf` font files in the `fontsdir` root and move text licenses into `fonts/licenses/` so `libass` doesn't emit warnings trying to parse `.txt` files.
3. **Never use `select='eq(t\,...)'` for QA screenshots**: Floating-point PTS almost never equals an exact timestamp, yielding blank tiles. `fansubkit clip burn` uses four fast leading `-ss` inputs combined with `xstack` for instant, zero-blank 2×2 contact sheets.
4. **Single-frame ASS preview sync bug**: Placing `-ss` before `-i` resets PTS to `0`, making burned subtitles render from `00:00:00` instead of the target second. Always add `-copyts`:
   ```bash
   ffmpeg -ss 118 -copyts -i clip.mp4 -ss 120 -vf "ass=styled.ass:fontsdir=../fonts" -frames:v 1 preview.jpg
   ```

---

## 6. Why Word-Level Timestamps Beat Silence Alignment & Safe Media Resync

### 6.1 Never Guess Timestamps or Rely on Silence Thresholds

Over segments longer than ~20 seconds, energy/silence splitting or rough manual retiming easily drifts by **3–7 seconds** in fast-paced banter. Always retain full-episode **word-level timestamps** (`words[]`) and run `fansubkit qa align` with multi-anchor offset measurement when extending a clip tail.

### 6.2 Extending an Already-Edited Clip Safely

If you already translated most of a `rajio` session and then decide to extend the video clip by 20 seconds:
- Changing the media alters `media_sha256`, which makes `rajio` flag `Media changed`;
- **Never run a destructive reset (`--reset audio`)** that wipes your curated edits;
- Instead: **back up work files** → replace the media → run `fansubkit qa resync` to update audio metadata & `session.toml` fingerprint cleanly → run `fansubkit qa align` to append the new tail cues.

---

## 7. Multimodal QA: Avatar Light-Up Checks & Direct Audio Auditing

1. **5 fps Avatar Light-Up Verification (`fansubkit qa lights`)**: Audio-only diarization still misassigns 5%–10% of overlapping laughs and quick interjections. Whenever the stream shows active-speaker avatar highlights or audio indicators, run `fansubkit qa lights --regions-config <rois.json>` to cross-verify every subtitle cue down to **0 mismatches**.
2. **Direct Listening for Gaps > 3s**: Whenever a transcript shows a suspicious `> 3s` silence or abrupt topic jump, don't guess — extract a 30–60s `.mp3` slice with `ffmpeg` and listen directly (or pass it to a multimodal audio-capable agent) to recover quiet ad-libs filtered out by VAD.
3. **Contact Sheet First for Official Shorts**: If the source video already has Japanese telops/on-screen captions, dump a `1fps` contact sheet first to catch proper nouns ASR missed and plan safe subtitle Y-offsets before rendering.

---

## 8. Source-Caption Visual Matching Principle

When the raw video already contains **stylized baked-in Japanese captions or on-screen telops**, avoid stamping a single generic subtitle style over everything. Instead, match the source caption's visual grammar via `events.json` so translated subtitles look native:

1. **Match the Font Family**: Rounded telops → `round` / `round_bold`; serif/dramatic emphasis → `mincho` or `diamond`; cute handwritten notes → `casual`; bold brush declarations → `brush`; punchy variety markers → `marker`; horror/shattered shock → `fracture`.
2. **Match Scale & Proportions**: Keep translated subtitles visually balanced with the original caption (`0.78×–0.95×` when stacked neatly above baked-in Japanese text; matched visual weight for on-screen sign translations).
3. **Match Fill, Stroke, Shadow & Tilt**: Align fill color, inner/outer stroke thickness, soft-shadow glow, and alignment/rotation. Run `fansubkit sample --video raw.mp4 --at 00:34.5` to bootstrap an `events.json` override snippet automatically, then fine-tune live inside `fansubkit loupe` or verify in 1 second with `fansubkit preview --video raw.mp4 --srt sub.zh.srt --events events.json --at 00:34.5 --out check.jpg`.
