#!/usr/bin/env python3
"""Standalone wrapper around ``fansubkit.fonts`` for downloading all 8 SIL OFL 1.1 fonts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running directly from a repo checkout without installing the package first
_SRC = Path(__file__).resolve().parents[1] / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from fansubkit.fonts import FONT_PACKS, download_fonts, print_font_list  # noqa: E402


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
        print_font_list()
        return

    raise SystemExit(
        download_fonts(
            Path(args.dir),
            only=args.only,
            mirror=args.mirror,
            force=args.force,
        )
    )


if __name__ == "__main__":
    main()
