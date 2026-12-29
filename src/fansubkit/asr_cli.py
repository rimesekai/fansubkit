"""CLI subcommand registration for ``fansubkit asr`` (serve / import / diarize / colab).

All heavy runtime dependencies (``faster_whisper``, ``fastapi``, ``uvicorn``, ``onnxruntime``,
``torch``, ``audio_separator``, ``numpy``) are lazily imported only when the corresponding
subcommand handler actually executes.
"""

from __future__ import annotations

import argparse


def _handle_serve(args: argparse.Namespace) -> int:
    from fansubkit import asr_server

    asr_server.run_from_args(args)
    return 0


def _handle_import(args: argparse.Namespace) -> int:
    from fansubkit import asr_import

    asr_import.run_from_args(args)
    return 0


def _handle_diarize(args: argparse.Namespace) -> int:
    from fansubkit import diarize

    diarize.run_from_args(args)
    return 0


def _handle_colab(args: argparse.Namespace) -> int:
    from fansubkit import asr_colab

    asr_colab.run_from_args(args)
    return 0


def register_asr_subcommand(subparsers: argparse._SubParsersAction) -> None:
    """Register ``fansubkit asr {serve,import,diarize,colab}`` on the root CLI parser."""
    from fansubkit import asr_colab, asr_import, asr_server, diarize

    asr_parser = subparsers.add_parser(
        "asr",
        help="3-tier free/low-cost ASR toolkit (local server, Colab pipeline, import, diarization)",
    )
    asr_sub = asr_parser.add_subparsers(dest="asr_command", required=True)

    p_serve = asr_sub.add_parser(
        "serve",
        help="Launch local OpenAI-compatible Whisper ASR server (Windows / RTX 50-series safe)",
    )
    asr_server.add_serve_args(p_serve)
    p_serve.set_defaults(func=_handle_serve)

    p_import = asr_sub.add_parser(
        "import",
        help="Convert word-level Whisper JSON into natural SRT or a rajio session",
    )
    asr_import.add_import_args(p_import)
    p_import.set_defaults(func=_handle_import)

    p_diarize = asr_sub.add_parser(
        "diarize",
        help="Run WeSpeaker ResNet34-LM ONNX speaker diarization on vocals audio",
    )
    diarize.add_diarize_args(p_diarize)
    p_diarize.set_defaults(func=_handle_diarize)

    p_colab = asr_sub.add_parser(
        "colab",
        help="Run GPU-adaptive BS-RoFormer + faster-whisper pipeline or locate the Colab notebook",
    )
    asr_colab.add_colab_args(p_colab)
    p_colab.set_defaults(func=_handle_colab)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fansubkit asr")
    root_sub = parser.add_subparsers(dest="command", required=True)
    register_asr_subcommand(root_sub)
    args = parser.parse_args(["asr", *(argv if argv is not None else [])])
    args.func(args)
