"""Unified zero-GPU CLI entry point for ``fansubkit``."""

from __future__ import annotations

import argparse
import importlib
import sys
from typing import Callable

from fansubkit import __version__
from fansubkit.ass import register_ass_subcommand
from fansubkit.clip import register_clip_subcommand
from fansubkit.context import register_context_subcommand
from fansubkit.doctor import register_doctor_subcommand
from fansubkit.fonts import register_fonts_subcommand
from fansubkit.loupe import register_loupe_subcommand
from fansubkit.preview import register_preview_subcommand
from fansubkit.sampler import register_sample_subcommand
from fansubkit.templates import register_init_subcommand


def _register_optional_subcommand(
    subparsers: argparse._SubParsersAction,
    *,
    name: str,
    module_path: str,
    registrar_name: str,
    fallback_help: str,
    install_hint: str,
) -> None:
    """Lazily register an optional subcommand module without breaking zero-GPU CLI startup."""
    try:
        mod = importlib.import_module(module_path)
        registrar: Callable[[argparse._SubParsersAction], None] = getattr(mod, registrar_name)
        registrar(subparsers)
    except (ImportError, AttributeError) as exc:
        stub = subparsers.add_parser(name, help=fallback_help)

        def _missing_handler(_args: argparse.Namespace, _err: Exception = exc) -> int:
            print(
                f"Subcommand `{name}` is unavailable ({_err}).\n"
                f"Install optional dependencies with: {install_hint}",
                file=sys.stderr,
            )
            return 1

        stub.set_defaults(func=_missing_handler)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fansubkit",
        description=(
            "End-to-end Agent-Native VTuber & Japanese radio fansub toolkit: "
            "expressive ASS rendering, lossless clipping/burning, 3-tier free ASR, and multimodal QA."
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    register_ass_subcommand(subparsers)
    register_preview_subcommand(subparsers)
    register_sample_subcommand(subparsers)
    register_loupe_subcommand(subparsers)
    register_clip_subcommand(subparsers)
    register_init_subcommand(subparsers)
    register_context_subcommand(subparsers)
    register_fonts_subcommand(subparsers)
    register_doctor_subcommand(subparsers)

    _register_optional_subcommand(
        subparsers,
        name="asr",
        module_path="fansubkit.asr_cli",
        registrar_name="register_asr_subcommand",
        fallback_help="3-tier free/low-cost ASR (local Whisper server, Colab pipeline, SRT/rajio import, diarization).",
        install_hint='pip install "fansubkit[asr,diarize]"',
    )
    _register_optional_subcommand(
        subparsers,
        name="qa",
        module_path="fansubkit.qa",
        registrar_name="register_qa_subcommand",
        fallback_help="Multimodal QA tools (5fps avatar highlight check, episode word alignment, session resync).",
        install_hint='pip install "fansubkit[qa]"',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "func", None)
    if handler is None:
        parser.print_help()
        return 2
    rc = handler(args)
    return 0 if rc is None else int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
