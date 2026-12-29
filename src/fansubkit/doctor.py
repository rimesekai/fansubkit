"""Environment diagnostics for ``fansubkit doctor`` (zero heavy imports)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from fansubkit import __version__
from fansubkit.fonts import all_expected_font_files, default_fonts_dir


def _cmd_first_line(binary: str, version_flag: str = "-version") -> str | None:
    exe = shutil.which(binary)
    if not exe:
        return None
    try:
        res = subprocess.run(
            [exe, version_flag],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return out[0].strip() if out else exe
    except Exception:
        return exe


def _probe_nvidia_gpu() -> list[str]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        res = subprocess.run(
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0:
            return []
        return [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    except Exception:
        return []


def collect_diagnostics(fonts_dir: Path) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    py_ok = sys.version_info >= (3, 10)
    checks.append({
        "name": "python",
        "status": "ok" if py_ok else "error",
        "detail": f"{platform.python_version()} ({platform.system()} {platform.machine()})",
        "hint": "" if py_ok else "Upgrade to Python 3.10+",
    })

    for bin_name in ("ffmpeg", "ffprobe"):
        ver = _cmd_first_line(bin_name, "-version")
        checks.append({
            "name": bin_name,
            "status": "ok" if ver else "error",
            "detail": ver or "not found on PATH",
            "hint": "" if ver else f"Install FFmpeg and ensure `{bin_name}` is on PATH",
        })

    expected_fonts = all_expected_font_files()
    resolved_fonts = fonts_dir.resolve()
    present = [f for f in expected_fonts if (resolved_fonts / f).is_file()]
    missing = [f for f in expected_fonts if f not in present]
    non_font_junk = []
    if resolved_fonts.is_dir():
        non_font_junk = [
            p.name
            for p in resolved_fonts.iterdir()
            if p.is_file()
            and p.suffix.lower() not in (".ttf", ".otf", ".ttc", ".md")
            and not p.name.startswith(".")
        ]
    font_status = "ok" if not missing else ("warn" if present else "warn")
    font_hint = ""
    if missing:
        font_hint = f"Run: fansubkit fonts download --dir \"{resolved_fonts}\""
    elif non_font_junk:
        font_status = "warn"
        font_hint = f"Move non-font files out of fonts/ so libass stays warning-free: {', '.join(non_font_junk[:5])}"
    checks.append({
        "name": "fonts",
        "status": font_status,
        "detail": f"{len(present)}/{len(expected_fonts)} present in {resolved_fonts}",
        "missing": missing,
        "hint": font_hint,
    })

    rajio_ver = _cmd_first_line("rajio", "--version")
    checks.append({
        "name": "rajio (optional)",
        "status": "ok" if rajio_ver else "info",
        "detail": rajio_ver or "not installed (fansubkit still works standalone with .srt)",
        "hint": "" if rajio_ver else "Optional: npm i -g rajio",
    })

    extras = {
        "extra[qa]": (["numpy", "PIL"], 'pip install "fansubkit[qa]"'),
        "extra[asr]": (["faster_whisper", "fastapi", "uvicorn"], 'pip install "fansubkit[asr]"'),
        "extra[diarize]": (["onnxruntime", "scipy", "sklearn"], 'pip install "fansubkit[diarize]"'),
    }
    for label, (mods, hint) in extras.items():
        absent = [m for m in mods if importlib.util.find_spec(m) is None]
        checks.append({
            "name": label,
            "status": "ok" if not absent else "info",
            "detail": "installed" if not absent else f"missing: {', '.join(absent)}",
            "hint": "" if not absent else f"Optional: {hint}",
        })

    gpus = _probe_nvidia_gpu()
    gpu_hint = ""
    if any("5060" in g or "5070" in g or "5080" in g or "5090" in g for g in gpus):
        gpu_hint = "RTX 50-series (Blackwell) detected: `fansubkit asr serve` automatically locks float16 & registers CUDA DLLs."
    checks.append({
        "name": "nvidia-gpu (optional)",
        "status": "ok" if gpus else "info",
        "detail": "; ".join(gpus) if gpus else "none detected (use Free Colab T4 notebook or external OpenAI-compatible API)",
        "hint": gpu_hint,
    })

    has_error = any(c["status"] == "error" for c in checks)
    return {
        "fansubkit_version": __version__,
        "ok": not has_error,
        "checks": checks,
    }


def _handle_doctor(args: argparse.Namespace) -> int:
    report = collect_diagnostics(Path(args.fonts_dir))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["ok"] else 1

    print(f"fansubkit {report['fansubkit_version']} — environment doctor\n")
    badges = {"ok": "[OK]  ", "warn": "[WARN]", "info": "[INFO]", "error": "[ERR] "}
    for item in report["checks"]:
        tag = badges.get(item["status"], "[INFO]")
        print(f"  {tag} {item['name']:<22} {item['detail']}")
        if item.get("missing"):
            print(f"         missing: {', '.join(item['missing'])}")
        if item.get("hint"):
            print(f"         -> {item['hint']}")
    return 0 if report["ok"] else 1


def register_doctor_subcommand(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser(
        "doctor",
        help="Inspect ffmpeg, 8 open-source fonts, optional extras, GPU, and rajio readiness.",
    )
    p.add_argument(
        "--fonts-dir",
        default=str(default_fonts_dir()),
        help="Fonts directory to inspect (default: $FANSUBKIT_FONTS_DIR or ./fonts)",
    )
    p.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    p.set_defaults(func=_handle_doctor)
