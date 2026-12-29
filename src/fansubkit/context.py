"""Slice Glossary + Persona Markdown packs into compact per-episode or live-translation prompts."""

from __future__ import annotations

import argparse
import re
from pathlib import Path


def _split_h2_sections(md_text: str) -> list[tuple[str, str]]:
    """Split Markdown by level-2 headings (``## ...``), preserving order."""
    sections: list[tuple[str, str]] = []
    matches = list(re.finditer(r"(?m)^##\s+(.+?)\s*$", md_text))
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md_text)
        body = md_text[start:end].strip()
        sections.append((title, body))
    return sections


def _parse_md_table_rows(text: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
            continue
        rows.append(cells)
    return rows


def _matches_cast(text: str, cast_tokens: list[str]) -> bool:
    if not cast_tokens:
        return True
    low = text.lower()
    return any(tok in low for tok in cast_tokens)


def _extract_asr_rows(glossary_text: str, cast_tokens: list[str]) -> tuple[list[str], list[list[str]]]:
    for title, body in _split_h2_sections(glossary_text):
        t_low = title.lower()
        if "asr" in t_low or "误听" in title or "避坑" in title or "recovery" in t_low:
            rows = _parse_md_table_rows(body)
            if len(rows) < 2:
                return [], []
            header, data = rows[0], rows[1:]
            if not cast_tokens:
                return header, data
            kept = [
                r
                for r in data
                if _matches_cast(" ".join(r), cast_tokens)
                or any(k in " ".join(r) for k in ("观测者", "神椿", "報奏部", "新衣装", "待望の", "部位", "怒んないし"))
            ]
            return header, kept or data[:8]
    return [], []


def _extract_glossary_rows(glossary_text: str, cast_tokens: list[str]) -> list[tuple[str, list[str], list[list[str]]]]:
    out: list[tuple[str, list[str], list[list[str]]]] = []
    for title, body in _split_h2_sections(glossary_text):
        t_low = title.lower()
        if "asr" in t_low or "误听" in title or "避坑" in title or "recovery" in t_low:
            continue
        rows = _parse_md_table_rows(body)
        if len(rows) < 2:
            continue
        header, data = rows[0], rows[1:]
        kept = [r for r in data if _matches_cast(" ".join(r), cast_tokens)]
        if kept:
            out.append((title, header, kept))
    return out


def _extract_persona_blocks(persona_text: str, cast_tokens: list[str]) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    for title, body in _split_h2_sections(persona_text):
        if any(k in title for k in ("互称", "Naming", "整体基调", "Overall")):
            if "互称" in title or "Naming" in title:
                rows = _parse_md_table_rows(body)
                if len(rows) >= 2:
                    header, data = rows[0], rows[1:]
                    kept = [r for r in data if _matches_cast(" ".join(r), cast_tokens)]
                    if kept:
                        lines = [
                            "| " + " | ".join(header) + " |",
                            "| " + " | ".join("---" for _ in header) + " |",
                            *("| " + " | ".join(r) + " |" for r in kept),
                        ]
                        blocks.append((title, "\n".join(lines)))
            else:
                blocks.append((title, body))
            continue
        if _matches_cast(title + "\n" + body[:120], cast_tokens):
            blocks.append((title, body))
    return blocks


def _compress_persona_for_live(title: str, body: str) -> str:
    """Distill a verbose persona block into 1-2 tight lines suitable for real-time translation."""
    clean_name = re.sub(r"^\d+\.\s*", "", title).strip()
    hints: list[str] = []
    for line in body.splitlines():
        s = line.strip().lstrip("-* ").strip()
        if any(s.startswith(p) for p in ("**性格底色**", "**Do**", "**Don't**", "**Tone", "**Personality")):
            s = re.sub(r"\*\*([^*]+)\*\*[:：]?\s*", r"\1: ", s)
            hints.append(s)
    if not hints:
        first_line = next((ln.strip().lstrip("-* ") for ln in body.splitlines() if ln.strip()), "")
        return f"- {clean_name}: {first_line[:90]}"
    joined = " | ".join(hints[:3])
    if len(joined) > 160:
        joined = joined[:157] + "..."
    return f"- {clean_name}: {joined}"


def build_whisper_initial_prompt(glossary_text: str, cast_tokens: list[str], max_terms: int = 16) -> str:
    """Extract a concise comma-separated Japanese term list for Whisper initial_prompt."""
    terms: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        cleaned = re.sub(r"`|\*\*|\([^)]*\)|（[^）]*）", "", raw).strip()
        for part in re.split(r"[/、,・]", cleaned):
            tok = part.strip()
            if not tok or len(tok) > 24 or tok in ("—", "-") or "依上下文" in tok or "结合上下文" in tok:
                continue
            if tok not in seen:
                seen.add(tok)
                terms.append(tok)

    _, asr_rows = _extract_asr_rows(glossary_text, cast_tokens)
    for row in asr_rows:
        if len(row) >= 2:
            _add(row[1])
    for _, _, rows in _extract_glossary_rows(glossary_text, cast_tokens):
        for row in rows:
            if row:
                _add(row[0])
    return "、".join(terms[:max_terms])


def compile_context(
    *,
    glossary_path: Path,
    persona_path: Path | None = None,
    cast: list[str] | None = None,
    mode: str = "offline",
    include_whisper_prompt: bool = False,
) -> str:
    glossary_text = glossary_path.read_text(encoding="utf-8")
    persona_text = persona_path.read_text(encoding="utf-8") if persona_path else ""
    cast_tokens = [c.strip().lower() for c in (cast or []) if c.strip()]

    asr_header, asr_rows = _extract_asr_rows(glossary_text, cast_tokens)
    gloss_sections = _extract_glossary_rows(glossary_text, cast_tokens)
    persona_blocks = _extract_persona_blocks(persona_text, cast_tokens) if persona_text else []

    if mode == "live":
        lines: list[str] = [
            "Translate Japanese livestream speech to concise, natural Simplified Chinese (简体中文).",
            "Output ONLY one short colloquial subtitle line. No notes, no alternatives.",
            "Rule: When ASR text looks garbled in fandom context, recover by Japanese pronunciation from the list below; if uncertain, transliterate/keep original and NEVER invent unrelated names.",
        ]
        if asr_rows:
            compact_asr = []
            for r in asr_rows[:18]:
                if len(r) >= 3:
                    wrong = r[0].replace("`", "").strip()
                    right = r[1].replace("`", "").strip()
                    zh = r[2].replace("`", "").strip()
                    compact_asr.append(f"{wrong} -> {right} ({zh})")
            lines.append("\n[ASR Homophone Recovery]\n" + "; ".join(compact_asr))
        if gloss_sections:
            compact_terms = []
            for _, _, rows in gloss_sections:
                for r in rows:
                    if len(r) >= 2:
                        src = r[0].replace("**", "").strip()
                        dst = r[1].replace("**", "").strip()
                        compact_terms.append(f"{src}={dst}")
            if compact_terms:
                lines.append("\n[Fixed Terms]\n" + "; ".join(compact_terms[:24]))
        if persona_blocks:
            voice_lines = [
                _compress_persona_for_live(t, b)
                for t, b in persona_blocks
                if not any(k in t for k in ("互称", "Naming", "整体基调", "Overall"))
            ]
            if voice_lines:
                lines.append("\n[Speaker Voice Rules (keep every subtitle short)]\n" + "\n".join(voice_lines))
        return "\n".join(lines).strip() + "\n"

    # offline mode (for rajio description.md or LLM translation context)
    out: list[str] = []
    cast_label = ", ".join(cast) if cast else "all"
    out.append(f"## Compiled Episode Context (cast: {cast_label})\n")

    if include_whisper_prompt:
        wp = build_whisper_initial_prompt(glossary_text, cast_tokens)
        if wp:
            out.append("### Whisper `initial_prompt` (suggested)\n")
            out.append(f"```text\n{wp}\n```\n")

    if asr_header and asr_rows:
        out.append("### High-Frequency ASR Misrecognition Recovery (`transcript_work`)\n")
        out.append("| " + " | ".join(asr_header) + " |")
        out.append("| " + " | ".join("---" for _ in asr_header) + " |")
        for r in asr_rows:
            out.append("| " + " | ".join(r) + " |")
        out.append("")

    if gloss_sections:
        out.append("### Glossary & Fixed Terms (`translation_work`)\n")
        for title, header, rows in gloss_sections:
            out.append(f"#### {title}\n")
            out.append("| " + " | ".join(header) + " |")
            out.append("| " + " | ".join("---" for _ in header) + " |")
            for r in rows:
                out.append("| " + " | ".join(r) + " |")
            out.append("")

    if persona_blocks:
        out.append("### Cast Voice & Tone Guide (`Style Requirements`)\n")
        for title, body in persona_blocks:
            out.append(f"#### {title}\n\n{body}\n")

    return "\n".join(out).strip() + "\n"


def _handle_context(args: argparse.Namespace) -> int:
    cast_list = [c.strip() for c in (args.cast or "").split(",") if c.strip()]
    result = compile_context(
        glossary_path=Path(args.glossary),
        persona_path=Path(args.persona) if args.persona else None,
        cast=cast_list or None,
        mode=args.mode,
        include_whisper_prompt=args.whisper_prompt,
    )
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(result, encoding="utf-8")
        print(f"[context] Wrote {args.mode} context ({len(result)} chars) -> {out_path.resolve()}")
    else:
        print(result, end="")
    return 0


def register_context_subcommand(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "context",
        help="Slice a Glossary + Persona pack by --cast into an offline rajio description or compact live prompt.",
    )
    p.add_argument("--glossary", required=True, help="Path to Markdown glossary file")
    p.add_argument("--persona", default=None, help="Optional path to Markdown AI persona/voice sheet")
    p.add_argument(
        "--cast",
        default=None,
        help="Comma-separated speaker filter keywords (e.g. `花谱,理芽` or `RIM,Guiano`)",
    )
    p.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="offline: structured Markdown for rajio description.md; live: compact real-time system_prompt",
    )
    p.add_argument(
        "--whisper-prompt",
        action="store_true",
        help="Include a concise Whisper initial_prompt keyword line (offline mode)",
    )
    p.add_argument("--out", default=None, help="Write compiled output to a file (default: stdout)")
    p.set_defaults(func=_handle_context)
