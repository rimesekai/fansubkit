#!/usr/bin/env python3
"""Download all 8 recommended free & commercially usable (SIL OFL 1.1) fonts for fansubkit.

Pure Python standard library — no third-party dependencies required.
Supports optional GitHub mirror prefix (e.g. ``--mirror https://ghfast.top/``) for faster access.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

FONT_PACKS: dict[str, dict[str, Any]] = {
    "rhr": {
        "name": "Resource Han Rounded CN (资源圆体, v0.990)",
        "license": "SIL OFL 1.1 (https://github.com/CyanoHao/Resource-Han-Rounded)",
        "url": "https://github.com/CyanoHao/Resource-Han-Rounded/releases/download/v0.990/RHR-CN-0.990.7z",
        "kind": "7z",
        "files": [
            "ResourceHanRoundedCN-Heavy.ttf",
            "ResourceHanRoundedCN-Bold.ttf",
        ],
        "roles": "main / round (Heavy) & round_bold / Note / JaSub (Bold)",
    },
    "source-han-serif": {
        "name": "Source Han Serif SC Heavy (思源宋体 Heavy)",
        "license": "SIL OFL 1.1 (https://github.com/adobe-fonts/source-han-serif)",
        "url": "https://github.com/adobe-fonts/source-han-serif/raw/release/OTF/SimplifiedChinese/SourceHanSerifSC-Heavy.otf",
        "kind": "file",
        "files": ["SourceHanSerifSC-Heavy.otf"],
        "roles": "mincho (dramatic / literary / serious)",
    },
    "fengyasong": {
        "name": "MaoKenWangFengYaSong (猫啃网风雅宋, v1.30)",
        "license": "SIL OFL 1.1 (https://github.com/maoken-fonts/fengyasong)",
        "url": "https://github.com/maoken-fonts/fengyasong/releases/download/v1.30/MaoKenWangFengYaSong.ttf",
        "kind": "file",
        "files": ["MaoKenWangFengYaSong.ttf"],
        "roles": "diamond (sharp serif / ironic / dignified)",
    },
    "genkaimincho": {
        "name": "Genkaimincho (源界明朝)",
        "license": "SIL OFL 1.1 (Flop Design / @fontpkg/genkaimincho)",
        "url": "https://cdn.jsdelivr.net/npm/@fontpkg/genkaimincho/genkai-mincho.ttf",
        "kind": "file",
        "files": ["Genkaimincho.ttf"],
        "roles": "fracture (shattered horror / shock / breakdown)",
    },
    "yozai": {
        "name": "Yozai Font (悠哉字体, v0.868)",
        "license": "SIL OFL 1.1 (https://github.com/lxgw/yozai-font)",
        "url": "https://github.com/lxgw/yozai-font/releases/download/v0.868/Yozai-Regular.ttf",
        "kind": "file",
        "files": ["Yozai-Regular.ttf"],
        "roles": "casual (soft handwritten / cute / relaxed)",
    },
    "mashanzheng": {
        "name": "Ma Shan Zheng (马善政毛笔楷书)",
        "license": "SIL OFL 1.1 (https://github.com/googlefonts/mashanzheng)",
        "url": "https://github.com/google/fonts/raw/main/ofl/mashanzheng/MaShanZheng-Regular.ttf",
        "kind": "file",
        "files": ["MaShanZheng-Regular.ttf"],
        "roles": "brush (calligraphy / dramatic declaration / shouting)",
    },
    "longzhuti": {
        "name": "LongZhuTi (龙珠体, v1.000)",
        "license": "SIL OFL 1.1 (https://github.com/maoken-fonts/LongZhuTi)",
        "url": "https://github.com/maoken-fonts/LongZhuTi/releases/download/v1.000/LongZhuTi-Regular.ttf",
        "kind": "file",
        "files": ["LongZhuTi-Regular.ttf"],
        "roles": "marker (variety show pop-out / bold comedic punchline)",
    },
}


def _apply_mirror(url: str, mirror: str | None) -> str:
    if not mirror:
        return url
    # Only apply GitHub proxy mirrors to github.com / raw.githubusercontent.com URLs
    if not (url.startswith("https://github.com/") or url.startswith("https://raw.githubusercontent.com/")):
        return url
    prefix = mirror.rstrip("/") + "/"
    return prefix + url


def _download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "fansubkit-font-downloader/0.1"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with tmp.open("wb") as fh:
            while True:
                chunk = resp.read(1024 * 128)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if total > 0:
                    pct = done * 100.0 / total
                    print(
                        f"\r  downloading {dest.name}: {done / 1048576:.1f}/{total / 1048576:.1f} MB ({pct:5.1f}%)",
                        end="",
                        flush=True,
                    )
                else:
                    print(f"\r  downloading {dest.name}: {done / 1048576:.1f} MB", end="", flush=True)
    print()
    tmp.replace(dest)


def _find_7z() -> str | None:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    for cand in (
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ):
        if os.path.exists(cand):
            return cand
    return None


def _extract_7z(archive_path: Path, wanted_files: list[str], target_dir: Path) -> bool:
    seven_z = _find_7z()
    with tempfile.TemporaryDirectory(prefix="fansubkit_rhr_") as tmp_dir:
        tmp_p = Path(tmp_dir)
        if seven_z:
            cmd = [seven_z, "e", "-y", f"-o{tmp_p}", str(archive_path), *wanted_files]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                res = subprocess.run(
                    [seven_z, "x", "-y", f"-o{tmp_p}", str(archive_path)],
                    capture_output=True,
                    text=True,
                )
            if res.returncode == 0:
                copied = 0
                for wf in wanted_files:
                    matches = list(tmp_p.rglob(wf))
                    if matches:
                        shutil.copy2(matches[0], target_dir / wf)
                        copied += 1
                if copied > 0:
                    return True

        try:
            import py7zr  # type: ignore[import-not-found]

            with py7zr.SevenZipFile(archive_path, mode="r") as z:
                z.extractall(path=tmp_p)
            copied = 0
            for wf in wanted_files:
                matches = list(tmp_p.rglob(wf))
                if matches:
                    shutil.copy2(matches[0], target_dir / wf)
                    copied += 1
            return copied > 0
        except ImportError:
            pass
    return False


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download all 8 SIL OFL 1.1 open-source emotion fonts for fansubkit.",
    )
    parser.add_argument("--dir", default="fonts", help="Target fonts directory (default: ./fonts)")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=list(FONT_PACKS.keys()),
        help="Download only specific font packs (default: all 7 packs / 8 font files)",
    )
    parser.add_argument(
        "--mirror",
        default=None,
        help="Optional GitHub proxy mirror prefix, e.g. https://ghfast.top/",
    )
    parser.add_argument("--force", action="store_true", help="Re-download even if target font files exist")
    parser.add_argument("--list", action="store_true", help="List font packs, roles, and licenses without downloading")
    args = parser.parse_args()

    if args.list:
        for key, info in FONT_PACKS.items():
            print(f"- {key:<18} : {info['name']}")
            print(f"  roles              : {info['roles']}")
            print(f"  license            : {info['license']}")
            print(f"  files              : {', '.join(info['files'])}")
            print(f"  url                : {info['url']}")
        return

    target_dir = Path(args.dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    selected = args.only or list(FONT_PACKS.keys())

    print(f"[fonts] Target directory: {target_dir}")
    for key in selected:
        info = FONT_PACKS[key]
        wanted: list[str] = info["files"]
        if not args.force and all((target_dir / f).is_file() for f in wanted):
            print(f"[fonts] {key}: already present ({', '.join(wanted)}), skipping.")
            continue

        url = _apply_mirror(info["url"], args.mirror)
        print(f"[fonts] {key}: {info['name']}")
        print(f"  source: {url}")

        if info["kind"] == "file":
            dest = target_dir / wanted[0]
            _download_file(url, dest)
            print(f"  saved -> {dest.name}")
        elif info["kind"] == "7z":
            archive_dest = target_dir / Path(info["url"]).name
            _download_file(url, archive_dest)
            ok = _extract_7z(archive_dest, wanted, target_dir)
            if ok:
                archive_dest.unlink(missing_ok=True)
                print(f"  extracted -> {', '.join(wanted)}")
            else:
                print(
                    f"  [WARN] Downloaded {archive_dest.name}, but neither `7z` nor `py7zr` is installed.\n"
                    f"         Please extract {', '.join(wanted)} into {target_dir} manually,\n"
                    f"         or install 7-Zip / `pip install py7zr` and re-run."
                )

    print(
        "[fonts] Done. Pass `--fonts-dir` or set `FANSUBKIT_FONTS_DIR` if storing fonts elsewhere.\n"
        "[fonts] Tip: keep only .ttf/.otf files in fonts/ (put license .txt files in fonts/licenses/) "
        "so FFmpeg libass stays warning-free."
    )


if __name__ == "__main__":
    main()
