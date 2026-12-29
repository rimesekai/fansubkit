"""CLI smoke tests and zero-eager-heavy-import guarantees for fansubkit."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from fansubkit import __version__
from fansubkit.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parent.parent

HEAVY_MODULES = (
    "faster_whisper",
    "onnxruntime",
    "torch",
    "fastapi",
    "uvicorn",
    "audio_separator",
    "soundfile",
    "scipy",
    "sklearn",
)


@pytest.mark.parametrize(
    "argv",
    [
        ["--help"],
        ["--version"],
        ["ass", "--help"],
        ["ass", "--list-presets"],
        ["clip", "--help"],
        ["clip", "cut", "--help"],
        ["clip", "burn", "--help"],
        ["clip", "init", "--help"],
        ["asr", "--help"],
        ["asr", "serve", "--help"],
        ["asr", "import", "--help"],
        ["asr", "diarize", "--help"],
        ["asr", "colab", "--help"],
        ["qa", "--help"],
        ["qa", "lights", "--help"],
        ["qa", "align", "--help"],
        ["qa", "resync", "--help"],
        ["init", "--help"],
    ],
)
def test_cli_help_and_version_exit_zero(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    if "--help" in argv or "--version" in argv:
        with pytest.raises(SystemExit) as exc_info:
            cli_main(argv)
        assert exc_info.value.code == 0
    else:
        rc = cli_main(argv)
        assert rc == 0

    captured = capsys.readouterr()
    assert captured.out.strip()
    if argv == ["--version"]:
        assert __version__ in captured.out
    if argv == ["ass", "--list-presets"]:
        for preset_name in ("vertical", "horizontal", "radio-duo"):
            assert preset_name in captured.out


def test_zero_eager_heavy_imports_on_cli_help() -> None:
    """Running CLI parser construction and --help must never import GPU/ML heavy packages."""
    probe = (
        "import sys, json; "
        "from fansubkit.cli import main; "
        "commands = [['--help'], ['ass', '--help'], ['clip', '--help'], "
        "['asr', '--help'], ['qa', '--help'], ['init', '--help']]; "
        "\nfor cmd in commands:\n"
        "    try:\n"
        "        main(cmd)\n"
        "    except SystemExit as e:\n"
        "        assert e.code == 0\n"
        f"heavy = {list(HEAVY_MODULES)!r}\n"
        "loaded = [m for m in heavy if m in sys.modules]\n"
        "print(json.dumps(loaded))\n"
    )
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    last_line = res.stdout.strip().splitlines()[-1]
    assert last_line == "[]", f"Unexpected heavy imports loaded on CLI help: {last_line}"


def test_asr_colab_print_notebook_path_via_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """Regression test: asr subcommand handlers must return int exit code 0 through root cli.main."""
    rc = cli_main(["asr", "colab", "--print-notebook-path"])
    assert rc == 0
    out = capsys.readouterr().out.strip()
    assert out.endswith("colab_asr.ipynb")
    assert Path(out).is_file()


def test_download_fonts_list_cli() -> None:
    script = REPO_ROOT / "scripts" / "download_fonts.py"
    assert script.is_file()
    res = subprocess.run(
        [sys.executable, "-X", "utf8", str(script), "--list"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=30,
    )
    for key in ("rhr", "source-han-serif", "fengyasong", "genkaimincho", "yozai", "mashanzheng", "longzhuti"):
        assert key in res.stdout
