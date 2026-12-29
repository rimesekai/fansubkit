"""Starter template generators for ``fansubkit init preset|glossary|persona``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def render_preset_template(name: str = "my-fandom-radio") -> str:
    """Generate a clean multi-speaker color & layout preset JSON template."""
    data = {
        "name": name,
        "description": (
            "Custom multi-speaker ASS preset template. "
            "Edit speaker_styles with your cast's official colors and pass via `--preset <file.json>`."
        ),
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
        "speaker_aliases": {
            "HostA_Alias": "HostA",
            "HostB_Alias": "HostB",
        },
        "speaker_styles": {
            "HostA": {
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
            "HostB": {
                "role": "round",
                "fontsize": 68,
                "max_width": 1320,
                "align": 5,
                "pos": [960, 875],
                "color": "FFFFFF",
                "outline_color": "FF85B3",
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
    }
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def render_glossary_template(name: str = "My Fandom / Channel") -> str:
    """Generate a structured Markdown glossary with ASR Misrecognition Recovery + Translation Glossary."""
    return f"""# {name} — Fansub Glossary & ASR Recovery Table

> **Role Split**: This file ensures **"hear the right word + translate the right name"**.
> Pair it with your Character Voice Sheet (`persona.md`) for speaking tone and personality.
> **Tip**: Extract key proper nouns from Section 1 & Section 2 into Whisper's `--initial-prompt`
> to dramatically cut ASR misrecognitions before proofreading even starts!

---

## 1. High-Frequency ASR Misrecognition Recovery Table (`transcript_work`)

> Review this table during Japanese transcript proofreading (`transcript_work`).
> Record every homophone trap, katakana nickname, or slurred catchphrase that Whisper repeatedly gets wrong.

| Common ASR Misrecognition / Garbled Output | Correct Japanese Term | Fixed Chinese Translation | Context / Trigger Notes |
| --- | --- | --- | --- |
| `例：かんそくしゃ誤変換` | `観測者` | 观测者 | Homophone trap for fandom name |
| `例：メンバー愛称の崩れ` | `〇〇ちゃん` | 〇〇酱 | Fast speech / slurred nickname |
| `例：番組名同音誤字` | `〇〇放送局` | 〇〇广播电台 | Always verify kanji against official title |
| `例：ダジャレ / 掛詞` | *(keep original pun)* | *(preserve wordplay + note)* | Do not auto-correct intentional puns into standard words |

---

## 2. Translation Glossary & Fixed Terms (`translation_work`)

> Use this section during Chinese translation (`translation_work`) to keep names, memes, and lore consistent across episodes.

### 2.1 Agency, Unit, Fandom & Platform Terms

| Japanese / Original Term | Standard Translation | Fandom Slang / Short Form | Background & Translation Pitfalls |
| --- | --- | --- | --- |
| `所属箱 / レーベル` | 所属企划 / 厂牌名 | 简称 | Explain official styling & capitalization |
| `ファンネーム` | 粉丝名 | 粉丝昵称 | Avoid literal dictionary translation |
| `メン限（メンバー限定）` | 会员限定 | 会员限定 | Use YouTube "会员限定", not platform-mismatched terms |
| `ふつおた / ラジオネーム` | 普通来信 / 广播昵称 | 来信 / 广播昵称 | Standard radio mail corner terminology |

### 2.2 Cast Names, Official Colors & Signatures

| Member | Official Color (ASS RGB) | Common Nicknames | Solo Lives / Projects / Signature Terms |
| --- | --- | --- | --- |
| **Member A** | `#4DA6FF` | 昵称 A1、昵称 A2 | Signature song, catchphrase, mascot |
| **Member B** | `#FF85B3` | 昵称 B1、昵称 B2 | Solo live series, radio show name |
| **Staff / Manager** | `#8D96A0` | 工作人员 / 经纪人 | Off-camera reader / producer |

### 2.3 Pairings / Units & Recurring Inside Jokes

| Term / Pairing | Fixed Translation | Context (When to Add a Translator Note?) |
| --- | --- | --- |
| `コンビ名` | 组合名 | Add a short `notes.json` note only if first-time viewers would miss the punchline |
| `定番ネタ` | 经典老梗 | Summarize the origin in <= 30 characters if referenced without context |
"""


def render_persona_template(name: str = "My Fandom / Channel") -> str:
    """Generate an AI Character Voice Sheet template."""
    return f"""# {name} — AI Character Voice Sheet (Persona Guide)

> **Purpose**: Give AI translators and human proofreaders concrete anchors for **HOW each cast member talks**.
> Pair with your Glossary (`glossary.md`, which governs **WHAT each term means**).
> **Context Hygiene**: When starting a new clip session, copy **only the cast members appearing in that clip**
> into `description.md` so the prompt stays sharp and focused.

---

## Overall Show Tone Baseline

- **Formal / Stage / Live MC**: Keep it sincere, poetic, and restrained; avoid stuffing unrelated internet slang.
- **Casual Talk / Radio / Variety Clips**: Keep conversational rhythm natural and snappy; avoid stiff "translationese" (翻译腔), rigid written grammar, or unnatural polite phrasing between close friends.

---

## 1. Character A (`SpeakerA`)

- **Personality Baseline**: (e.g., upbeat, laid-back, easily flustered in games, warm toward fans)
- **Speech Quirks & Pronouns**:
  - First-person pronoun: `私 / うち / 俺 / 僕` -> translate with matching warmth/casualness.
  - Signature catchphrases, filler habits, or multilingual habits (e.g. occasional English words).
- **Translation Rules (Do / Don't)**:
  - **Do**: Keep sentences brisk, colloquial, and true to their comedic timing and emotional shifts.
  - **Don't**: Do NOT flatten playful banter into formal news-anchor Chinese or stiff polite speech.
- **Literal vs In-Character Examples**:
  - Literal (Avoid): 「那个道具不是太狡猾了吗？我并没有生气。」
  - In-Character (Good): 「那个道具也太赖皮了吧！……我才没生气呢！」

---

## 2. Character B (`SpeakerB`)

- **Personality Baseline**: (e.g., quick-witted deadpan straight-man / tsukkomi, loves self-deprecation)
- **Speech Quirks & Pronouns**:
  - Fast retorts, teasing callbacks to Character A's slip-of-the-tongue moments.
- **Translation Rules (Do / Don't)**:
  - **Do**: Match back-and-forth banter cadence; mirror repeated words when riffing on a co-host's joke.
  - **Don't**: Do NOT over-explain jokes or turn punchy retorts into wordy sentences.
- **Literal vs In-Character Examples**:
  - Literal (Avoid): 「请不要说出如此奇怪的发言，观众会感到困惑的。」
  - In-Character (Good): 「别突然爆这种怪话啊，观众都要听懵了！」

---

## 3. Speaker-to-Speaker Naming Matrix

| Speaker -> Target | Original Japanese Form | Recommended Chinese Translation | Notes |
| --- | --- | --- | --- |
| `SpeakerA` -> `SpeakerB` | `〇〇くん` / `〇〇さん` | 〇〇君 / 〇〇桑 | Keep consistent across the whole clip |
| `SpeakerB` -> `SpeakerA` | `〇〇ちゃん` / nickname | 〇〇酱 / 固定昵称 | Never switch mid-clip unless the speaker shifts tone |
| Cast -> Producer / Staff | `〇さん` | 〇桑 / 经纪人 | Distinguish off-camera staff cleanly |
| Cast -> Fans | `〇〇のみんな` | 各位〇〇 / 大家 | Match official fandom name |
"""


def _run_init_cmd(args: argparse.Namespace) -> int:
    kind = args.template_kind
    if kind == "preset":
        default_name = "preset.json"
        content = render_preset_template(name=args.name or "my-fandom-radio")
    elif kind == "glossary":
        default_name = "glossary.md"
        content = render_glossary_template(name=args.name or "My Fandom / Channel")
    elif kind == "persona":
        default_name = "persona.md"
        content = render_persona_template(name=args.name or "My Fandom / Channel")
    else:
        print(f"Error: unknown template kind: {kind}", file=sys.stderr)
        return 2

    out_path = args.out or Path(default_name)
    if out_path.exists() and not args.force:
        print(
            f"Error: {out_path} already exists. Pass --force to overwrite or choose another --out path.",
            file=sys.stderr,
        )
        return 1

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(content, encoding="utf-8")
    print(f"[init] Wrote {kind} template -> {out_path}")
    return 0


def register_init_subcommand(subparsers: argparse._SubParsersAction) -> None:
    """Register ``fansubkit init preset|glossary|persona``."""
    p_init = subparsers.add_parser(
        "init",
        help="Scaffold starter templates for presets, fandom glossaries (with ASR recovery), and character personas.",
    )
    p_init.add_argument(
        "template_kind",
        choices=["preset", "glossary", "persona"],
        help="Template type to generate: preset | glossary | persona",
    )
    p_init.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output file path (defaults: ./preset.json, ./glossary.md, ./persona.md)",
    )
    p_init.add_argument(
        "--name",
        default=None,
        help="Optional fandom / show / preset name embedded into the template",
    )
    p_init.add_argument("--force", action="store_true", help="Overwrite target file if it already exists")
    p_init.set_defaults(func=_run_init_cmd)
